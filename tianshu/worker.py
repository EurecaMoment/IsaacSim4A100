"""BenchForge HTTP and retained scene workers for the TG-V200 deployment."""

import argparse
import json
import os
from pathlib import Path

from a100sim import MAX_IMAGE_SIZE, MAX_SAMPLES_PER_PIXEL
from a100sim.network import require_loopback
from a100sim.physics_service import PhysicsQueue
from a100sim.scenes.capture_cameras import capture_camera_views, validate_capture_state
from a100sim.scenes.contracts import OPERATIONS
from a100sim.scenes.physics_state import validate_retained_poses
from a100sim.scenes.service import SceneQueue
from a100sim.scenes.sessions import Sessions
from a100sim.service_queue import integer, persist, start_http
from pxr import Usd
from tianshu.camera import CameraScene, path_bounces, renderer_name
from tianshu.physics import CorexPrimitives, ScenePhysics

RUNTIME = "OVPhysX / OpenUSD / Iluvatar COREX"


class Simulation(PhysicsQueue):
    runtime_version = RUNTIME
    new_stage = staticmethod(Usd.Stage.CreateInMemory)

    def create_physics(self, stage):
        if self.native_request is not None:
            return CorexPrimitives(*self.native_request)
        return ScenePhysics(stage)

    def prepare(self, value):
        if isinstance(value, dict) and isinstance(value.get("render"), dict):
            render = {"size": MAX_IMAGE_SIZE, "spp": MAX_SAMPLES_PER_PIXEL, **value["render"]}
            value = {**value, "render": render}
        request = super().prepare(value)
        if request["render"] and request["render"]["kind"] != "mesh":
            raise ValueError("The COREX camera supports mesh and primitive geometry")
        return request

    def capture_scene(self, stage, capture, image):
        scene = CameraScene(stage)
        views = capture.get("views")
        if not views:
            return scene.render(
                "/World/Camera", image, capture["size"], capture["spp"], capture["seed"], capture["annotations"]
            )
        frames = []
        for index, view in enumerate(views):
            frame = scene.render(
                f"/World/View_{index}",
                image.with_name(f"view_{index}.png"),
                capture["size"],
                capture["spp"],
                capture["seed"],
                True,
            )
            frames.append({**frame, "view_id": view["id"]})
        return {**frames[0], "frames": frames}

    def process(self, request, directory):
        mode = os.environ.get("TIANSHU_PHYSICS", "auto")
        if mode not in {"auto", "corex", "physx"}:
            raise ValueError("TIANSHU_PHYSICS must be auto, corex or physx")
        columns = CorexPrimitives.columns(request) if mode != "physx" else None
        native = columns is not None
        if mode == "corex" and not native:
            raise ValueError("This scene needs general contact dynamics; set TIANSHU_PHYSICS=physx or auto")
        self.native_request = (request, columns) if native else None
        try:
            result = super().process(request, directory)
        finally:
            self.native_request = None
        result.update(
            physics_backend="COREX vertical contacts" if native else "OVPhysX",
            physics_device="corex" if native else "cpu",
            physical_gpu=int(os.environ["ISAACSIM_GPU_INDEX"]),
            gpu_pci=os.environ["ISAACSIM_GPU_PCI"],
            cpu_fallback=not native,
            collision="Inelastic vertical contacts on the ground and between centered cuboids"
            if native
            else result["collision"],
            render_device="COREX" if request["render"] else None,
            native_kit=False,
        )
        persist(directory / "simulation.json", result)
        return result


class SceneContext:
    def new_stage(self):
        self.stage = Usd.Stage.CreateInMemory()

    def open_stage(self, path):
        self.stage = Usd.Stage.Open(path)
        return bool(self.stage)

    def get_stage(self):
        return getattr(self, "stage", None)


class RetainedSessions(Sessions):
    create_physics = staticmethod(ScenePhysics)

    def __init__(self, root):
        super().__init__(root)
        self.context = SceneContext()

    def stage_context(self):
        return self.context

    def scene_capture(self, stage, metadata, values, directory):
        if set(values) - {"cameras", "camera_views", "size", "spp", "annotations"}:
            raise ValueError("Unsupported capture fields")
        size = integer(values.get("size", MAX_IMAGE_SIZE), "size", 64, MAX_IMAGE_SIZE)
        spp = integer(values.get("spp", MAX_SAMPLES_PER_PIXEL), "spp", 1, MAX_SAMPLES_PER_PIXEL)
        validate_capture_state(metadata, values)
        validate_retained_poses(stage, metadata["observation"]["bodies"])
        frames = []
        with capture_camera_views(stage, values) as (paths, ids):
            scene = CameraScene(stage)
            for i, path in enumerate(paths):
                frame = scene.render(path, directory / f"view_{i}.png", size, spp, 42, values.get("annotations", True))
                if ids is not None:
                    frame["view_id"] = ids[i]
                frames.append(frame)
        return {"frames": frames, "physics_tick": metadata["physics_tick"], "cpu_fallback": False}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["generic", "scenes"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--host", type=require_loopback, default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    scene_mode = args.mode == "scenes"
    queue = (SceneQueue if scene_mode else Simulation)(args.output / "jobs", 64, RUNTIME)
    if scene_mode:
        queue.sessions = RetainedSessions(args.output / "sessions")
    queue.details.update(
        physics_backend="OVPhysX" if scene_mode else "COREX vertical contacts / OVPhysX",
        physics_device="cpu" if scene_mode else "per job",
        render_backend="tianshu",
        render_variant="tianshu",
        renderer=renderer_name(path_bounces()),
        render_device="COREX",
        native_kit=False,
        isaac_sim=RUNTIME,
        cpu_fallback=True,
        cuda_required=False,
        physical_gpu=int(os.environ["ISAACSIM_GPU_INDEX"]),
        gpu_uuid=os.environ["ISAACSIM_GPU_UUID"],
        supported_shapes=["mesh", "cube", "sphere"],
        render_kinds=["mesh"],
        operations=sorted(OPERATIONS) if scene_mode else [],
    )
    # Readiness exercises the same device, SDK and view code used for submitted jobs.
    warm = args.output / "warmup"
    warm.mkdir(parents=True, exist_ok=True)
    probe = queue if not scene_mode else Simulation(warm / "probe", 1, RUNTIME)
    warm_bodies = [{"id": "warm", "shape": "sphere", "position": [0, 0, 0.8], "radius": 0.3}]
    if scene_mode:
        warm_bodies.append({"id": "upper", "shape": "sphere", "position": [0, 0, 1.6], "radius": 0.3})
    probe.process(probe.prepare({"bodies": warm_bodies, "steps": 1, "render": {"size": 64, "spp": 1}}), warm)
    queue.ready = True
    server = start_http(queue, args.host, args.port, "/scene" if scene_mode else "/simulate")
    try:
        print(json.dumps(queue.health()), flush=True)
        queue.work_forever()
    finally:
        server.shutdown()


if __name__ == "__main__":
    main()
