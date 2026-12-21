"""Render the current OpenUSD stage on the selected COREX device."""

import ctypes as ct
import math
import os
import time
import weakref
from collections.abc import Callable
from pathlib import Path

import numpy as np
from a100sim.annotations import write_primary_surfaces
from a100sim.materials import MATERIAL_CHANNELS, read_usd_material
from a100sim.solid_geometry import solid_topology
from tianshu.mdl import apply_mdl_material, register_texture
from tianshu.lights import Lighting
from tianshu.photometry import (METER_BOUNCES, METER_SEED, METER_SIZE, METER_SPP,
                                 LEGACY_METER_POLICY, RIG_METER_POLICY, RIG_METER_SIZE, RIG_METER_SPP,
                                 display_rgb, meter_samples, probe_cameras, rig_meter, scene_meter, uses_scene_meter)
from PIL import Image
from pxr import Usd, UsdGeom, UsdLux, UsdShade

TRIANGLE = np.dtype(
    [
        ("points", "<f4", (3, 3)),
        ("colors", "<f4", (3, 3)),
        ("instance", "<i4"),
        ("metallic", "<f4", 3),
        ("roughness", "<f4", 3),
        ("uv", "<f4", (3, 2)),
        ("maps", "<i4", (4, 3)),
        ("normals", "<f4", (3, 3)),
        ("emission", "<f4", 3),
        ("opacity", "<f4"),
        ("opacity_add", "<f4"),
        ("alpha_cutoff", "<f4"),
        ("transmission", "<f4"),
        ("normal_scale", "<f4"),
        ("normal_mode", "<i4"),
        ("specular", "<f4"),
        ("double_sided", "<i4"),
    ]
)
DEFAULT_TRIANGLE = np.zeros((), dtype=TRIANGLE)
DEFAULT_TRIANGLE["opacity"] = 1
DEFAULT_TRIANGLE["normal_scale"] = 1
DEFAULT_TRIANGLE["specular"] = .5
DEFAULT_TRIANGLE["maps"] = -1

NODE = np.dtype([("lo", "<f4", 3), ("hi", "<f4", 3), ("first", "<i4"), ("count", "<i4"), ("right", "<i4")])


def path_bounces():
    value = int(os.environ.get("TIANSHU_PATH_BOUNCES", "32"))
    if not 0 <= value <= 32:
        raise ValueError("TIANSHU_PATH_BOUNCES must be between 0 and 32")
    return value


def renderer_name(bounces):
    return "COREX path tracing" if bounces else "COREX primary-ray"


def topology(prim):
    if prim.IsA(UsdGeom.Cube):
        points = np.array(
            [[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]]
        ) * (UsdGeom.Cube(prim).GetSizeAttr().Get() / 2)
        indices = np.array([0, 3, 2, 1, 4, 5, 6, 7, 0, 1, 5, 4, 3, 7, 6, 2, 0, 4, 7, 3, 1, 2, 6, 5])
        return points, indices, np.full(6, 4)
    if prim.IsA(UsdGeom.Sphere):
        rings, slices = 20, 40
        lat = np.linspace(-np.pi / 2, np.pi / 2, rings + 1)[:, None]
        lon = np.arange(slices) * (2 * np.pi / slices)
        points = np.stack(
            np.broadcast_arrays(np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat)), axis=-1
        ).reshape(-1, 3)
        lower = np.arange(rings * slices).reshape(rings, slices)
        right = np.roll(lower, -1, axis=1)
        faces = np.stack((lower, right, right + slices, lower + slices), axis=-1)
        return points * UsdGeom.Sphere(prim).GetRadiusAttr().Get(), faces.ravel(), np.full(lower.size, 4)
    if prim.IsA(UsdGeom.Mesh):
        mesh = UsdGeom.Mesh(prim)
        if mesh.GetSubdivisionSchemeAttr().Get() not in (None, "none"):
            raise ValueError(f"Subdivision meshes require tessellation: {prim.GetPath()}")
        return (
            np.asarray(mesh.GetPointsAttr().Get()),
            np.asarray(mesh.GetFaceVertexIndicesAttr().Get()),
            np.asarray(mesh.GetFaceVertexCountsAttr().Get()),
        )
    if prim.GetTypeName() in {"Capsule", "Cylinder", "Cone"}:
        points, faces = solid_topology(prim)
        return points, faces.ravel(), np.full(len(faces), 3)
    raise ValueError(f"Unsupported camera geometry {prim.GetTypeName()} at {prim.GetPath()}")


def write_vertex_normals(normals, indices, transform, output, prim):
    """Transform each vertex normal once, then expand it to triangle corners."""
    values = np.asarray(normals)
    transformed = np.empty_like(values)
    invalid = np.empty(len(values), dtype=bool)
    batch = 3 * 128 * 1024
    for start in range(0, len(values), batch):
        stop = min(start + batch, len(values))
        part = values[start:stop]
        # Use the same three-vector multiplication as the face-varying path.
        padding = (-len(part)) % 3
        if padding:
            part = np.pad(part, ((0, padding), (0, 0)), mode="edge")
        world = (part.reshape(-1, 3, 3) @ transform).reshape(-1, 3)[:stop - start]
        lengths = np.linalg.norm(world, axis=-1, keepdims=True)
        valid = np.isfinite(world).all(axis=1) & (lengths[:, 0] >= 1.e-12)
        invalid[start:stop] = ~valid
        np.divide(world, lengths, out=world, where=valid[:, None])
        transformed[start:stop] = world

    for start in range(0, len(indices), batch):
        stop = min(start + batch, len(indices))
        corners = indices[start:stop]
        if invalid[corners].any():
            raise ValueError(f"Invalid authored normals at {prim.GetPath()}")
        output[start:stop] = transformed[corners]


def triangles(prim, transform, number, textures):
    points, indices, counts = topology(prim)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or np.any(counts < 3):
        raise ValueError(f"Invalid mesh points or face counts: {prim.GetPath()}")
    if counts.sum() != len(indices) or np.any(indices < 0) or np.any(indices >= len(points)):
        raise ValueError(f"Invalid face indices: {prim.GetPath()}")
    triangular = counts.max(initial=3) == 3
    if triangular:
        ids = indices.reshape(-1, 3)
    else:
        starts = np.cumsum(counts) - counts
        repeats = counts - 2
        first = np.repeat(starts, repeats)
        within = np.arange(len(first)) - np.repeat(np.cumsum(repeats) - repeats, repeats)
        corners = np.column_stack((first, first + within + 1, first + within + 2))
        ids = indices[corners]
    out = np.empty(len(ids), dtype=TRIANGLE)
    # The ABI record is contiguous. Copy its defaults in one pass through a large mesh.
    record_bytes = np.dtype((np.void, TRIANGLE.itemsize))
    out.view(record_bytes)[:] = DEFAULT_TRIANGLE.reshape(1).view(record_bytes)
    out["points"] = (points @ transform[:3, :3] + transform[3, :3])[ids]
    out["instance"] = number
    out["double_sided"] = bool(UsdGeom.Gprim(prim).GetDoubleSidedAttr().Get())

    def face_varying(values: np.ndarray) -> np.ndarray:
        if triangular:
            return values[:len(indices)].reshape(len(ids), 3, *values.shape[1:])
        return values[corners]

    def uniform(values: np.ndarray) -> np.ndarray:
        if triangular and len(values) == len(counts):
            return values[:, None]
        return np.repeat(values, counts - 2, axis=0)[:, None]

    def per_corner(attribute):
        values = np.asarray(attribute.ComputeFlattened())
        mode = attribute.GetInterpolation()
        if mode in ("vertex", "varying"):
            return values[ids]
        if mode == "faceVarying":
            return face_varying(values)
        if mode == "uniform":
            return uniform(values)
        if mode == "constant" and len(values) == 1:
            return values[0]
        raise ValueError(f"Unsupported {attribute.GetPrimvarName()} interpolation: {mode}")

    color = UsdGeom.Gprim(prim).GetDisplayColorPrimvar()
    has_color = bool(color and color.HasValue())
    primvars = UsdGeom.PrimvarsAPI(prim)
    channels = {k: primvars.GetPrimvar("a100sim:" + k) for k in MATERIAL_CHANNELS}
    channels = {k: v for k, v in channels.items() if v and v.HasValue()}
    def bind_map(slot, path):
        out["maps"][:, slot, :] = register_texture(textures, path)

    if prim.IsA(UsdGeom.Mesh):
        mesh = UsdGeom.Mesh(prim)
        normals = mesh.GetNormalsAttr().Get()
        normal_attribute = primvars.FindPrimvarWithInheritance("normals")
        if normal_attribute and normal_attribute.HasValue():
            corners_normals = per_corner(normal_attribute)
        elif normals:
            values = np.asarray(normals)
            mode = mesh.GetNormalsInterpolation()
            if mode in ("vertex", "varying"):
                normal_transform = np.linalg.inv(transform[:3, :3]).T
                write_vertex_normals(values, ids, normal_transform, out["normals"], prim)
                corners_normals = None
            elif mode == "faceVarying":
                corners_normals = face_varying(values)
            elif mode == "uniform":
                corners_normals = uniform(values)
            elif mode == "constant":
                corners_normals = values[0]
            else:
                raise ValueError(f"Unsupported normal interpolation: {mode}")
        else:
            corners_normals = None
        if corners_normals is not None:
            world_normals = corners_normals @ np.linalg.inv(transform[:3, :3]).T
            lengths = np.linalg.norm(world_normals, axis=-1, keepdims=True)
            if not np.isfinite(world_normals).all() or np.any(lengths < 1.e-12):
                raise ValueError(f"Invalid authored normals at {prim.GetPath()}")
            out["normals"] = world_normals / lengths
    def oriented():
        left_handed = UsdGeom.Gprim(prim).GetOrientationAttr().Get() == "leftHanded"
        reflected = np.linalg.det(transform[:3, :3]) < 0
        if left_handed != reflected:
            for name in ("points", "colors", "metallic", "roughness", "uv", "normals"):
                out[name] = out[name][:, [0, 2, 1]]
        return out

    if apply_mdl_material(prim, out, per_corner, textures):
        return oriented()
    material_binding = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    textured_diffuse = False
    diffuse_scale = np.ones(3)
    preview = material_binding.ComputeSurfaceSource()[0] if material_binding else None
    diffuse = preview.GetInput("diffuseColor") if preview else None
    if diffuse and diffuse.HasConnectedSource():
        node, output, _ = diffuse.GetConnectedSource()
        tex = UsdShade.Shader(node.GetPrim())
        if tex.GetIdAttr().Get() == "UsdUVTexture":
            def parameter(name, default):
                socket = tex.GetInput(name)
                return socket.Get() if socket and socket.Get() is not None else default

            if (output != "rgb" or parameter("sourceColorSpace", "auto") not in ("auto", "sRGB")
                    or any(parameter(axis, "useMetadata") != "repeat" for axis in ("wrapS", "wrapT"))
                    or tuple(parameter("bias", (0.,)*4)) != (0.,)*4):
                raise ValueError(f"Unsupported USD diffuse texture sampling at {tex.GetPath()}")
            st = tex.GetInput("st")
            uv_source = st.GetConnectedSource() if st else None
            reader = UsdShade.Shader(uv_source[0].GetPrim()) if uv_source else None
            if not reader or reader.GetIdAttr().Get() != "UsdPrimvarReader_float2":
                raise ValueError(f"Unsupported USD texture coordinates at {tex.GetPath()}")
            uv = primvars.FindPrimvarWithInheritance(reader.GetInput("varname").Get())
            if not uv or not uv.HasValue():
                raise ValueError(f"Missing texture coordinates at {prim.GetPath()}")
            path = parameter("file", None)
            if not path or not path.resolvedPath:
                raise ValueError(f"Unresolved diffuse texture at {tex.GetPath()}")
            scale = np.asarray(parameter("scale", (1.,)*4))
            if scale.shape != (4,) or not np.isfinite(scale).all() or scale[3] != 1:
                raise ValueError(f"Invalid diffuse texture scale at {tex.GetPath()}")
            diffuse_scale = scale[:3]
            bind_map(0, path.resolvedPath)
            out["uv"] = per_corner(uv)
            textured_diffuse = True
    textured_normal = False
    normal = preview.GetInput("normal") if preview else None
    if normal and normal.HasConnectedSource():
        node, output, _ = normal.GetConnectedSource()
        tex = UsdShade.Shader(node.GetPrim())
        def normal_parameter(name, default):
            socket = tex.GetInput(name)
            return socket.Get() if socket and socket.Get() is not None else default
        if (tex.GetIdAttr().Get() != "UsdUVTexture" or output != "rgb"
                or normal_parameter("sourceColorSpace", "auto") != "raw"
                or any(normal_parameter(axis, "useMetadata") != "repeat" for axis in ("wrapS", "wrapT"))
                or tuple(normal_parameter("scale", (1.,)*4)) != (2.,2.,2.,1.)
                or tuple(normal_parameter("bias", (0.,)*4)) != (-1.,-1.,-1.,0.)):
            raise ValueError(f"Unsupported USD normal texture sampling at {tex.GetPath()}")
        st = tex.GetInput("st")
        uv_source = st.GetConnectedSource() if st else None
        reader = UsdShade.Shader(uv_source[0].GetPrim()) if uv_source else None
        if not reader or reader.GetIdAttr().Get() != "UsdPrimvarReader_float2":
            raise ValueError(f"Unsupported normal coordinates at {tex.GetPath()}")
        uv = primvars.FindPrimvarWithInheritance(reader.GetInput("varname").Get())
        if not uv or not uv.HasValue():
            raise ValueError(f"Missing normal texture coordinates at {prim.GetPath()}")
        coordinates = per_corner(uv)
        if textured_diffuse and not np.array_equal(coordinates, out["uv"]):
            raise ValueError(f"Normal and diffuse textures need distinct UV sets at {prim.GetPath()}")
        path = normal_parameter("file", None)
        if not path or not path.resolvedPath:
            raise ValueError(f"Unresolved normal texture at {tex.GetPath()}")
        bind_map(2, path.resolvedPath)
        out["uv"] = coordinates
        out["normal_mode"] = 1
        textured_normal = True
    material = read_usd_material(prim, vertex_color=has_color, channels=tuple(channels),
                                 textured_diffuse=textured_diffuse, textured_normal=textured_normal)["material"]
    base = material["base_color"]
    out["colors"] = (per_corner(color) if base["type"] == "mesh_attribute" else base["value"]) * diffuse_scale
    for key in MATERIAL_CHANNELS:
        value = material[key]
        values = per_corner(channels[key]) if isinstance(value, dict) else value
        if not np.all(np.isfinite(values)) or np.any(np.asarray(values) < 0) or np.any(np.asarray(values) > 1):
            raise ValueError(f"Invalid {key} at {prim.GetPath()}")
        out[key] = values
    return oriented()


def _acceleration_order(items):
    if not len(items) or len(items) > np.iinfo(np.int32).max // 2:
        raise ValueError("A camera scene requires a nonempty triangle array within the BVH index range")
    # The coordinates are interleaved with full PBR records. Finish all
    # bounds passes for one block while its triangle records are in cache.
    points = items["points"]
    lo = np.empty((len(points), 3), dtype=np.float32)
    hi = np.empty_like(lo)
    for start in range(0, len(points), 32768):
        stop = start + 32768
        a, b, c = points[start:stop].transpose(1, 0, 2)
        low = lo[start:stop]
        high = hi[start:stop]
        np.minimum(a, b, out=low)
        np.minimum(low, c, out=low)
        np.maximum(a, b, out=high)
        np.maximum(high, c, out=high)
    centers = (lo + hi) * 0.5
    # Morton-sort triangle centers and construct a balanced tree in vectorized levels.
    span = np.maximum(np.ptp(centers, axis=0), np.finfo(np.float32).eps)
    quant = ((centers - centers.min(axis=0)) * (1023 / span)).clip(0, 1023).astype(np.uint32)
    def spread(bits):
        bits = (bits | bits << 16) & 0x030000ff
        bits = (bits | bits << 8) & 0x0300f00f
        bits = (bits | bits << 4) & 0x030c30c3
        return (bits | bits << 2) & 0x09249249
    codes = spread(quant[:, 0]) | (spread(quant[:, 1]) << 1) | (spread(quant[:, 2]) << 2)
    order = np.argsort(codes, kind='stable')
    leaf_count = 1 << max(0, ((len(items) + 7) // 8 - 1).bit_length())
    if leaf_count > len(items):
        raise ValueError("Invalid camera acceleration tree size")
    nodes = np.zeros(2 * leaf_count - 1, NODE)
    first = np.arange(leaf_count, dtype=np.int64) * len(items) // leaf_count
    leaves = nodes[leaf_count - 1:]
    leaves['first'] = first
    leaves['count'] = np.diff(np.append(first, len(items)))
    leaves['lo'] = np.minimum.reduceat(lo[order], first, axis=0)
    leaves['hi'] = np.maximum.reduceat(hi[order], first, axis=0)
    level = leaf_count // 2
    while level:
        indices = np.arange(level - 1, 2 * level - 1)
        left, right = 2 * indices + 1, 2 * indices + 2
        nodes['lo'][indices] = np.minimum(nodes['lo'][left], nodes['lo'][right])
        nodes['hi'][indices] = np.maximum(nodes['hi'][left], nodes['hi'][right])
        nodes['first'][indices], nodes['right'][indices] = left, right
        level //= 2
    return order, nodes


def acceleration(items):
    order, nodes = _acceleration_order(items)
    return items[order], nodes


BVH_REUSE = "world-triangles-v1"


class AccelerationCache:
    """Retain one bounded world-space BVH and its exact ordering inputs."""

    def __init__(self, max_bytes=256 * 1024 * 1024):
        self.max_bytes = max_bytes
        self.entry = None

    def build(self, items, progress):
        points = items["points"]
        if self.entry is not None:
            order, nodes, previous = self.entry
            if len(points) == len(previous) and all(
                np.array_equal(points[order[start:start + 32768]].view(np.uint32),
                               previous[start:start + 32768].view(np.uint32))
                for start in range(0, len(points), 32768)
            ):
                if progress is not None:
                    progress("reusing_bvh")
                return items[order], nodes
        self.entry = None
        if progress is not None:
            progress("building_bvh")
        order, nodes = _acceleration_order(items)
        ordered = items[order]
        if order.nbytes + nodes.nbytes + points.nbytes <= self.max_bytes:
            self.entry = order, nodes, np.ascontiguousarray(ordered["points"])
        return ordered, nodes


class CameraScene:
    def __init__(self, stage, *, progress: Callable[[str], None] | None = None,
                 transient_cameras=(), acceleration_cache=None) -> None:
        cache = UsdGeom.XformCache()
        self.cameras = {}
        self.camera_exposures = {}
        self.metered_cameras = set()
        self.exposure_meters = {}
        self.meters = UsdGeom.GetStageMetersPerUnit(stage)
        parts, self.instances, self.classes = [], {}, {"background": 0}
        lighting = Lighting()
        self.exposure = 0.
        self.ambient = lighting.ambient
        textures = {}
        for prim in Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Imageable) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            matrix = np.array(cache.GetLocalToWorldTransform(prim))
            exposure = prim.GetAttribute("benchforge:exposure")
            if exposure and exposure.HasAuthoredValueOpinion():
                self.exposure = float(exposure.Get())
            if prim.IsA(UsdGeom.Camera) and str(prim.GetPath()) not in transient_cameras:
                self.add_camera(prim, matrix)
            lighting.add(prim, matrix)
            if not prim.IsA(UsdGeom.Gprim) or UsdGeom.Imageable(prim).ComputePurpose() not in ("default", "render"):
                continue
            number = len(self.instances) + 1
            item = prim
            label = "unlabeled"
            while item and not item.IsPseudoRoot():
                attr = item.GetAttribute("a100sim:semanticLabel")
                if attr and attr.Get():
                    label = str(attr.Get())
                    break
                item = item.GetParent()
            self.instances[str(number)] = {
                "prim_path": str(prim.GetPath()),
                "semantic_label": label,
                "semantic_id": self.classes.setdefault(label, len(self.classes)),
            }
            if progress is not None:
                progress("loading_geometry")
            parts.append(triangles(prim, matrix, number, textures))
        # Use the same camera and seed for previews, final views and worker migration.
        self.metering_reference = min(self.metered_cameras, default=None)
        self.metering_cameras = probe_cameras(self.metered_cameras)
        if not parts:
            raise ValueError("The camera scene contains no supported visible geometry")
        if not np.any(self.ambient) and not lighting.lights:
            self.ambient[:] = 0.65
        self.pixels = np.concatenate([pixels.reshape(-1,4) for _, pixels in textures.values()]) if textures else np.empty((0,4), dtype=np.uint8)
        textures.clear()
        items = np.concatenate(parts) if len(parts) > 1 else parts[0]
        parts.clear()
        if acceleration_cache is None:
            if progress is not None:
                progress("building_bvh")
            self.triangles, self.nodes = acceleration(items)
        else:
            self.triangles, self.nodes = acceleration_cache.build(items, progress)
        self.lights, self.environment_pixels = lighting.arrays()
        self.light_receipts = lighting.records

    def add_camera(self, prim, matrix, *, inherit_meter=False):
        camera = UsdGeom.Camera(prim)
        if camera.GetProjectionAttr().Get() == "perspective":
            path = str(prim.GetPath())
            tangent = camera.GetHorizontalApertureAttr().Get() / (2 * camera.GetFocalLengthAttr().Get())
            self.cameras[path] = (matrix, tangent, tuple(camera.GetClippingRangeAttr().Get()))
            self.camera_exposures[path] = camera.ComputeLinearExposureScale()
            if inherit_meter or uses_scene_meter(prim):
                self.metered_cameras.add(path)

    def prepare_device_scene(self, library, gpu):
        """Keep the immutable geometry, materials and traversal tree across views."""
        handle = ct.c_void_p()
        prepare = library.tianshu_prepare_render_scene
        prepare.argtypes = [ct.c_int] + [ct.c_void_p, ct.c_int] * 5 + [ct.POINTER(ct.c_void_p)]
        prepare.restype = ct.c_char_p
        error = prepare(gpu, *self.scene_buffers(), ct.byref(handle))
        if error:
            raise RuntimeError("COREX scene upload failed: " + error.decode())
        release = library.tianshu_release_render_scene
        release.argtypes = [ct.c_void_p]
        release.restype = None
        weakref.finalize(self, release, handle)
        return handle

    def scene_buffers(self):
        buffers = (self.pixels, self.environment_pixels, self.triangles, self.nodes, self.lights)
        return tuple(value for array in buffers for value in (array.ctypes.data, len(array)))

    def _render_linear(self, camera_path, size, spp, seed, *, yaw_degrees=0, bounces=None,
                       progress=None, tile_prefix=None, checkpoint=None, raster=False):
        if camera_path not in self.cameras:
            raise ValueError(f"Expected a perspective USD camera at {camera_path}")
        matrix, tangent, clip = self.cameras[camera_path]
        if yaw_degrees:
            angle = math.radians(yaw_degrees)
            cosine, sine = math.cos(angle), math.sin(angle)
            rotation = np.array([[cosine, 0, -sine], [0, 1, 0], [sine, 0, cosine]])
            matrix = matrix.copy()
            matrix[:3, :3] = rotation @ matrix[:3, :3]
        axes = matrix[:3, :3].copy()
        axes /= np.linalg.norm(axes, axis=1)[:, None]
        params = np.array(
            [
                *matrix[3, :3],
                *axes[0],
                *axes[1],
                *-axes[2],
                *self.ambient,
                tangent,
                *clip,
                self.meters,
            ],
            np.float32,
        )
        pixels = np.empty((size, size, 8), np.float32)
        ids = np.empty((size, size), np.int32)
        lib = ct.CDLL(os.environ["TIANSHU_CAMERA_LIBRARY"])
        record_size = getattr(lib, "tianshu_triangle_record_bytes", None)
        if record_size is None:
            raise RuntimeError("COREX camera library requires the visibility ABI update")
        record_size.restype = ct.c_size_t
        if record_size() != TRIANGLE.itemsize:
            raise RuntimeError("COREX camera triangle record layout differs from its renderer")
        bounces = path_bounces() if bounces is None else bounces
        primary = None
        timings = {}
        device_scene = None
        gpu = int(os.environ.get("TIANSHU_DEVICE_ORDINAL", os.environ["ISAACSIM_GPU_INDEX"]))
        native_raster = raster in ("resident", "sparse")
        sparse_shadows = raster in ("sparse", "pytorch3d-sparse")
        if raster:
            if not hasattr(self, "_raster_kernels"):
                self._raster_kernels = set()
            if raster not in self._raster_kernels:
                started = time.perf_counter()
                if progress is not None:
                    progress(0, size * size, phase="initializing_raster")
                prepare_kernels = lib.tianshu_prepare_raster_kernels
                prepare_kernels.argtypes = [ct.c_int, ct.c_int, ct.c_int]
                prepare_kernels.restype = ct.c_char_p
                error = prepare_kernels(gpu, int(native_raster), int(sparse_shadows))
                if error:
                    raise RuntimeError("COREX raster kernel initialization failed: " + error.decode())
                self._raster_kernels.add(raster)
                timings["kernel_init_ms"] = (time.perf_counter() - started) * 1000
            if native_raster or sparse_shadows or raster == "pytorch3d-resident":
                started = time.perf_counter()
                if progress is not None:
                    progress(0, size * size, phase="preparing_gpu_scene")
                if not hasattr(self, "_device_scene"):
                    self._device_scene = self.prepare_device_scene(lib, gpu)
                device_scene = self._device_scene
                timings["scene_upload_ms"] = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            if progress is not None:
                progress(0, size * size, phase="rasterizing")
            if native_raster:
                primary = ct.c_void_p()
                visibility = lib.tianshu_raster_resident
                visibility.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int, ct.POINTER(ct.c_void_p)]
                visibility.restype = ct.c_char_p
                error = visibility(device_scene, params.ctypes.data, size, ct.byref(primary))
                if error:
                    raise RuntimeError("COREX compact rasterization failed: " + error.decode())
                primary_ptr = primary
            else:
                from tianshu.raster import RasterScene

                if not hasattr(self, "raster_scene"):
                    self.raster_scene = RasterScene(self.triangles)
                primary = self.raster_scene.fragments(params, size)
                primary_ptr = primary.data_ptr()
            timings["primary_visibility_ms"] = (time.perf_counter() - started) * 1000
            render = lib.tianshu_shade_resident if device_scene is not None else lib.tianshu_shade_raster
            bounces = 0
        else:
            render = lib.tianshu_render_v7
        ptr, integer = ct.c_void_p, ct.c_int
        render.argtypes = [
            integer,
            ptr,
            integer,
            integer,
            integer,
            ct.c_uint,
            ptr,
            integer,
            ptr,
            integer,
            ptr,
            integer,
            ptr,
            integer,
            ptr,
            integer,
            ptr,
            ptr,
            ptr,
        ]
        if device_scene is not None:
            render.argtypes = [ptr, ptr, integer, ct.c_uint, integer, ptr, ptr, ptr, ptr, integer]
        elif raster:
            render.argtypes = render.argtypes[:3] + render.argtypes[5:] + [ptr]
        render.restype = ct.c_char_p
        pci = ct.create_string_buffer(32)
        progress_type = ct.CFUNCTYPE(None, integer, integer)
        set_progress = getattr(lib, "tianshu_set_render_progress", None) if progress is not None else None
        set_start_pixel = None
        first_pixel = 0
        if tile_prefix is not None:
            old_pixels, old_ids, prefix_details = tile_prefix
            first_pixel = len(old_ids)
            if old_pixels.shape != (first_pixel, 8) or not 0 < first_pixel <= size * size:
                raise ValueError("Invalid COREX tile prefix shape")
            pixels.reshape(-1, 8)[:first_pixel] = old_pixels
            ids.reshape(-1)[:first_pixel] = old_ids
            set_start_pixel = lib.tianshu_set_render_start_pixel
            set_start_pixel.argtypes = [integer]
            set_start_pixel.restype = None
        expected = os.environ.get("ISAACSIM_GPU_PCI", "").lower()[-12:]
        checkpoint_type = ct.CFUNCTYPE(integer, integer)
        set_checkpoint = getattr(lib, "tianshu_set_tile_checkpoint", None) if checkpoint is not None else None
        checkpoint_error = None
        if set_checkpoint is not None:
            set_checkpoint.argtypes = [checkpoint_type]
            set_checkpoint.restype = None

            def checkpoint_tile(done):
                nonlocal checkpoint_error
                try:
                    actual = pci.value.decode()
                    if expected and actual.lower()[-12:] != expected:
                        raise RuntimeError(f"COREX rendered on {actual}, expected PCI {expected}")
                    checkpoint(done, pixels.reshape(-1, 8), ids.reshape(-1), actual)
                except Exception as error:
                    checkpoint_error = error
                    return 0
                return 1

            checkpoint_callback = checkpoint_type(checkpoint_tile)
            set_checkpoint(checkpoint_callback)
        if set_progress is not None:
            set_progress.argtypes = [progress_type]
            set_progress.restype = None
            callback = progress_type(progress)
            set_progress(callback)
        if set_start_pixel is not None:
            set_start_pixel(first_pixel)
        started = time.perf_counter()
        if raster and progress is not None:
            progress(first_pixel, size * size)
        try:
            output = (pixels.ctypes.data, ids.ctypes.data, pci)
            if device_scene is not None:
                error = render(device_scene, params.ctypes.data, size, seed, len(self.lights),
                               *output, primary_ptr, int(sparse_shadows))
            else:
                error = render(gpu, params.ctypes.data, size, *(() if raster else (spp, bounces)), seed,
                               *self.scene_buffers(), *output, *((primary_ptr,) if raster else ()))
        finally:
            if set_start_pixel is not None:
                set_start_pixel(0)
            if set_progress is not None:
                set_progress(progress_type())
            if set_checkpoint is not None:
                set_checkpoint(checkpoint_type())
        if checkpoint_error is not None:
            raise checkpoint_error
        if error:
            raise RuntimeError("COREX render failed: " + error.decode())
        if expected and pci.value.decode().lower()[-12:] != expected:
            raise RuntimeError(f"COREX rendered on {pci.value.decode()}, expected PCI {expected}")
        timings['shade_and_readback_ms'] = (time.perf_counter() - started) * 1000
        output_pci = prefix_details["gpu_pci"] if first_pixel == size * size else pci.value.decode()
        return pixels, ids, matrix, tangent, bounces, output_pci, timings

    def meter_scene(self, raster=False, progress=None, *, policy=RIG_METER_POLICY):
        """Probe the same camera rig and share its gain within each render mode."""
        key = (raster, policy)
        if key in self.exposure_meters:
            return self.exposure_meters[key]
        started = time.perf_counter()
        legacy = policy == LEGACY_METER_POLICY
        size = METER_SIZE if legacy else RIG_METER_SIZE
        spp = 1 if raster else METER_SPP if legacy else RIG_METER_SPP
        bounces = 0 if raster else METER_BOUNCES
        paths = (self.metering_reference,) if legacy else self.metering_cameras
        probes = []
        for path in paths:
            probe_started = time.perf_counter()
            pixels, ids, *_ = self._render_linear(path, size, spp, METER_SEED,
                                                   bounces=bounces, raster=raster, progress=progress)
            samples = (scene_meter if legacy else meter_samples)(pixels[:, :, :3], ids)
            probes.append({**samples, "camera": path,
                           "elapsed_ms": (time.perf_counter() - probe_started) * 1000})
        self.exposure_meters[key] = {
            **(probes[0] if legacy else rig_meter(probes)), "policy": policy,
            "probes": probes, "probe_elapsed_ms": (time.perf_counter() - started) * 1000,
            "size": size, "spp": spp, "seed": METER_SEED, "path_bounces": bounces,
            "render_mode": "hybrid" if raster else "path_trace",
        }
        return self.exposure_meters[key]

    def render(self, camera_path, image, size, spp, seed, annotations, *,
               yaw_degrees=0, bounces=None, progress=None, tile_prefix=None, checkpoint=None, raster=False,
               meter_policy=RIG_METER_POLICY):
        meter = None
        meter_started = time.perf_counter()
        if camera_path in self.metered_cameras and self.metering_reference is not None:
            probe_progress = None
            if (raster, meter_policy) not in self.exposure_meters and progress is not None:
                completed = len(tile_prefix[1]) if tile_prefix is not None else 0

                def probe_progress(_done, _total, *, phase="metering_exposure"):
                    progress(completed, size * size, phase=phase)

                probe_progress(0, 0)
            meter = self.meter_scene(raster, probe_progress, policy=meter_policy)
        meter_ms = (time.perf_counter() - meter_started) * 1000
        pixels, ids, matrix, tangent, bounces, output_pci, timings = self._render_linear(
            camera_path, size, spp, seed, yaw_degrees=yaw_degrees, bounces=bounces, progress=progress,
            tile_prefix=tile_prefix, checkpoint=checkpoint, raster=raster)
        started = time.perf_counter()
        gain = self.camera_exposures[camera_path] * (meter["gain"] if meter else 1.0)
        rgb, photometry = display_rgb(pixels[:, :, :3], gain, meter=meter, measure_median=size <= 128 and spp <= 8)
        Image.fromarray(rgb).save(image, format="PNG")
        result = self.frame_receipt(camera_path, image, size, spp, bounces, matrix, tangent, output_pci)
        result.update(photometry=photometry, linear_exposure_scale=gain, exposure_meter_ms=meter_ms,
                      camera_library_abi=TRIANGLE.itemsize,
                      primary_surface_visibility="usd_orientation_and_sidedness/v1")
        if "linear_luminance_median" in photometry:
            result["linear_luminance_median"] = photometry["linear_luminance_median"]
        if raster:
            timings["color_and_encoding_ms"] = (time.perf_counter() - started) * 1000
            native_raster = raster in ("resident", "sparse")
            library = ct.CDLL(os.environ["TIANSHU_CAMERA_LIBRARY"])
            finite_samples = getattr(library, "tianshu_hybrid_shadow_samples", lambda: 4)()
            environment_samples = getattr(library, "tianshu_hybrid_environment_samples", lambda: 0)()
            result.update(camera_library=os.environ["TIANSHU_CAMERA_LIBRARY"],
                          hybrid_finite_light_samples=finite_samples,
                          hybrid_environment_samples_per_component=environment_samples)
            if raster in ("sparse", "pytorch3d-sparse"):
                blocks = ((size + 3) // 4) ** 2
                result["shadow_ray_budget_per_light"] = [
                    blocks * (finite_samples if light[12] == 2 or (light[12] == 1 and light[14] > 0) else 1)
                    if light[12] != 3 and light[13] else 0 for light in self.lights
                ]
            result.update(renderer=("CoreX compact raster with PBR and ray-traced shadows" if native_raster
                                    else "PyTorch3D with CoreX PBR and ray-traced shadows"),
                          render_mode="hybrid", raster_strategy=raster, spp=1, render_timings_ms=timings,
                          sampling="Perspective-correct rasterized surfaces and CoreX direct illumination")
        if tile_prefix is not None:
            _, old_ids, prefix_details = tile_prefix
            result["resumed_tile_pixels"] = len(old_ids)
            result["resumed_tile_gpu_pci"] = prefix_details["gpu_pci"]
            result["resumed_tile_sources"] = prefix_details["sources"]
        if raster:
            annotation_started = time.perf_counter()
        if annotations:
            lut = np.array([0] + [i["semantic_id"] for i in self.instances.values()], np.uint32)
            arrays = {
                "valid": ids != 0,
                "instance_id": ids.astype(np.uint32),
                "semantic_id": lut[ids],
                "depth_m": pixels[:, :, 3],
                "range_m": pixels[:, :, 4],
                "normal_world": pixels[:, :, 5:],
            }
            metadata = {
                "instances": self.instances,
                "classes": {str(v): k for k, v in self.classes.items()},
                "backend": result["renderer"],
                "render_backend": "tianshu",
                "depth_unit": "meter",
                "depth_convention": "camera-forward Z",
                "normal_frame": "world",
            }
            result["annotations"] = write_primary_surfaces(Path(image).with_suffix(""), arrays, metadata, use_zstd=True)
            if raster:
                timings["annotation_encoding_ms"] = (time.perf_counter() - annotation_started) * 1000
        return result

    def frame_receipt(self, camera_path, image, size, spp, bounces, matrix, tangent, pci):
        return {
            "image": str(image),
            "camera": camera_path,
            "camera_world": matrix.T.tolist(),
            "fov_degrees": math.degrees(2 * math.atan(tangent)),
            "renderer": renderer_name(bounces),
            "backend": "tianshu",
            "render_backend": "tianshu",
            "native_rtx": False,
            "cpu_fallback": False,
            "resolution": [size, size],
            "spp": spp,
            "size": size,
            "requested_spp": spp,
            "path_bounces": bounces,
            "exposure": self.exposure,
            "linear_exposure_scale": self.camera_exposures[camera_path],
            "light_receipts": self.light_receipts,
            "sampling": (
                f"COREX GGX and diffuse Monte Carlo paths, up to {bounces} indirect bounces; pixel-center geometry buffers"
                if bounces
                else "COREX direct lighting; pixel-center geometry buffers"
            ),
            "gpu_pci": pci,
        }
