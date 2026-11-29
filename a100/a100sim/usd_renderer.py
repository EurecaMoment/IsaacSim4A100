"""Render a live Isaac USD stage without requiring an RTX renderer.

This adapter covers polygon meshes and USD solid primitives, perspective cameras,
constant dome lights and rectangular lights. A mesh may provide a standard
3DGS PLY via a100sim:gaussianAsset. Unsupported render schemas raise an error
instead of silently dropping them. This is an external renderer adapter, not
a replacement implementation of Isaac Replicator or RTX sensor extensions.
"""

import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

import drjit as dr
import mitsuba as mi
import numpy as np
from pxr import Usd, UsdGeom, UsdLux

mi.set_variant(os.environ.get("A100SIM_RENDER_VARIANT", "scalar_rgb"))
from . import hybrid_integrator
from .gaussian import load_gaussians, shape_dict
from .materials import MATERIAL_CHANNELS, read_usd_material, read_mesh_channels


def world_matrix(prim, cache):
    return np.asarray(cache.GetLocalToWorldTransform(prim), dtype=np.float64).T.copy()


def surface_material(prim, vertex_color=False, channels=()):
    return mi.load_dict(read_usd_material(prim, vertex_color=vertex_color, channels=channels))


def mesh_shape(prim, matrix):
    from .scenes.meshes import mesh_shape as native_mesh
    return native_mesh(prim, matrix)


def solid_shape(prim, matrix):
    """Tessellate round USD solids, preserving their authored axis and caps."""
    kind = prim.GetTypeName()
    schema = {"Capsule": UsdGeom.Capsule, "Cylinder": UsdGeom.Cylinder, "Cone": UsdGeom.Cone}[kind](prim)
    radius, height = float(schema.GetRadiusAttr().Get()), float(schema.GetHeightAttr().Get())
    axis = str(schema.GetAxisAttr().Get())
    segments = 32
    if kind == "Capsule":
        rings = [(radius * math.cos(a), -height / 2 + radius * math.sin(a))
                 for a in np.linspace(-math.pi / 2, 0, 9)]
        rings += [(radius * math.cos(a), height / 2 + radius * math.sin(a))
                  for a in np.linspace(0, math.pi / 2, 9)]
    elif kind == "Cylinder":
        rings = [(0, -height / 2), (radius, -height / 2), (radius, height / 2), (0, height / 2)]
    else:
        rings = [(0, -height / 2), (radius, -height / 2), (0, height / 2)]
    points = np.asarray([[r * math.cos(a), r * math.sin(a), z]
                         for r, z in rings for a in np.linspace(0, 2 * math.pi, segments, endpoint=False)])
    if axis == "X":
        points = points[:, [2, 0, 1]]
    elif axis == "Y":
        points = points[:, [1, 2, 0]]
    elif axis != "Z":
        raise ValueError(f"Unsupported USD primitive axis: {axis}")
    faces = []
    for ring in range(len(rings) - 1):
        for j in range(segments):
            a, b = ring * segments + j, ring * segments + (j + 1) % segments
            c, d = a + segments, b + segments
            faces.extend(((a, b, d), (a, d, c)))
    props = mi.Properties()
    props["bsdf"] = surface_material(prim)
    shape = mi.Mesh(str(prim.GetPath()), vertex_count=len(points), face_count=len(faces), props=props)
    params = mi.traverse(shape)
    params["vertex_positions"] = (points @ matrix[:3, :3].T + matrix[:3, 3]).astype(np.float32).reshape(-1)
    params["faces"] = np.asarray(faces, np.uint32).reshape(-1)
    params.update()
    return shape


def add_stage_geometry(scene, stage, mode, cache):
    """Compile visible geometry, materials and lights into a Mitsuba scene description."""
    sources, unsupported = [], []
    for prim in Usd.PrimRange.Stage(stage, Usd.TraverseInstanceProxies()):
        if not prim.IsActive():
            continue
        imageable = UsdGeom.Imageable(prim)
        if imageable and imageable.ComputeVisibility() == UsdGeom.Tokens.invisible:
            continue
        if imageable and imageable.ComputePurpose() in (UsdGeom.Tokens.guide, UsdGeom.Tokens.proxy):
            continue
        key = str(prim.GetPath()).replace("/", "_")
        matrix = world_matrix(prim, cache) if prim.IsA(UsdGeom.Xformable) else np.eye(4)
        if prim.IsA(UsdGeom.Mesh):
            gaussian = prim.GetAttribute("a100sim:gaussianAsset")
            if mode == "gaussian" and gaussian and gaussian.Get():
                value = gaussian.Get()
                path = value.resolvedPath or value.path
                data = load_gaussians(path)
                scene[key] = shape_dict(data, matrix=matrix)
                source = {
                    "prim": str(prim.GetPath()),
                    "kind": "gaussian",
                    "asset": path,
                    "gaussians": len(data["means"]),
                    "world_matrix": matrix.tolist(),
                }
            else:
                scene[key] = mesh_shape(prim, matrix)
                source = {
                    "prim": str(prim.GetPath()),
                    "kind": "mesh",
                    "triangles": len(UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get()),
                    "world_matrix": matrix.tolist(),
                }
            sources.append(source)
        elif prim.IsA(UsdGeom.Sphere):
            radius = float(UsdGeom.Sphere(prim).GetRadiusAttr().Get())
            scene[key] = {
                "type": "sphere",
                "to_world": mi.ScalarTransform4f(matrix) @ mi.ScalarTransform4f.scale(radius),
                "bsdf": surface_material(prim),
            }
            sources.append({"prim": str(prim.GetPath()), "kind": "sphere", "world_matrix": matrix.tolist()})
        elif prim.IsA(UsdGeom.Cube):
            size_value = float(UsdGeom.Cube(prim).GetSizeAttr().Get())
            scene[key] = {
                "type": "cube",
                "to_world": mi.ScalarTransform4f(matrix) @ mi.ScalarTransform4f.scale(size_value / 2),
                "bsdf": surface_material(prim),
            }
            sources.append({"prim": str(prim.GetPath()), "kind": "cube", "world_matrix": matrix.tolist()})
        elif prim.GetTypeName() in ("Capsule", "Cylinder", "Cone"):
            scene[key] = solid_shape(prim, matrix)
            sources.append({"prim": str(prim.GetPath()), "kind": prim.GetTypeName().lower(), "world_matrix": matrix.tolist()})
        elif prim.IsA(UsdLux.DomeLight) or prim.IsA(UsdLux.RectLight):
            light = UsdLux.LightAPI(prim)
            rgb = np.asarray(light.GetColorAttr().Get(), np.float64)
            rgb *= float(light.GetIntensityAttr().Get()) * 2 ** float(light.GetExposureAttr().Get())
            if prim.IsA(UsdLux.DomeLight):
                dome = UsdLux.DomeLight(prim)
                if dome.GetTextureFileAttr().Get():
                    raise ValueError("Textured dome lights require an envmap adapter")
                scene[key] = {"type": "constant", "radiance": {"type": "rgb", "value": rgb.tolist()}}
            else:
                rect = UsdLux.RectLight(prim)
                transform = matrix @ np.diag(
                    [float(rect.GetWidthAttr().Get()) / 2, -float(rect.GetHeightAttr().Get()) / 2, -1, 1]
                )
                scene[key] = {
                    "type": "rectangle",
                    "to_world": mi.ScalarTransform4f(transform),
                    "emitter": {"type": "area", "radiance": {"type": "rgb", "value": rgb.tolist()}},
                }
            sources.append({"prim": str(prim.GetPath()), "kind": prim.GetTypeName(), "radiance": rgb.tolist()})
        elif prim.IsA(UsdGeom.Gprim) or prim.HasAPI(UsdLux.LightAPI):
            unsupported.append(f"{prim.GetPath()} ({prim.GetTypeName()})")
    if unsupported:
        raise ValueError("Unsupported USD rendering schemas: " + ", ".join(unsupported))
    return sources


def _batch_sensor(specs, size):
    film = specs[0][3]["film"]
    batch = {"type": "batch", "film": {**film, "width": size * len(specs)}}
    for index, (_, _, _, sensor) in enumerate(specs):
        batch[f"camera_{index:04d}"] = {key: value for key, value in sensor.items() if key != "film"}
    return batch


def _ordered_mesh_scene(geometry, sources):
    """Give each sampler index the same emitter on independent CUDA workers."""
    # The dictionary scene loader can reorder its children even with parallel=False.
    # Scene builds its emitter sampling table in Properties iteration order.
    properties = mi.Properties("scene")
    prim_for_key = {source["prim"].replace("/", "_"): source["prim"] for source in sources}
    for name in sorted(geometry):
        if name == "type":
            continue
        child = geometry[name]
        if isinstance(child, dict):
            child = mi.load_dict({**child, "id": child.get("id", name)}, parallel=False)
        if isinstance(child, mi.Shape) and child.id() not in (name, prim_for_key[name]):
            # mi.Mesh's constructor takes a mesh name, independent of Object.id().
            # A dictionary scene would assign its property key to an unnamed mesh.
            child.set_id(name)
        properties[name] = child
    return mi.Scene(properties)


def _render_budget(backend, size, view_count, spp):
    # Bound the live CUDA film to two 1-Mpixel views. Keep room for OptiX
    # traversal, materials and the annotations on a shared device.
    group_size = view_count
    if backend == "cuda_ad_rgb":
        configured = os.environ.get("A100SIM_CAPTURE_GROUP_VIEWS", "2")
        if configured not in {"1", "2"}:
            raise ValueError("A100SIM_CAPTURE_GROUP_VIEWS must be 1 or 2")
        group_size = min(view_count, int(configured), max(1, (2 * 1024**2) // size**2))
    if backend not in {"cuda_ad_rgb", "llvm_ad_rgb"}:
        return group_size, spp
    limit = min(spp, max(1, (4 * 1024**2) // (size**2 * group_size)))
    # Mitsuba accumulates these passes into a single film with exactly spp samples.
    pass_spp = next(count for count in range(limit, 0, -1) if spp % count == 0)
    return group_size, pass_spp


def _write_camera_group(views, metrics, started, on_view):
    """Publish views in order after their host RGB, labels, previews and arrays have closed."""
    from .annotations import write_primary_surfaces

    frames = []
    for index, destination, rgb, annotation_inputs, frame in views:
        tick = time.perf_counter()
        # A NumPy RGB array uses Mitsuba's CPU Bitmap conversion and PNG writer.
        mi.util.write_bitmap(str(destination), rgb, write_async=False)
        metrics["rgb_output_seconds"] += time.perf_counter() - tick
        if annotation_inputs is not None:
            tick = time.perf_counter()
            frame["annotations"] = write_primary_surfaces(destination.with_suffix(""), *annotation_inputs)
            metrics["annotation_write_seconds"] += time.perf_counter() - tick
        if on_view is not None:
            on_view(index, frame)
        frames.append(frame)
    metrics["annotation_seconds"] = metrics["annotation_trace_seconds"] + metrics["annotation_write_seconds"]
    metrics["ready_seconds"] = time.perf_counter() - started
    return frames


def render_stage(stage, camera_path, mode, output, size=512, spp=64, seed=42, gaussian_gain=1.0,
                 annotations=False, cameras=None, individual_views=False, on_view=None, resident_cache=None,
                 _linear_partition=None, _annotation_prefix=None, _return_linear_film=False):
    if mi.variant() not in {"cuda_ad_rgb", "llvm_ad_rgb", "scalar_rgb"}:
        raise RuntimeError("Render variant must be cuda_ad_rgb, llvm_ad_rgb, or scalar_rgb")
    expected_backend = {
        "cuda_ad_rgb": dr.JitBackend.CUDA,
        "llvm_ad_rgb": dr.JitBackend.LLVM,
        "scalar_rgb": dr.JitBackend.Invalid,
    }[mi.variant()]
    if expected_backend != dr.JitBackend.Invalid and not dr.has_backend(expected_backend):
        raise RuntimeError(f"The selected Mitsuba backend is unavailable: {mi.variant()}")
    render_backend = mi.variant()
    cpu_fallback = render_backend != "cuda_ad_rgb"
    renderer = {
        "cuda_ad_rgb": "Mitsuba CUDA path tracer",
        "llvm_ad_rgb": "Mitsuba CPU LLVM path tracer",
        "scalar_rgb": "Mitsuba CPU scalar path tracer",
    }[render_backend]
    if mode not in ("mesh", "gaussian"):
        raise ValueError("mode must be mesh or gaussian")
    if annotations and mode != "mesh":
        raise ValueError("Primary-surface annotations currently require mesh mode")
    started = time.perf_counter()
    cache = UsdGeom.XformCache(Usd.TimeCode.Default())
    camera = UsdGeom.Camera.Get(stage, camera_path)
    if not camera or camera.GetProjectionAttr().Get() != "perspective":
        raise ValueError("a perspective USD camera is required")
    camera_world = world_matrix(camera.GetPrim(), cache)
    origin = camera_world[:3, 3]
    fov = math.degrees(
        2 * math.atan(float(camera.GetHorizontalApertureAttr().Get()) / (2 * float(camera.GetFocalLengthAttr().Get())))
    )
    base_sensor = {
        "type": "perspective", "fov": fov, "fov_axis": "x",
        "to_world": mi.ScalarTransform4f.look_at(
            origin=origin, target=origin - camera_world[:3, 2], up=camera_world[:3, 1]),
        "film": {"type": "hdrfilm", "width": size, "height": size, "pixel_format": "rgb",
                 "rfilter": {"type": "box"}},
    }
    if _linear_partition is not None:
        base_sensor["sampler"] = {"type": "independent"}
    group_size, pass_spp = _render_budget(render_backend, size, len(cameras) if cameras is not None else 1, spp)
    integrator_config = {"type": "a100_hybrid_path" if mode == "gaussian" else "path", "max_depth": 6}
    if pass_spp < spp:
        integrator_config["samples_per_pass"] = pass_spp
    if mode == "gaussian":
        integrator_config.update(max_events=512, gaussian_gain=float(gaussian_gain))
    integrator = mi.load_dict(integrator_config)
    # Only the immutable stage owns this entry. Keep input sensors, films,
    # samplers and request-specific integrators outside its lifetime.
    resident = resident_cache if resident_cache is not None else {}
    geometry_hit = (resident.get("stage") is stage and resident.get("backend") == render_backend
                    and resident.get("mode") == mode)
    setup_timing = {"geometry_material_seconds": 0.0, "scene_build_seconds": 0.0, "surface_ids_seconds": 0.0}
    if not geometry_hit:
        resident.clear()
        tick = time.perf_counter()
        geometry = {"type": "scene"}
        sources = add_stage_geometry(geometry, stage, mode, cache)
        if expected_backend != dr.JitBackend.Invalid:
            dr.sync_thread()
        setup_timing["geometry_material_seconds"] = time.perf_counter() - tick
        tick = time.perf_counter()
        compiled = (_ordered_mesh_scene(geometry, sources) if render_backend == "cuda_ad_rgb" and mode == "mesh"
                    else mi.load_dict(geometry))
        if expected_backend != dr.JitBackend.Invalid:
            dr.sync_thread()
        setup_timing["scene_build_seconds"] = time.perf_counter() - tick
        resident.update(stage=stage, backend=render_backend, mode=mode, scene=compiled, sources=sources,
                        geometry_cache_id=uuid4().hex)
    scene, sources = resident["scene"], resident["sources"]
    geometry_metrics = {"geometry_cache_hit": geometry_hit, "geometry_builds": int(not geometry_hit),
                        "geometry_cache_id": resident["geometry_cache_id"]}
    camera_specs = None
    if cameras is not None:
        camera_specs = []
        for path in cameras:
            selected = UsdGeom.Camera.Get(stage, path)
            if not selected or selected.GetProjectionAttr().Get() != "perspective":
                raise ValueError(f"A perspective USD camera is required: {path}")
            matrix = world_matrix(selected.GetPrim(), cache)
            angle = math.degrees(2 * math.atan(float(selected.GetHorizontalApertureAttr().Get()) /
                                               (2 * float(selected.GetFocalLengthAttr().Get()))))
            sensor = {**base_sensor, "fov": angle, "to_world": mi.ScalarTransform4f.look_at(
                origin=matrix[:3, 3], target=matrix[:3, 3] - matrix[:3, 2], up=matrix[:3, 1])}
            camera_specs.append((path, matrix, angle, sensor))
    surface_ids = None
    if annotations:
        if "surface_ids" not in resident:
            tick = time.perf_counter()
            from .annotations import prepare_surface_ids
            resident["surface_ids"] = prepare_surface_ids(scene, stage, sources)
            if expected_backend != dr.JitBackend.Invalid:
                dr.sync_thread()
            setup_timing["surface_ids_seconds"] = time.perf_counter() - tick
        surface_ids = resident["surface_ids"]
    setup_seconds = time.perf_counter() - started
    setup_timing["other_setup_seconds"] = setup_seconds - sum(setup_timing.values())
    geometry_metrics["setup_timing"] = setup_timing
    def write_view(camera_path, camera_world, fov, sensor, output, setup_seconds):
        tick = time.perf_counter()
        image = mi.render(scene, sensor=sensor, integrator=integrator, spp=spp, seed=seed)
        dr.eval(image)
        dr.sync_thread()
        render_seconds = time.perf_counter() - tick
        output.parent.mkdir(parents=True, exist_ok=True)
        t_write = time.perf_counter()
        if _linear_partition is None:
            mi.util.write_bitmap(str(output), image, write_async=False)
            product = {"image": output.name}
        else:
            product = {**_linear_partition,
                       "stage_identifier": stage.GetRootLayer().identifier, "samples_per_pass": pass_spp}
            if _return_linear_film:
                product["linear_film"] = np.array(image, dtype=np.float32, copy=True)
            else:
                from .sample_shards import write_linear_film
                write_linear_film(output, image)
                product["linear_path"] = str(output.resolve())
        write_seconds = time.perf_counter() - t_write
        annotation_started = time.perf_counter()
        annotation_result = None
        if annotations:
            from .annotations import capture_primary_surfaces

            prefix = output.with_suffix("") if _annotation_prefix is None else Path(_annotation_prefix).resolve()
            prefix.parent.mkdir(parents=True, exist_ok=True)
            annotation_result = capture_primary_surfaces(scene, stage, sources, camera_world, prefix,
                                                         sensor=sensor, surface_ids=surface_ids)
        return {
            **geometry_metrics,
            "write_seconds": write_seconds,
            "annotation_seconds": time.perf_counter() - annotation_started if annotations else 0.0,
            "mode": mode,
            "renderer": renderer,
            "render_backend": render_backend,
            "native_rtx": False,
            "cpu_fallback": cpu_fallback,
            "resolution": [size, size],
            "spp": spp,
            "gaussian_gain": float(gaussian_gain) if mode == "gaussian" else None,
            "setup_seconds": setup_seconds,
            "render_seconds": render_seconds,
            **product,
            "camera": camera_path,
            "camera_world": camera_world.tolist(),
            "fov_degrees": fov,
            "usd_sources": sources,
            **({"annotations": annotation_result} if annotation_result else {}),
        }

    output = Path(output)
    if camera_specs is None or (individual_views and len(camera_specs) == 1):
        if camera_specs is None:
            return write_view(camera_path, camera_world, fov, mi.load_dict(base_sensor), output, setup_seconds)
        path, matrix, angle, config = camera_specs[0]
        frame = write_view(path, matrix, angle, mi.load_dict(config), output / "view_0.png", setup_seconds)
        group = {"first_camera_index": 0, "camera_count": 1, "samples_per_pass": pass_spp, "spp": spp,
                 "render_seconds": frame["render_seconds"], "rgb_output_seconds": frame["write_seconds"],
                 "annotation_seconds": frame["annotation_seconds"], "ready_seconds": time.perf_counter() - started}
        if on_view is not None:
            on_view(0, frame)
        return {**geometry_metrics, "frames": [frame], "render_launches": 1, "camera_parallelism": 1,
                "setup_seconds": setup_seconds, "render_seconds": frame["render_seconds"],
                "annotation_seconds": frame["annotation_seconds"], "render_groups": [group]}
    output.mkdir(parents=True, exist_ok=True)
    from .annotations import read_primary_surfaces

    overlap = render_backend == "cuda_ad_rgb" and len(camera_specs) > group_size
    frames, groups = [], []
    render_seconds = 0.0

    def read_views(specs, pixels, start, metrics):
        # This generator is always consumed on the rendering thread.
        for local, (path, matrix, angle, sensor_config) in enumerate(specs):
            index = start + local
            destination = output / (f"view_{index}.png" if individual_views else f"camera-{index:03d}.png")
            annotation_inputs = None
            if annotations:
                tick = time.perf_counter()
                annotation_inputs = read_primary_surfaces(scene, stage, sources, matrix, mi.load_dict(sensor_config),
                                                          surface_ids, owned_arrays=overlap)
                metrics["annotation_trace_seconds"] += time.perf_counter() - tick
            frame = {"image": destination.name if individual_views else str(destination),
                     "camera": path, "camera_world": matrix.tolist(), "fov_degrees": angle,
                     "resolution": [size, size], "spp": spp, "mode": mode, "native_rtx": False,
                     "cpu_fallback": cpu_fallback, "render_backend": render_backend}
            yield index, destination, pixels[:, local * size:(local + 1) * size], annotation_inputs, frame

    executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="capture-output") if overlap else nullcontext()
    with executor as writer:
        pending = None
        try:
            for start in range(0, len(camera_specs), group_size):
                specs = camera_specs[start:start + group_size]
                config = specs[0][3] if len(specs) == 1 else _batch_sensor(specs, size)
                sensor = mi.load_dict(config)
                tick = time.perf_counter()
                launch_seconds = tick - started
                image = mi.render(scene, sensor=sensor, integrator=integrator, spp=spp, seed=seed)
                dr.eval(image)
                dr.sync_thread()
                duration = time.perf_counter() - tick
                render_seconds += duration
                # At most one prior group is writing while the current group exposes.
                if pending is not None:
                    previous, pending = pending, None
                    frames.extend(previous.result())
                tick = time.perf_counter()
                pixels = np.asarray(image).copy()
                del image
                metrics = {"first_camera_index": start, "camera_count": len(specs), "samples_per_pass": pass_spp,
                           "spp": spp, "render_started_seconds": launch_seconds, "render_seconds": duration,
                           "rgb_output_seconds": time.perf_counter() - tick, "annotation_trace_seconds": 0.0,
                           "annotation_write_seconds": 0.0}
                groups.append(metrics)
                views = read_views(specs, pixels, start, metrics)
                if writer is None:
                    frames.extend(_write_camera_group(views, metrics, started, on_view))
                else:
                    # Capture all render-thread and CUDA-owned data before dispatch.
                    pending = writer.submit(_write_camera_group, list(views), metrics, started, on_view)
        finally:
            if pending is not None:
                frames.extend(pending.result())
    annotation_seconds = sum(group["annotation_seconds"] for group in groups)
    return {**geometry_metrics, "frames": frames, "setup_seconds": setup_seconds, "render_seconds": render_seconds,
            "annotation_seconds": annotation_seconds, "camera_parallelism": group_size,
            "render_groups": groups, "render_launches": math.ceil(len(camera_specs) / group_size), "usd_sources": sources,
            "renderer": renderer, "render_backend": render_backend,
            "native_rtx": False, "cpu_fallback": cpu_fallback}



def render_cameras(stage, cameras, directory, size=512, spp=32, annotations=True):
    """Render simultaneous camera views while sharing scene/BVH and CUDA work."""
    return render_stage(stage, cameras[0], "mesh", directory, size=size, spp=spp,
                        annotations=annotations, cameras=cameras)


def render_sample_shard(stage, camera_path, *, size, total_spp, shard_index, shard_count, output,
                        seed=42, resident_cache=None, annotation_prefix=None, return_film=False):
    """Expose one logical sampler stream and return or persist its linear sample mean."""
    from .sample_shards import sample_partition

    partition = sample_partition(total_spp, shard_index, shard_count, seed)
    if type(size) is not int or not 64 <= size <= 2048:
        raise ValueError("Sample shard image size must be 64 to 2048")
    if mi.variant() != "cuda_ad_rgb":
        raise ValueError("GPU sample sharding requires cuda_ad_rgb")
    if annotation_prefix is not None and shard_index != 0:
        raise ValueError("Only sample shard zero can export annotations")
    output = Path(output)
    if not return_film and output.suffix != ".npy":
        raise ValueError("A sample shard requires a private .npy output file")
    return render_stage(stage, camera_path, "mesh", output, size=size, spp=partition["spp"],
                        seed=partition["seed"], annotations=annotation_prefix is not None,
                        resident_cache=resident_cache, _linear_partition=partition, _annotation_prefix=annotation_prefix,
                        _return_linear_film=return_film)


def render_matched_view(stage, camera_path, *, size, spp, output, annotations, resident_cache, seed=42):
    """Run all four sample streams on one GPU, tracing primary annotations only once."""
    from .sample_shards import merge_ordered_films

    exposures = []
    def films():
        for index in range(4):
            row = render_sample_shard(
                stage, camera_path, size=size, total_spp=spp, shard_index=index, shard_count=4,
                output=output, seed=seed, resident_cache=resident_cache, return_film=True,
                annotation_prefix=Path(output).with_suffix("") if annotations and index == 0 else None)
            exposures.append({key: row[key] for key in ("sample_begin", "spp", "seed", "geometry_builds",
                                                        "geometry_cache_hit", "render_seconds")})
            yield row
    frame = merge_ordered_films(films(), output, total_spp=spp, shard_count=4, in_memory=True)
    return {**frame, "render_seconds": sum(part["render_seconds"] for part in exposures), "_exposures": exposures}
