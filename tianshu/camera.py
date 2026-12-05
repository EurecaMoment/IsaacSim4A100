"""Render the current OpenUSD stage on the selected COREX device."""

import ctypes as ct
import math
import os
from pathlib import Path

import numpy as np
from a100sim.annotations import write_primary_surfaces
from a100sim.materials import MATERIAL_CHANNELS, read_usd_material
from a100sim.solid_geometry import solid_topology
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
        ("maps", "<i4", (2, 3)),
    ]
)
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


def triangles(prim, transform, number, textures):
    points, indices, counts = topology(prim)
    if points.ndim != 2 or points.shape[1] != 3 or not np.isfinite(points).all() or np.any(counts < 3):
        raise ValueError(f"Invalid mesh points or face counts: {prim.GetPath()}")
    if counts.sum() != len(indices) or np.any(indices < 0) or np.any(indices >= len(points)):
        raise ValueError(f"Invalid face indices: {prim.GetPath()}")
    starts = np.cumsum(counts) - counts
    repeats = counts - 2
    first = np.repeat(starts, repeats)
    within = np.arange(len(first)) - np.repeat(np.cumsum(repeats) - repeats, repeats)
    corners = np.column_stack((first, first + within + 1, first + within + 2))
    ids = indices[corners]
    out = np.empty(len(ids), TRIANGLE)
    out["points"] = (points @ transform[:3, :3] + transform[3, :3])[ids]
    out["instance"] = number

    def per_corner(attribute):
        values = np.asarray(attribute.ComputeFlattened())
        modes = {"vertex": ids, "varying": ids, "faceVarying": corners}
        mode = attribute.GetInterpolation()
        if mode in modes:
            return values[modes[mode]]
        if mode == "uniform":
            return np.repeat(values, repeats, axis=0)[:, None]
        if mode == "constant" and len(values) == 1:
            return values[0]
        raise ValueError(f"Unsupported {attribute.GetPrimvarName()} interpolation: {mode}")

    color = UsdGeom.Gprim(prim).GetDisplayColorPrimvar()
    has_color = bool(color and color.HasValue())
    primvars = UsdGeom.PrimvarsAPI(prim)
    channels = {k: primvars.GetPrimvar("a100sim:" + k) for k in MATERIAL_CHANNELS}
    channels = {k: v for k, v in channels.items() if v and v.HasValue()}
    out["maps"] = -1
    material_binding = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    shader = material_binding.ComputeSurfaceSource("mdl")[0] if material_binding else None
    if shader and shader.GetPrim().GetAttribute("info:mdl:sourceAsset:subIdentifier").Get() == "OmniPBR":
        def input_value(shader, name, default):
            socket = shader.GetInput(name)
            value = socket.Get() if socket else None
            return default if value is None else value

        def texture_path(shader, name):
            value = input_value(shader, name, None)
            if not value:
                return None
            path = value.resolvedPath or value.path
            if not Path(path).is_file():
                raise ValueError(f"Missing texture for {name} on {prim.GetPath()}: {path}")
            return path
        if texture_path(shader, "normalmap_texture"):
            raise ValueError("OmniPBR normal map requires tangent-frame mapping")
        out["colors"] = input_value(shader, "diffuse_color_constant", [1, 1, 1])
        albedo = texture_path(shader, "diffuse_texture")
        orm = texture_path(shader, "ORM_texture") if input_value(shader, "enable_ORM_texture", False) else None
        for slot, path in enumerate((albedo, orm)):
            if not path:
                continue
            if path not in textures:
                with Image.open(path) as image:
                    pixels = np.ascontiguousarray(image.convert("RGBA"), dtype=np.uint8)
                offset = sum(data.size // 4 for _, data in textures.values())
                textures[path] = ((offset, pixels.shape[1], pixels.shape[0]), pixels)
            out["maps"][:, slot, :] = textures[path][0]
        if albedo or orm:
            out["uv"] = per_corner(primvars.GetPrimvar("st"))
        out["metallic"] = input_value(shader, "metallic_texture_influence" if orm else "metallic_constant", 1 if orm else 0)
        out["roughness"] = input_value(shader, "reflection_roughness_texture_influence" if orm else "reflection_roughness_constant", 1 if orm else .5)
        return out
    material = read_usd_material(prim, vertex_color=has_color, channels=tuple(channels))["material"]
    base = material["base_color"]
    out["colors"] = per_corner(color) if base["type"] == "mesh_attribute" else base["value"]
    for key in MATERIAL_CHANNELS:
        value = material[key]
        values = per_corner(channels[key]) if isinstance(value, dict) else value
        if not np.all(np.isfinite(values)) or np.any(np.asarray(values) < 0) or np.any(np.asarray(values) > 1):
            raise ValueError(f"Invalid {key} at {prim.GetPath()}")
        out[key] = values
    return out


def acceleration(items):
    if not len(items) or len(items) > np.iinfo(np.int32).max // 2:
        raise ValueError("A camera scene requires a nonempty triangle array within the BVH index range")
    lo, hi = items["points"].min(axis=1), items["points"].max(axis=1)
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
    return items[order], nodes


class CameraScene:
    def __init__(self, stage):
        cache = UsdGeom.XformCache()
        self.cameras = {}
        self.meters = UsdGeom.GetStageMetersPerUnit(stage)
        parts, self.instances, self.classes = [], {}, {"background": 0}
        self.ambient = np.zeros(3)
        self.lights = []
        textures = {}
        for prim in Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies()):
            if not prim.IsA(UsdGeom.Imageable) or UsdGeom.Imageable(prim).ComputeVisibility() == "invisible":
                continue
            matrix = np.array(cache.GetLocalToWorldTransform(prim))
            if prim.IsA(UsdGeom.Camera):
                camera = UsdGeom.Camera(prim)
                if camera.GetProjectionAttr().Get() == "perspective":
                    tangent = camera.GetHorizontalApertureAttr().Get() / (2 * camera.GetFocalLengthAttr().Get())
                    self.cameras[str(prim.GetPath())] = (matrix, tangent, tuple(camera.GetClippingRangeAttr().Get()))
            if (
                prim.IsA(UsdLux.DomeLight)
                or prim.IsA(UsdLux.RectLight)
                or prim.IsA(UsdLux.SphereLight)
                or prim.IsA(UsdLux.DistantLight)
            ):
                light = UsdLux.LightAPI(prim)
                energy = (
                    np.array(light.GetColorAttr().Get())
                    * light.GetIntensityAttr().Get()
                    * 2 ** light.GetExposureAttr().Get()
                )
                if prim.IsA(UsdLux.DomeLight):
                    self.ambient += energy
                elif prim.IsA(UsdLux.DistantLight):
                    # A USD distant light emits along its local -Z axis.
                    self.lights.append([*(matrix[2, :3] / np.linalg.norm(matrix[2, :3])), *energy, *([0] * 6), 1])
                else:
                    if prim.IsA(UsdLux.RectLight):
                        rect = UsdLux.RectLight(prim)
                        edge_u = matrix[0, :3] * rect.GetWidthAttr().Get()
                        edge_v = matrix[1, :3] * rect.GetHeightAttr().Get()
                        area = np.linalg.norm(np.cross(edge_u, edge_v))
                        if area > 0:
                            self.lights.append([*matrix[3, :3], *(energy * area), *edge_u, *edge_v, 2])
                    else:
                        self.lights.append([*matrix[3, :3], *energy, *([0] * 6), 0])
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
            parts.append(triangles(prim, matrix, number, textures))
        if not parts:
            raise ValueError("The camera scene contains no supported visible geometry")
        if not np.any(self.ambient) and not self.lights:
            self.ambient[:] = 0.65
        self.pixels = np.concatenate([pixels.reshape(-1,4) for _, pixels in textures.values()]) if textures else np.empty((0,4), dtype=np.uint8)
        self.triangles, self.nodes = acceleration(np.concatenate(parts))
        self.lights = np.ascontiguousarray(self.lights, dtype=np.float32).reshape(-1, 13)

    def render(self, camera_path, image, size, spp, seed, annotations, *, yaw_degrees=0, bounces=None):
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
        bounces = path_bounces() if bounces is None else bounces
        render = lib.tianshu_render_v5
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
            ptr,
            ptr,
        ]
        render.restype = ct.c_char_p
        pci = ct.create_string_buffer(32)
        error = render(
            int(os.environ["ISAACSIM_GPU_INDEX"]),
            params.ctypes.data,
            size,
            spp,
            bounces,
            seed,
            self.pixels.ctypes.data, len(self.pixels),
            self.triangles.ctypes.data,
            len(self.triangles),
            self.nodes.ctypes.data,
            len(self.nodes),
            self.lights.ctypes.data,
            len(self.lights),
            pixels.ctypes.data,
            ids.ctypes.data,
            pci,
        )
        if error:
            raise RuntimeError("COREX render failed: " + error.decode())
        expected = os.environ.get("ISAACSIM_GPU_PCI", "").lower()[-12:]
        if expected and pci.value.decode().lower()[-12:] != expected:
            raise RuntimeError(f"COREX rendered on {pci.value.decode()}, expected PCI {expected}")
        linear = np.maximum(pixels[:, :, :3], 0)
        rgb = np.where(linear <= 0.0031308, 12.92 * linear, 1.055 * np.power(linear, 1 / 2.4) - 0.055)
        Image.fromarray(np.rint(rgb.clip(0, 1) * 255).astype(np.uint8)).save(image, format="PNG")
        result = {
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
            "sampling": (
                f"COREX GGX and diffuse Monte Carlo paths, up to {bounces} indirect bounces; pixel-center geometry buffers"
                if bounces
                else "COREX direct lighting; pixel-center geometry buffers"
            ),
            "gpu_pci": pci.value.decode(),
        }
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
                "backend": renderer_name(bounces),
                "render_backend": "tianshu",
                "depth_unit": "meter",
                "depth_convention": "camera-forward Z",
                "normal_frame": "world",
            }
            result["annotations"] = write_primary_surfaces(Path(image).with_suffix(""), arrays, metadata)
        return result
