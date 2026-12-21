"""BenchForge HTTP and retained scene workers for the TG-V200 deployment."""

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from a100sim import MAX_IMAGE_SIZE, MAX_SAMPLES_PER_PIXEL
from a100sim.annotation_archive import ZSTD
from a100sim.network import require_loopback
from a100sim.physics_service import PhysicsQueue
from a100sim.scenes.capture_cameras import capture_camera_views, validate_capture_state
from a100sim.scenes.contracts import OPERATIONS
from a100sim.scenes.physics_state import validate_retained_poses
from a100sim.scenes.service import SceneQueue
from a100sim.scenes.sessions import Sessions, prim_path
from a100sim.service_queue import integer, persist, start_http
import numpy as np
from pxr import Gf, Sdf, Usd, UsdGeom, UsdPhysics
from tianshu.capture_checkpoints import (
    capture_meter_policy, publish_view, read_tile_prefix, read_view, remove_tile_prefix,
    stage_version, tile_checkpoint_writer, view_key,
)
from tianshu.camera import AccelerationCache, BVH_REUSE, CameraScene, path_bounces, renderer_name
from tianshu.fleet_queue import PendingJobs, SceneFleet
from tianshu.physics import CorexPrimitives, ScenePhysics

RUNTIME = "OVPhysX / OpenUSD / Iluvatar COREX"
WORKER_REVISION = "tianshu-native-evidence-v4"
USD_LAYERS = "benchforge.isaac-layered-usd/v1"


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
        # CPU workers atomically replace this layer between samples. USD can
        # retain the old inode through the previous Stage at the same path.
        info = Path(path).stat()
        version = (path, info.st_ino, info.st_size, info.st_mtime_ns)
        cached = Sdf.Layer.Find(path)
        if cached is not None and version != getattr(self, "_stage_version", None):
            if not cached.Reload(force=True):
                raise ValueError("Could not reload the newly committed retained USD layer")
        self.stage = Usd.Stage.Open(path)
        self._stage_version = version if self.stage else None
        return bool(self.stage)

    def get_stage(self):
        return getattr(self, "stage", None)


def view_progress(directory, frame_index, frame_total, camera, size, completed_pixels=0, *,
                  preparing_scene=False, phase_seconds):
    progress_file = directory / "capture-progress.json"
    next_update = 0.0
    last_phase = None
    phase_started_at = 0.0
    phase_started_monotonic = 0.0

    def report(rendered_pixels, total_pixels, *, phase="rendering"):
        nonlocal next_update, last_phase, phase_started_at, phase_started_monotonic
        now = time.monotonic()
        if phase == last_phase and now < next_update and rendered_pixels != total_pixels:
            return
        observed_at = time.time()
        if phase != last_phase:
            if last_phase is not None:
                phase_seconds[last_phase] = phase_seconds.get(last_phase, 0) + now - phase_started_monotonic
            last_phase = phase
            phase_started_at = observed_at
            phase_started_monotonic = now
        elapsed = {**phase_seconds, phase: phase_seconds.get(phase, 0) + now - phase_started_monotonic}
        if rendered_pixels == total_pixels:
            phase_seconds.update(elapsed)
            phase_started_monotonic = now
        next_update = now + 30
        try:
            persist(progress_file, {
                "completed_views": frame_index,
                "total_views": frame_total,
                "camera": camera,
                "rendered_pixels": rendered_pixels,
                "total_pixels": total_pixels,
                "updated_at": observed_at,
                "phase": phase,
                "phase_started_at": phase_started_at,
                "phase_seconds": elapsed,
            })
        except OSError:
            logging.exception("Could not persist capture progress in %s", directory)

    report(completed_pixels, size * size, phase="preparing_scene" if preparing_scene else "rendering")
    return report


class RetainedSessions(Sessions):
    create_physics = staticmethod(ScenePhysics)

    def __init__(self, root):
        super().__init__(root)
        self.context = SceneContext()
        self.prepared_camera_scene = None
        self.prepared_camera_version = None
        self.acceleration_cache = AccelerationCache()

    def stage_context(self):
        return self.context

    def validate_operation(self, operation, metadata):
        if metadata.get("retained_interaction") and operation in {"asset.import", "scene.edit", "physics.step"}:
            raise ValueError("This retained session is bound to an interaction controller")

    def physics_act(self, stage, metadata, values, directory):

        values = dict(values)
        for key, limit in (("step_index", 64), ("expected_state_version", 64), ("physics_steps", 240)):
            values[key] = integer(values.get(key), key, 0, limit)
        previous = metadata.get("retained_interaction")
        history = metadata.setdefault("retained_action_receipts", {})
        prior = history.get(str(values["step_index"]))
        if prior:
            if prior["request"] != values:
                raise ValueError("Interaction state or step conflict")
            receipt = json.loads(Path(prior["receipt"]).read_bytes())
            if receipt.get("state") != "succeeded":
                raise ValueError("Previous interaction commit has not finished publishing")
            return receipt["result"]
        controller = values.get("controller")
        kind = controller.get("kind") if isinstance(controller, dict) else None
        if "controller" not in values:
            from tianshu.retained_interaction import step
        elif kind == "rigid_body":
            from tianshu.retained_rigid_control import step
        elif kind in {"gripper", "gripper_joint", "multi_gripper"}:
            from tianshu.retained_gripper_control import step
        else:
            raise ValueError("Unknown retained controller")
        if previous is not None and previous["controller"].get("kind") != kind:
            raise ValueError("Cannot switch the committed retained controller")
        if previous is None:
            if metadata["physics_tick"] != 0 or metadata["observation"] is not None:
                raise ValueError("Initialize interaction from a newly imported accepted scene")
            base = stage
        elif kind in {"gripper", "gripper_joint", "multi_gripper"}:
            base = stage
        else:
            base = Usd.Stage.Open(str(Path(stage.GetRootLayer().realPath).with_name("interaction-base.usdc")))
            if not base:
                raise ValueError("The frozen interaction source stage is unavailable")
        snapshot, observation = step(base, values, previous)
        if previous is None:
            shutil.copyfile(stage.GetRootLayer().realPath, directory / "next-interaction-base.usdc")
        stage.GetRootLayer().TransferContent(snapshot.GetRootLayer())
        history[str(observation["step_index"])] = {"request": values, "receipt": str(directory / "fleet-result.json")}
        observation["native_action_job_id"] = directory.name
        checkpoint = ("controller_version", "controller", "state_version", "step_index", "physics_tick")
        checkpoint += (("camera_path", "bodies", "gripper") if kind in {"gripper", "gripper_joint", "multi_gripper"} else
                       ("bodies",) if kind == "rigid_body" else ("joint",))
        if kind == "multi_gripper":
            checkpoint += ("room",)
        elif kind == "gripper_joint":
            checkpoint += ("joint",)
        metadata.update(retained_interaction={key: observation[key] for key in checkpoint},
                        physics_tick=observation["physics_tick"], dt=observation["dt"],
                        observation={key: observation[key] for key in ("bodies", "physics_tick", "dt", "device", "cpu_fallback")})
        return observation

    def physics_step(self, stage, metadata, values, directory):
        observation = super().physics_step(stage, metadata, values, directory)
        if "body_velocity" in values:
            metadata["controlled_motion"] = True
        return observation

    def create_step_physics(self, stage, values, paths):
        if set(values) - {"steps", "dt", "imu", "contacts", "sensor_bodies", "sensor_history", "body_velocity"}:
            raise ValueError("Unsupported physics.step fields")
        for key in ("imu", "contacts"):
            if type(values.get(key, False)) is not bool:
                raise ValueError(f"{key} must be a boolean")
        history = values.get("sensor_history")
        if "sensor_history" in values and (
            not isinstance(history, dict) or not history or any(
                channel not in ("imu", "contacts") or not values.get(channel)
                for channel in history
            )
        ):
            raise ValueError("sensor_history requires enabled sensors and intervals within this step request")
        for channel, interval in (history or {}).items():
            integer(interval, f"{channel} sensor history interval", 1, values.get("steps", 180))
        selected = values.get("sensor_bodies", paths)
        if (not isinstance(selected, list)
                or any(not isinstance(path, str) or str(prim_path(path)) != path for path in selected)
                or len(set(selected)) != len(selected) or set(selected) - set(paths)):
            raise ValueError("sensor_bodies must name distinct rigid bodies in this scene")
        if history and "contacts" in history and UsdGeom.GetStageMetersPerUnit(stage) != 1.0:
            raise ValueError("Public contact history requires a retained stage normalized to meters")
        return ScenePhysics(stage, contact_paths=selected if values.get("contacts") else ())

    def step_physics(self, stage, physics, steps, dt, values, views, *, directory, start_tick, start_time):
        history = {channel: int(interval) for channel, interval in values.get("sensor_history", {}).items()}
        if history and start_time is None:
            raise ValueError("Sensor history needs a retained episode with a known simulation time origin")
        enabled = {name for name in ("imu", "contacts") if values.get(name)}
        selected = set(values.get("sensor_bodies", [path for path, _ in views]))
        sensors = [(path, view) for path, view in views if path in selected]
        if history and not sensors:
            raise ValueError("Sensor history requires at least one measured rigid body")
        if "body_velocity" in values:
            self.apply_body_velocity(stage, physics, values["body_velocity"], views)
        if not enabled:
            physics.step(steps, dt)
            return {}
        gravity = self.gravity_world(stage) if "imu" in enabled else None
        scale = UsdGeom.GetStageMetersPerUnit(stage)
        samples = {channel: [] for channel in history}
        paths = {channel: directory / f"{channel}-history.jsonl" for channel in history}
        from contextlib import ExitStack

        scheduled = sorted({steps, *(tick for interval in history.values() for tick in range(interval, steps + 1, interval))})
        result = {}
        with ExitStack() as stack:
            streams = {key: stack.enter_context(path.open("w", encoding="utf-8")) for key, path in paths.items()}
            last = 0
            for tick in scheduled:
                requested = enabled if tick == steps else {
                    channel for channel, interval in history.items() if tick % interval == 0}
                delta = tick - last
                if "imu" in requested:
                    physics.step(delta - 1, dt)
                    before = [view.get_velocities().numpy()[0, :3].copy() for _, view in sensors]
                    physics.step(1, dt)
                    imu = self.imu_readings(sensors, before, gravity, scale, dt)
                else:
                    physics.step(delta, dt)
                readings = {}
                if "imu" in requested:
                    readings["imu"] = imu
                if "contacts" in requested:
                    readings["contacts"] = physics.read_contacts()
                for channel, interval in history.items():
                    if tick % interval != 0:
                        continue
                    stamp = {"physics_tick": start_tick + tick, "timestamp_s": start_time + tick * dt}
                    row = {**stamp, "readings": readings[channel]}
                    stream = streams[channel]
                    payload = json.dumps(row, allow_nan=False, separators=(",", ":")) + "\n"
                    if stream.tell() + len(payload) > 64 * 1024 * 1024:
                        raise ValueError("Native sensor history exceeds the byte budget; request shorter windows")
                    stream.write(payload)
                    samples[channel].append(stamp)
                last = tick
                if tick == steps:
                    result.update(readings)
        if "imu" in enabled:
            result["imu_model"] = "ideal_body_frame_specific_force"
        if "contacts" in enabled:
            result["contact_model"] = "ovphysx_cpu_last_tick"
        if history:
            sources = {"imu": "ideal_physx_derived", "contacts": "physx_contact_report"}
            result["sensor_history"] = {
                "schema": "native-physics-sensor-history/v1", "start_tick": start_tick,
                "end_tick": start_tick + steps, "dt": dt, "start_time_s": start_time,
                "channels": {channel: {"page": str(paths[channel]), "sample_count": len(stamps),
                                       "first_tick": stamps[0]["physics_tick"],
                                       "last_tick": stamps[-1]["physics_tick"],
                                       "interval_ticks": history[channel], "source_kind": sources[channel]}
                             for channel, stamps in samples.items()},
            }
        return result

    @staticmethod
    def apply_body_velocity(stage, physics, command, views):
        from contextlib import ExitStack
        from ovphysx import TensorType
        from tianshu.retained_rigid_control import (
            ANGULAR_VELOCITY, LINEAR_VELOCITY, LIMIT_CEILINGS, bind_tensor, bounded_vector, write_tensor,
        )

        if not isinstance(command, dict) or command.keys() != {"body_path", LINEAR_VELOCITY, ANGULAR_VELOCITY}:
            raise ValueError("body_velocity requires a body path and both SI velocity vectors")
        path = command["body_path"]
        if not isinstance(path, str) or path not in {name for name, _ in views}:
            raise ValueError("body_velocity.body_path must identify a measured rigid body")
        rigid = UsdPhysics.RigidBodyAPI(stage.GetPrimAtPath(path))
        if rigid.GetKinematicEnabledAttr().Get() or UsdGeom.GetStageMetersPerUnit(stage) != 1.0:
            raise ValueError("body_velocity requires a dynamic body in a metre-scale scene")
        linear = bounded_vector(command[LINEAR_VELOCITY], LINEAR_VELOCITY, LIMIT_CEILINGS["max_linear_velocity_m_s"])
        angular = bounded_vector(command[ANGULAR_VELOCITY], ANGULAR_VELOCITY, LIMIT_CEILINGS["max_angular_velocity_rad_s"])
        with ExitStack() as stack:
            velocity = bind_tensor(physics, stack, path, TensorType.RIGID_BODY_VELOCITY, 6)
            write_tensor(velocity, linear + angular)
        physics.values.clear()

    @staticmethod
    def imu_readings(sensors, before, gravity, scale, dt):
        readings = {}
        for (path, view), velocity_before in zip(sensors, before, strict=True):
            velocity = view.get_velocities().numpy()[0]
            x, y, z, w = map(float, view.get_transforms().numpy()[0, 3:])
            to_body = Gf.Quatd(w, Gf.Vec3d(x, y, z)).GetNormalized().GetInverse()
            specific_force = ((velocity[:3] - velocity_before) / dt - gravity) * scale
            readings[path] = {
                "specific_force_body_m_s2": list(to_body.Transform(Gf.Vec3d(*specific_force.tolist()))),
                "angular_velocity_body_rad_s": list(to_body.Transform(Gf.Vec3d(*velocity[3:].tolist()))),
                "orientation_world_xyzw": [x, y, z, w],
            }
        return readings

    @staticmethod
    def gravity_world(stage):
        scenes = [UsdPhysics.Scene(prim) for prim in stage.Traverse() if prim.IsA(UsdPhysics.Scene)]
        if len(scenes) > 1:
            raise ValueError("IMU sampling requires one physics scene with a single gravity field")
        up = UsdGeom.GetStageUpAxis(stage)
        direction = np.array([0.0, -1.0, 0.0] if up == UsdGeom.Tokens.y else [0.0, 0.0, -1.0])
        magnitude = 9.81 / UsdGeom.GetStageMetersPerUnit(stage)
        if scenes:
            scene = scenes[0]
            authored_direction = np.asarray(scene.GetGravityDirectionAttr().Get(), dtype=float)
            if np.linalg.norm(authored_direction):
                direction = authored_direction / np.linalg.norm(authored_direction)
            authored_magnitude = scene.GetGravityMagnitudeAttr().Get()
            if authored_magnitude >= 0 and np.isfinite(authored_magnitude):
                magnitude = authored_magnitude
        return direction * magnitude

    def world_observe(self, stage, metadata, values, directory):
        flags = {name: values.get(name, False) for name in ("imu", "contacts")}
        if any(type(value) is not bool for value in flags.values()):
            raise ValueError("imu and contacts must be booleans")
        result = super().world_observe(
            stage, metadata, {key: value for key, value in values.items() if key not in flags}, directory
        )
        result.pop("sensor_history", None)
        for name, enabled in flags.items():
            model = "imu_model" if name == "imu" else "contact_model"
            if enabled:
                if name not in result:
                    raise ValueError(f"Enable {name} in physics.step before requesting it")
                if "bodies" in values:
                    selected = [body["prim_path"] for body in result["bodies"]]
                    if set(selected) - result[name].keys():
                        raise ValueError(f"A requested body has no retained {name} sample")
                    result[name] = {path: result[name][path] for path in selected}
            else:
                result.pop(name, None)
                result.pop(model, None)
        return result

    def scene_capture(self, stage, metadata, values, directory):
        values = dict(values)
        current = metadata.get("retained_interaction")
        version = values.pop("expected_state_version", None)
        if version is not None:
            version = integer(version, "expected_state_version", 1, 65)
        if (current and version != current["state_version"]) or (version is not None and not current):
            raise ValueError("Capture state version differs from the committed interaction state")
        if set(values) - {"cameras", "frozen_cameras", "camera_views", "size", "spp", "annotations", "render_mode", "sensor_carriers"}:
            raise ValueError("Unsupported capture fields")
        size = integer(values.get("size", MAX_IMAGE_SIZE), "size", 64, MAX_IMAGE_SIZE)
        spp = integer(values.get("spp", MAX_SAMPLES_PER_PIXEL), "spp", 1, MAX_SAMPLES_PER_PIXEL)
        validate_capture_state(metadata, values)
        validate_retained_poses(stage, metadata["observation"]["bodies"])
        frames = []
        phase_seconds = {}
        revision = stage_version(stage)
        mode = values.get("render_mode", "path_trace")
        if mode not in ("hybrid", "path_trace"):
            raise ValueError("render_mode must be hybrid or path_trace")
        raster = "pytorch3d-sparse" if mode == "hybrid" else False
        bounces = 0 if raster else path_bounces()
        if revision != self.prepared_camera_version:
            self.prepared_camera_scene = None
            self.prepared_camera_version = None
        meter_policy = capture_meter_policy(directory)
        carriers = values.get("sensor_carriers")
        if "sensor_carriers" in values and (not isinstance(carriers, dict) or not carriers
                or "cameras" not in values or not carriers.keys() <= set(values["cameras"])
                or any(not isinstance(path, str) for path in carriers.values())):
            raise ValueError("Expected sensor_carriers to map authored cameras to native rigid bodies")
        with capture_camera_views(stage, values) as (paths, ids):
            mounts = {}
            for path, carrier in (carriers or {}).items():
                mount = self.camera_mount(stage, path)
                if (not mount or mount["carrier_path"] != carrier
                        or mount["carrier_motion"] not in {"dynamic", "kinematic_controlled"}):
                    raise ValueError(f"Camera {path} must be mounted on the movable native carrier {carrier}")
                mounts[path] = mount
            scene = self.prepared_camera_scene
            transforms = UsdGeom.XformCache() if ids is not None else None
            for i, path in enumerate(paths):
                receipt = directory / f"view_{i}.receipt.json"
                key = view_key(values, metadata, revision, i, bounces)
                tile_record = directory / f"view_{i}.tiles.json"
                frame = read_view(receipt, key)
                if frame is None:
                    tile_prefix = read_tile_prefix(tile_record, key, size)
                    completed_pixels = len(tile_prefix[1]) if tile_prefix is not None else 0
                    progress = view_progress(directory, i, len(paths), path, size, completed_pixels,
                                             preparing_scene=scene is None, phase_seconds=phase_seconds)
                    if scene is None:
                        scene = CameraScene(
                            stage,
                            progress=lambda phase: progress(completed_pixels, size * size, phase=phase),
                            transient_cameras=paths if ids is not None else (),
                            acceleration_cache=self.acceleration_cache,
                        )
                        progress(completed_pixels, size * size)
                        self.prepared_camera_scene = scene
                        self.prepared_camera_version = revision
                    try:
                        if transforms is not None:
                            prim = stage.GetPrimAtPath(path)
                            controls = values["camera_views"][i].get("exposure", {})
                            scene.add_camera(prim, np.array(transforms.GetLocalToWorldTransform(prim)),
                                             inherit_meter=scene.metering_reference is not None
                                             and not (controls.keys() - {"compensation_ev"}))
                        frame = scene.render(path, directory / f"view_{i}.png", size, spp, 42,
                                             values.get("annotations", True), bounces=bounces,
                                             progress=progress, tile_prefix=tile_prefix, raster=raster, meter_policy=meter_policy,
                                             checkpoint=tile_checkpoint_writer(tile_record, key, tile_prefix))
                    finally:
                        if transforms is not None:
                            scene.cameras.pop(path, None)
                            scene.camera_exposures.pop(path, None)
                            scene.metered_cameras.discard(path)
                    if ids is not None:
                        frame["view_id"] = ids[i]
                    mount = mounts.get(path) or self.camera_mount(stage, path)
                    if mount:
                        frame["sensor_mount"] = mount
                    publish_view(receipt, key, frame)
                remove_tile_prefix(tile_record)
                frames.append(frame)
        return {"frames": frames, "physics_tick": metadata["physics_tick"], "cpu_fallback": False,
                **({"state_version": version} if current else {})}


class RetainedSceneQueue(SceneQueue):
    recover_queued = True

    def __init__(self, output, capacity, engine, *, defer_recovery=False):
        super().__init__(output, capacity, engine, defer_recovery=True)
        self.fleet = None
        self.retained_joint_control = False
        self.retained_control = False
        self.retained_multi_room = False
        self.retained_gripper_joint = False
        config = self.output.parent / '.fleet-root'
        if config.is_file():
            root = Path(config.read_text().strip()).resolve(strict=True)
            if self.output.parents[3] != root:
                raise ValueError('Fleet root must contain the retained host and device directories')
            self.jobs = PendingJobs(self.output, capacity)
            self.fleet = SceneFleet(self, root)
            self.retained_joint_control = self.probe_controller("retained_interaction")
            self.retained_control = all(self.probe_controller(name) for name in
                                        ("retained_rigid_control", "retained_gripper_control"))
            self.retained_multi_room = self.retained_control and self.probe_controller("multi_room_probe")
            self.retained_gripper_joint = (self.retained_control and self.retained_joint_control
                                            and self.probe_controller("gripper_joint_probe"))
        if not defer_recovery:
            self.recover_unfinished()

    @staticmethod
    def probe_controller(name):
        try:
            probe = subprocess.run([sys.executable, "-B", "-m", "tianshu." + name],
                                   env={**os.environ, "CUDA_VISIBLE_DEVICES": "-1"},
                                   stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
                                   timeout=15, check=False)
            if probe.returncode:
                logging.warning("CPU controller %s probe failed: %s", name, probe.stderr[-600:])
            return probe.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            logging.exception("CPU controller %s probe did not complete", name)
            return False

    @property
    def supports_retained_interaction(self):
        return self.retained_joint_control

    def prepare(self, value):
        payload = super().prepare(value)
        if (payload["operation"] == "physics.act" and "controller" in payload
                and not self.retained_control):
            raise ValueError("Retained rigid-body and gripper control is unavailable")
        if (payload["operation"] == "physics.act" and payload.get("controller", {}).get("kind") == "multi_gripper"
                and not self.retained_multi_room):
            raise ValueError("Retained multi-room gripper control is unavailable")
        if (payload["operation"] == "physics.act" and payload.get("controller", {}).get("kind") == "gripper_joint"
                and not self.retained_gripper_joint):
            raise ValueError("Combined gripper and joint control is unavailable")
        return payload

    def recover_unfinished(self):
        if self.fleet:
            self.fleet.recover()
        else:
            super().recover_unfinished()

    def work_forever(self):
        if self.fleet:
            self.fleet.work_forever()
        else:
            super().work_forever()

    def health(self):
        with self.lock:
            health = super().health()
            health.update(worker_revision=WORKER_REVISION, usd_layers=USD_LAYERS,
                          bvh_reuse=self.fleet.renderer_bvh_reuse if self.fleet else BVH_REUSE,
                          capture_array_zstd=bool(ZSTD), sensor_history=True,
                          retained_joint_control=self.supports_retained_interaction,
                          retained_control=self.retained_control,
                          retained_multi_room=self.retained_multi_room,
                          retained_gripper_joint=self.retained_gripper_joint)
            if self.fleet:
                job = self.fleet.active
                health.update(shared_scene_queue=True, frozen_authored_views=True,
                              execution_lock="ofd-v1", active_job=job.name if job else None,
                              compute_ready=self.fleet.compute_ready, renderer_pid=self.fleet.renderer_pid,
                              hybrid_render_ready=self.fleet.compute_ready and self.fleet.hybrid_ready,
                              hybrid_queue_ready=True, gpu_quarantined=self.fleet.quarantined)
            elif self.active and self.stalled():
                health.update(status="stalled", error="Active scene job has stopped reporting progress")
            return health

    def submit(self, value):
        with self.lock:
            if self.active and self.stalled():
                raise RuntimeError("Scene worker is stalled")
            return super().submit(value)

    def stalled(self):
        record = self.status(self.active)
        if not record or record["state"] != "running":
            return False
        directory = self.output / self.active
        operation = json.loads((directory / "request.json").read_text())["operation"]
        # A published tile or view is durable progress. Fall back to job start
        # while the scene is loading or a renderer is producing its first tile.
        latest = record["started_at"]
        for name in ("capture-progress.json", "physics-progress.json"):
            file = directory / name
            try:
                latest = max(latest, file.stat().st_mtime)
            except FileNotFoundError:
                pass
        limit = 45 * 60 if operation == "scene.capture" else 30 * 60
        return time.time() - latest > limit

    def has_recovery_checkpoint(self, directory):
        return any(directory.glob("view_*.tiles.json")) or any(directory.glob("view_*.receipt.json"))

    def status(self, identity):
        record = super().status(identity)
        if record and record["state"] == "running":
            progress = self.output / identity / "capture-progress.json"
            if progress.is_file():
                record["capture_progress"] = json.loads(progress.read_text())
        return record


class HandoffSceneQueue(RetainedSceneQueue):
    """Serve existing job receipts while the previous worker drains its connections."""

    def __init__(self, output, capacity, engine):
        super().__init__(output, capacity, engine, defer_recovery=True)
        self.admitting = threading.Event()

    def submit(self, value):
        self.admitting.wait()
        return super().submit(value)


def warm_device(queue, output, scene_mode):
    # Readiness exercises the same device, SDK and view code used for submitted jobs.
    warm = output / "warmup"
    warm.mkdir(parents=True, exist_ok=True)
    probe = queue if not scene_mode else Simulation(warm / "probe", 1, RUNTIME)
    warm_bodies = [{"id": "warm", "shape": "sphere", "position": [0, 0, 0.8], "radius": 0.3}]
    if scene_mode:
        warm_bodies.append({"id": "upper", "shape": "sphere", "position": [0, 0, 1.6], "radius": 0.3})
    probe.process(probe.prepare({"bodies": warm_bodies, "steps": 1, "render": {"size": 64, "spp": 1}}), warm)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["generic", "scenes"])
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--host", type=require_loopback, default="127.0.0.1")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--handoff-port", type=int)
    parser.add_argument("--handoff-release", type=Path)
    args = parser.parse_args()
    if (args.handoff_port is None) != (args.handoff_release is None):
        parser.error("--handoff-port and --handoff-release must be supplied together")
    if args.handoff_port and (args.mode != "scenes" or args.handoff_port == args.port):
        parser.error("Scene handoff requires its own temporary port")
    scene_mode = args.mode == "scenes"
    queue_type = HandoffSceneQueue if args.handoff_port else (RetainedSceneQueue if scene_mode else Simulation)
    queue = queue_type(args.output / "jobs", 64, RUNTIME)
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
        operations=sorted(set(OPERATIONS) - (set() if getattr(queue, "supports_retained_interaction", False)
                                           else {"physics.act"})) if scene_mode else [],
    )
    fleet = getattr(queue, 'fleet', None)
    if not fleet:
        warm_device(queue, args.output, scene_mode)
    queue.ready = True
    route = "/scene" if scene_mode else "/simulate"
    standby = None
    server = None
    try:
        if args.handoff_port and not (fleet and args.handoff_release.exists()):
            standby = start_http(queue, args.host, args.handoff_port, route)
            while not args.handoff_release.exists():
                time.sleep(0.1)
        server = start_http(queue, args.host, args.port, route)
        if args.handoff_port:
            queue.recover_unfinished()
            queue.admitting.set()
        print(json.dumps(queue.health()), flush=True)
        queue.work_forever()
    finally:
        for listener in (server, standby):
            if listener:
                listener.shutdown()
                listener.server_close()


if __name__ == "__main__":
    main()
