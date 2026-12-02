"""Render original retained USD materials and authored cameras through Isaac Sim RTX."""

import asyncio
from contextlib import contextmanager
from functools import partial
import json
import math
import os
import time
import zipfile
from pathlib import Path
from uuid import uuid4

import numpy as np
from pxr import Ar, Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade

from a100sim.scenes.physics_state import validate_retained_poses
from a100sim.scenes.sessions import Sessions, prim_path
from a100sim.service_queue import integer, persist
from .png_writer import encode_png, frame_writer


@contextmanager
def rtx_light_units(stage):
    """Convert SceneProgram radiance lights using the same factor as RTX snapshots."""
    layer = Sdf.Layer.CreateAnonymous("rtx-light-units.usda")
    session = stage.GetSessionLayer()
    session.subLayerPaths.insert(0, layer.identifier)
    try:
        with Usd.EditContext(stage, layer):
            for prim in stage.Traverse():
                unit = prim.GetAttribute("benchforge:intensityUnit")
                if unit and unit.Get() == "linear_radiance" and prim.HasAPI(UsdLux.LightAPI):
                    intensity = UsdLux.LightAPI(prim).GetIntensityAttr()
                    intensity.Set(float(intensity.Get()) * 300.0)
            # Labels and render-only opinions must leave the retained stage untouched.
            yield
    finally:
        session.subLayerPaths.remove(layer.identifier)


def calibration(stage, camera_path):
    camera = UsdGeom.Camera(stage.GetPrimAtPath(prim_path(camera_path)))
    if not camera or camera.GetProjectionAttr().Get() != UsdGeom.Tokens.perspective:
        raise ValueError("a perspective USD camera is required")
    model = camera.GetCamera(Usd.TimeCode.Default())
    return {
        "camera": camera_path,
        "camera_world": np.asarray(camera.ComputeLocalToWorldTransform(Usd.TimeCode.Default())).T.tolist(),
        "fov_degrees": model.GetFieldOfView(Gf.Camera.FOVHorizontal),
    }


def write_annotated_frame(image, path, arrays, arrays_path, ready, frame):
    encode_png(image, path)
    with zipfile.ZipFile(arrays_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        for name, array in arrays.items():
            with archive.open(name + ".npy", "w", force_zip64=True) as member:
                np.lib.format.write_array(member, array, allow_pickle=False)
    if ready:
        ready(frame)


def capture_view(samples, directory, size, info, submit, ready):
    image = np.asarray(samples["rgb"])
    if image.shape[:2] != (size, size) or image.ndim != 3 or image.shape[2] < 3:
        raise RuntimeError("RTX returned an incomplete RGB frame")
    path = directory / "render.png"
    rgb = image[:, :, :3].copy()
    result = {**info, "image": str(path), "resolution": [size, size],
              "native_rtx": True, "cpu_fallback": False, "replicator": True,
              "render_backend": "omni.hydra.rtx", "renderer": "RayTracedLighting"}
    if "depth" not in samples:
        return result, submit(encode_png, rgb, path)
    depth = np.asarray(samples["depth"], dtype=np.float32).reshape(size, size)
    ranges = np.asarray(samples["range"], dtype=np.float32).reshape(size, size)
    normals = np.asarray(samples["normals"], dtype=np.float32)[..., :3]
    semantic = samples["semantic"]
    instance = samples["instance"]
    if normals.shape != (size, size, 3):
        raise RuntimeError("RTX returned an incomplete normal buffer")
    valid = np.isfinite(depth) & (depth > 0) & np.isfinite(ranges)
    semantic_ids = np.asarray(semantic["data"], dtype=np.uint32).reshape(size, size)
    instance_ids = np.asarray(instance["data"], dtype=np.uint32).reshape(size, size)
    classes = {str(key): fields["class"] for key, fields in semantic["info"]["idToLabels"].items()}
    paths = instance["info"]["idToLabels"]
    instances = {}
    # The instance annotator maps each leaf USD prim to its pixel id.
    for identifier, index in zip(*np.unique(instance_ids, return_index=True)):
        prim_path = paths.get(str(identifier), paths.get(int(identifier)))
        if isinstance(prim_path, str) and prim_path.startswith("/"):
            semantic_id = int(semantic_ids.flat[index])
            instances[str(identifier)] = {"prim_path": prim_path, "semantic_id": semantic_id,
                                          "semantic_label": classes.get(str(semantic_id), "")}
    arrays_path = directory / "annotations.npz"
    # Replicator owns its annotator buffers. Hand only independent CPU data to the writers.
    arrays = dict(depth_m=np.where(valid, depth, 0), range_m=np.where(valid, ranges, 0),
                  valid=valid, normal_world=np.where(valid[..., None], normals, 0),
                  semantic_id=semantic_ids.copy(), instance_id=instance_ids.copy())
    labels_path = directory / "labels.json"
    labels = {"backend": "Isaac Sim RTX Replicator", "native_rtx": True, "replicator": True,
              "depth_convention": "camera-forward Z", "range_convention": "distance from camera origin",
              "normal_frame": "world", "normal_source": "Isaac Sim Replicator normals",
              "classes": classes, "instances": instances}
    persist(labels_path, labels)
    result["annotations"] = {"arrays": str(arrays_path), "labels": str(labels_path)}
    return result, submit(write_annotated_frame, rgb, path, arrays, arrays_path, ready, result)


def camera_buffers(products, size, count, tiled):
    """Read each native AOV once per product and expose views over the returned buffers."""
    for product in products:
        # Device-backed render vars cross to host only when the finished frame is requested.
        buffers = dict(product.get("saved_buffers", {}))
        buffers.update({key: reader.get_data(device="cpu") for key, reader in product["annotators"].items()
                        if key not in buffers})
        if not tiled:
            yield buffers
            continue
        columns = math.ceil(math.sqrt(count))
        shape = (math.ceil(count / columns) * size, columns * size)
        for value in buffers.values():
            data = value["data"] if isinstance(value, dict) else value
            if np.shape(data)[:2] != shape:
                raise RuntimeError(f"Native tiled AOV shape {np.shape(data)} does not match {shape}")
        for i in range(count):
            row, column = divmod(i, columns)
            tile = np.s_[row * size:(row + 1) * size, column * size:(column + 1) * size]
            yield {key: ({**value, "data": value["data"][tile]} if isinstance(value, dict) else value[tile])
                   for key, value in buffers.items()}


def render_settings():
    """Snapshot operator settings once per job, including optional atomically replaced overrides."""
    options = {"product_limit": os.environ.get("RTX4090_RETAINED_PRODUCT_LIMIT", "8"),
               "warmup_frames": os.environ.get("RTX4090_RETAINED_WARMUP_FRAMES", "2"),
               "tiled": os.environ.get("RTX4090_RETAINED_TILED", "1") == "1",
               "aov_device": "cuda", "defer_geometry": True}
    path = os.environ.get("RTX4090_RETAINED_RENDER_SETTINGS")
    if path:
        overrides = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(overrides, dict) or overrides.keys() - options.keys():
            raise ValueError("Unknown retained render settings")
        options.update(overrides)
    options["product_limit"] = integer(options["product_limit"], "retained product limit", 1, 32)
    options["warmup_frames"] = integer(options["warmup_frames"], "warmup frames", 0, 120)
    if (type(options["tiled"]) is not bool or type(options["defer_geometry"]) is not bool
            or options["aov_device"] not in ("cpu", "cuda")):
        raise ValueError("Invalid retained tile or AOV device setting")
    return options


def tiled_render_product(rep, cameras, size):
    import carb

    # Unique Hydra texture names prevent a previous group's camera relationship from
    # being reused after the group count or resolution changes on the retained stage.
    product = rep.create.render_product_tiled(cameras, (size, size), name=f"Retained_{uuid4().hex}")
    settings = carb.settings.get_settings()
    settings.set_int("/rtx/viewTile/resolution/0", size)
    settings.set_int("/rtx/viewTile/resolution/1", size)
    return product


def attach_capture_annotators(rep, item, names, device):
    for key, name in names.items():
        params = {"init_params": {"colorize": False}} if key in ("instance", "semantic") else {}
        if key in ("rgb", "depth", "range", "normals"):
            params["device"] = device
        annotator = rep.AnnotatorRegistry.get_annotator(name, **params)
        item["annotators"][key] = annotator
        annotator.attach([item["product"]])


def single_frozen_step(rep, queue):
    step = asyncio.ensure_future(rep.orchestrator.step_async(rt_subframes=1, delta_time=0.0, pause_timeline=True))
    deadline = time.monotonic() + float(os.environ.get("RTX4090_FRAME_TIMEOUT_SECONDS", "600"))
    while not step.done():
        queue.app.update()
        if not step.done() and time.monotonic() > deadline:
            step.cancel()
            raise TimeoutError("Retained RTX frozen step timed out")
    step.result()


def initialize_capture_gate(rep, queue, camera, names, device, subframes):
    # The dispatch graph must exist when the production annotators are attached.
    # Bootstrap its first stopped-timeline capture on a disposable product, without
    # advancing physics or publishing any images from this initialization.
    if subframes <= 1 or rep.orchestrator.get_sim_times_to_write():
        return False
    products = []
    try:
        item = {"product": rep.create.render_product(camera, (64, 64)), "annotators": {}}
        products.append(item)
        attach_capture_annotators(rep, item, names, device)
        single_frozen_step(rep, queue)
    finally:
        queue._shutdown_frame_render({"products": products})
        queue.app.update()
    return True


def capture_loop_settings():
    import carb
    import omni.graph.core as og

    settings = carb.settings.get_settings()
    keys = ["/app/vsync", "/rtx/ecoMode/enabled", "/rtx/hydra/supportMultiTickRate",
            "/omni/replicator/captureOnPlay"]
    for loop in ("main", "present", "rendering_0"):
        keys.extend(f"/app/runLoops/{loop}/{key}" for key in ("rateLimitEnabled", "rateLimitFrequency"))
    result = {key: settings.get(key) for key in keys}
    gate = og.get_node_by_path("/Render/PostProcess/SDGPipeline/DispatchSync")
    result["dispatch_sync_enabled"] = gate.get_attribute("inputs:enabled").get() if gate else None
    return result


class RetainedSessions(Sessions):
    def __init__(self, root, queue):
        super().__init__(root)
        self.queue = queue

    def create_physics(self, stage):
        return self.queue.create_physics(stage)

    def mdl_library(self):
        return Path(os.environ["ISAAC_SIM_DIR"]) / "kit/mdl/core/Base"

    def _resolve_omnipbr(self, stage):
        """Resolve legacy and packaged copies of the installed OmniPBR module."""
        resolved = []
        packaged_modules = {}
        installed = self.mdl_library() / "OmniPBR.mdl"
        layer = stage.GetEditTarget().GetLayer()
        for prim in stage.Traverse():
            if not prim.IsA(UsdShade.Shader):
                continue
            shader = UsdShade.Shader(prim)
            source = shader.GetSourceAsset("mdl")
            attr = prim.GetAttribute("info:mdl:sourceAsset:subIdentifier")
            if not source or not attr or attr.Get() != "OmniPBR":
                continue
            legacy = source.path == "OmniPBR.mdl" and attr.GetTypeName() == Sdf.ValueTypeNames.String
            if legacy:
                path = Path(source.resolvedPath) if source.resolvedPath else installed
            else:
                package = source.resolvedPath or source.path
                if not Ar.IsPackageRelativePath(package):
                    continue
                if package not in packaged_modules:
                    outer, member = Ar.SplitPackageRelativePathInner(package)
                    packaged_modules[package] = False
                    if Path(member).name == installed.name and Path(outer).is_file() and installed.is_file():
                        with zipfile.ZipFile(outer) as archive:
                            # OpenUSD packages the shader but misses MDL-to-MDL imports.
                            # Use the installed library only for an identical module.
                            packaged_modules[package] = archive.read(member) == installed.read_bytes()
                if not packaged_modules[package]:
                    continue
                path = installed
            if attr.GetTypeName() == Sdf.ValueTypeNames.String:
                spec = Sdf.CreatePrimInLayer(layer, prim.GetPath())
                token = Sdf.AttributeSpec(spec, attr.GetName(), Sdf.ValueTypeNames.Token, Sdf.VariabilityUniform)
                token.default = "OmniPBR"
            if shader.GetSourceAssetSubIdentifier("mdl") != "OmniPBR":
                raise ValueError(f"Cannot resolve OmniPBR shader subidentifier on {prim.GetPath()}")
            if not path.is_file():
                raise ValueError(f"OmniPBR material module is unavailable: {path}")
            shader.SetSourceAsset(Sdf.AssetPath(str(path)), "mdl")
            # Older BenchForge materials store a glTF ORM multiplier alongside the texture.
            # OmniPBR samples G and B via lerp(constant, texture, influence). With a zero
            # constant this gives exactly the intended multiplier * texture for every pixel.
            roughness = shader.GetInput("RoughnessMultiplier")
            orm = shader.GetInput("ORM_texture")
            enabled = shader.GetInput("enable_ORM_texture")
            if roughness and orm and orm.Get() and enabled and enabled.Get():
                for channel, constant, multiplier in (
                    ("reflection_roughness_texture_influence", "reflection_roughness_constant", roughness.Get()),
                    ("metallic_texture_influence", "metallic_constant", 1.0),
                ):
                    if not shader.GetInput(channel):
                        shader.CreateInput(channel, Sdf.ValueTypeNames.Float).Set(multiplier)
                        shader.CreateInput(constant, Sdf.ValueTypeNames.Float).Set(0.0)
                roughness.GetAttr().Block()
            resolved.append(str(prim.GetPath()))
        return resolved

    def scene_preview(self, stage, metadata, values, directory):
        if set(values) - {"camera", "size", "spp"}:
            raise ValueError("Unsupported preview fields")
        values = {"cameras": [values["camera"]], "size": values.get("size", 256),
                  "spp": values.get("spp", 1), "annotations": False}
        frame = self._render(stage, metadata, values, directory)["frames"][0]
        stat = (self.root / metadata["session_id"] / "stage.usdc").stat()
        return {"image": frame["image"], "scene_version": f'{metadata["session_id"]}:{stat.st_mtime_ns}:{stat.st_size}'}

    def scene_capture(self, stage, metadata, values, directory):
        if metadata["observation"] is None:
            raise ValueError("Settle the scene before capture")
        validate_retained_poses(stage, metadata["observation"]["bodies"])
        return self._render(stage, metadata, values, directory)

    def _render(self, stage, metadata, values, directory):
        from a100sim.scenes.capture_cameras import capture_camera_views

        if set(values) - {"cameras", "camera_views", "size", "spp", "annotations"}:
            raise ValueError("Unsupported capture fields")
        with capture_camera_views(stage, values) as (cameras, view_ids), rtx_light_units(stage):
            resolved = self._resolve_omnipbr(stage)
            views = [calibration(stage, camera) for camera in cameras]
            if view_ids is not None:
                for view, view_id in zip(views, view_ids):
                    view["view_id"] = view_id
            result = self._render_views(stage, metadata, values, directory, views)
            if resolved:
                result["resolved_omnipbr_shaders"] = resolved
            return result

    def _render_views(self, stage, metadata, values, directory, views):
        import omni.timeline
        from isaacsim.core.experimental.utils.semantics import add_labels

        size = integer(values.get("size", 768), "size", 64, 2048)
        subframes = integer(values.get("spp", 32), "spp", 1, 1024)
        timeline = omni.timeline.get_timeline_interface()
        if timeline.is_playing():
            timeline.pause()
        self.queue._configure_rtx()
        annotations = values.get("annotations", True)
        if annotations:
            for prim in stage.Traverse():
                label = prim.GetAttribute("a100sim:semanticLabel")
                if label and label.Get():
                    add_labels(prim, labels=[str(label.Get())])
        names = {"rgb": "rgb"}
        if annotations:
            names.update(depth="distance_to_image_plane", range="distance_to_camera", normals="normals",
                         instance="instance_id_segmentation", semantic="semantic_segmentation")
        # Every group observes the same paused stage and camera overlay. Limit simultaneous
        # Hydra render products on the 24 GiB 4090 independently of the requested view count.
        settings = render_settings()
        limit = settings["product_limit"]
        ready = partial(self.queue.publish_retained_frame, metadata) if "camera_views" in values and annotations else None
        groups = []
        frames = []
        group_writes = []
        self.queue._progress(phase="rendering", frames_done=0, frames_total=len(views))
        # Replicator objects stay on the Kit thread. Only owned CPU copies can outlive a group's products.
        with frame_writer(len(views)) as submit:
            for start in range(0, len(views), limit):
                group = views[start:start + limit]
                results, timing, readback_end, writes = self._render_group(
                    group, start, directory, size, subframes, names, ready, settings, submit)
                frames.extend(results)
                groups.append(timing)
                group_writes.append((readback_end, writes))
                if ready is None:  # Annotated retained captures publish progress after each completed writer.
                    done = sum(future.done() and future.exception() is None
                               for _, previous in group_writes for future in previous)
                    self.queue._progress(phase="rendering", frames_done=done, frames_total=len(views))
            drain_start = time.monotonic()
        drain_seconds = time.monotonic() - drain_start
        for timing, (readback_end, writes) in zip(groups, group_writes):
            last_write, last_write_unix = max(future.result() for future in writes)
            timing["last_write_unix"] = last_write_unix
            timing["writer_tail_seconds"] = max(0.0, last_write - readback_end)
            timing["write_seconds"] = timing["readback_seconds"] + timing["writer_tail_seconds"]
            print(f"RTX_RETAINED_GROUP {timing}", flush=True)
        self.queue._progress(phase="rendering", frames_done=len(frames), frames_total=len(views))
        return {"frames": frames, "physics_tick": metadata["physics_tick"], "cpu_fallback": False,
                "native_rtx": True, "replicator": True, "render_groups": groups,
                "writer_drain_seconds": drain_seconds, "render_launches": len(groups),
                "camera_parallelism": min(limit, len(views))}

    def _render_group(self, views, start, directory, size, subframes, names, ready, settings, submit):
        import omni.replicator.core as rep

        products = []
        # A tiled Hydra product shares the first camera's lens across its tiles.
        # Separate render products still run in the same frozen orchestrator step.
        same_lens = all(math.isclose(view["fov_degrees"], views[0]["fov_degrees"], abs_tol=1e-6)
                        for view in views)
        tiled = (len(views) > 1 and same_lens and settings["tiled"]
                 and callable(getattr(rep.create, "render_product_tiled", None)))
        warmup_frames = settings["warmup_frames"]
        aov_device = f"cuda:{self.queue.gpu}" if settings["aov_device"] == "cuda" else "cpu"
        # Capture geometry once on the frozen pose after saving the full RGB exposure.
        # Single-subframe captures can acquire all requested channels in their existing step.
        geometry = ({key: name for key, name in names.items() if key != "rgb"}
                    if settings["defer_geometry"] and subframes > 1 else {})
        started = time.monotonic()
        print(f"RTX_RETAINED_GROUP first={start} count={len(views)} tiled={tiled} subframes={subframes} phase=attach", flush=True)
        try:
            cameras = [view["camera"] for view in views]
            primed = initialize_capture_gate(rep, self.queue, cameras[0], names, aov_device, subframes)
            initialized = time.monotonic()
            for camera in ([cameras] if tiled else cameras):
                if tiled:
                    product = tiled_render_product(rep, camera, size)
                else:
                    product = rep.create.render_product(camera, (size, size))
                item = {"product": product, "annotators": {}}
                products.append(item)
                attach_capture_annotators(rep, item, {"rgb": "rgb"} if geometry else names, aov_device)
            attached = time.monotonic()
            print(f"RTX_RETAINED_GROUP first={start} phase=warmup", flush=True)
            for _ in range(warmup_frames):
                self.queue.app.update()
            warmed = time.monotonic()
            render_start_unix = time.time()
            print(f"RTX_RETAINED_GROUP first={start} phase=render", flush=True)
            # These native per-product OmniGraph nodes distinguish how often the annotators ran
            # from how often Python fetched their final CPU buffers. Inspect one representative product.
            nodes = {key: annotator.get_node() for key, annotator in products[0]["annotators"].items()}
            graph_counts = {key: node.get_compute_count() for key, node in nodes.items()}
            boundaries = sorted({math.ceil(subframes * i / 4) for i in range(1, 5)})
            segments = []
            last_tick = 0
            mark = warmed
            step = asyncio.ensure_future(rep.orchestrator.step_async(
                rt_subframes=subframes, delta_time=0.0, pause_timeline=True))
            deadline = time.monotonic() + float(os.environ.get("RTX4090_FRAME_TIMEOUT_SECONDS", "600"))
            while not step.done():
                self.queue.app.update()
                engine = getattr(rep.orchestrator, "_orchestrator", None)
                tick = getattr(engine, "_subframe", None)
                if type(tick) is int and boundaries:
                    # On the actual final sample the orchestrator resets the subframe counter
                    # to zero and schedules the completed frame. Flush time is reported separately.
                    observed = subframes if tick == 0 and last_tick == subframes - 1 else tick
                    if observed >= boundaries[0]:
                        now = time.monotonic()
                        segments.append({"through_subframe": observed, "seconds": now - mark})
                        print(f"RTX_RETAINED_SUBFRAMES first={start} through={observed} seconds={now - mark:.3f}", flush=True)
                        mark = now
                        while boundaries and observed >= boundaries[0]:
                            boundaries.pop(0)
                    last_tick = tick
                if not step.done() and time.monotonic() > deadline:
                    step.cancel()
                    raise TimeoutError("Retained RTX frame timed out")
            step.result()
            rendered = time.monotonic()
            loop_settings = capture_loop_settings()
            computes = {key: end - graph_counts[key] for key, node in nodes.items()
                        if type(end := node.get_compute_count()) is int and type(graph_counts[key]) is int}
            if geometry:
                for item in products:
                    item["saved_buffers"] = {"rgb": np.array(item["annotators"]["rgb"].get_data(device="cpu"), copy=True)}
                    attach_capture_annotators(rep, item, geometry, aov_device)
                single_frozen_step(rep, self.queue)
            annotated = time.monotonic()
            frames = []
            writes = []
            for index, (view, samples) in enumerate(zip(views, camera_buffers(products, size, len(views), tiled)), start):
                target = directory / f"view_{index:02d}"
                target.mkdir()
                frame, future = capture_view(samples, target, size, {**view, "rt_subframes": subframes}, submit, ready)
                frames.append(frame)
                writes.append(future)
            readback_end = time.monotonic()
            readback_unix = time.time()
        finally:
            self.queue._shutdown_frame_render({"products": products})
            if tiled:
                self.queue.app.update()
        timing = {"first_view": start, "views": len(views), "render_products": len(products), "tiled": tiled,
                  "aov_device": aov_device, "render_start_unix": render_start_unix,
                  "initialized_capture_gate": primed, "capture_gate_seconds": initialized - started,
                  "kit_capture_settings": loop_settings,
                  "observed_subframes": segments, "after_last_sample_seconds": rendered - mark,
                  "annotator_compute_counts": computes, "warmup_frames": warmup_frames, "attach_seconds": attached - initialized,
                  "warmup_seconds": warmed - attached, "render_seconds": rendered - warmed,
                  "geometry_step": bool(geometry), "geometry_seconds": annotated - rendered if geometry else 0.0,
                  "readback_seconds": readback_end - annotated, "readback_complete_unix": readback_unix,
                  "teardown_seconds": time.monotonic() - readback_end}
        return frames, timing, readback_end, writes

