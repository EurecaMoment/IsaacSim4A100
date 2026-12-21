"""Use the public BenchForge wire API with an inventory specific to COREX."""

import json
import os
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import grpc
from a100sim.rpc.catalog import build_catalog, resolve_feature
from a100sim.rpc.errors import ServiceError
from a100sim.rpc.scenes import PREVIEW_OPERATION, PREVIEW_PARAMETER_SCHEMA, SceneBackend
from a100sim.rpc.v1 import simulator_pb2 as pb
from a100sim.scenes.contracts import PARAMETER_SCHEMAS
from .capture_schema import with_tianshu_capture_modes


def retained_sensor_schemas():
    schemas = deepcopy(PARAMETER_SCHEMAS)
    schema = with_tianshu_capture_modes(schemas["scene.capture"], frozen_views=True)
    schema["properties"].pop("gpu_strategy", None)
    schemas["scene.capture"] = schema
    control = schemas["physics.act"]
    control["properties"]["controller"] = {"type": "object", "description":
        "Frozen rigid_body, gripper, gripper_joint or multi_gripper binding, validated against the native scene. Omit for joint control."}
    control["required"] = [key for key in control["required"] if key not in ("joint_path", "articulation_path")]
    control["oneOf"] = [{"required": ["joint_path", "articulation_path"]}, {"required": ["controller"]}]
    control["properties"]["action"] = {"type": "object", "required": ["action"], "description":
        "A native action allowed by the frozen joint, rigid-body or gripper controller."}
    step = schemas["physics.step"]["properties"]
    observe = schemas["world.observe"]["properties"]
    for name, description in (
        ("imu", "Ideal body-frame IMU at the last physics tick, derived from CPU PhysX state."),
        ("contacts", "CPU PhysX normal contact points and forces reported at the last tick. Sleeping bodies may emit no report."),
    ):
        step[name] = {"type": "boolean", "default": False, "description": description}
        observe[name] = {
            "type": "boolean", "default": False,
            "description": description + " Enable this sensor in physics.step before observing it.",
        }
    step["sensor_bodies"] = {
        "type": "array", "items": deepcopy(observe["bodies"]["items"]), "uniqueItems": True,
        "description": "Rigid body paths to sample. Omit for all measured rigid bodies.",
    }
    vector = {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}}
    step["body_velocity"] = {
        "type": "object", "additionalProperties": False,
        "required": ["body_path", "linear_velocity_world_m_s", "angular_velocity_world_rad_s"],
        "properties": {"body_path": deepcopy(observe["bodies"]["items"]),
                       "linear_velocity_world_m_s": vector, "angular_velocity_world_rad_s": deepcopy(vector)},
        "description": "Apply a world-frame SI velocity command to one dynamic body before stepping and sampling.",
    }
    step["sensor_history"] = {
        "type": "object", "minProperties": 1, "additionalProperties": False,
        "properties": {channel: {"type": "integer", "minimum": 1, "maximum": 1200}
                       for channel in ("imu", "contacts")},
        "description": "Per-channel sampling interval in native ticks, starting at the specified interval.",
    }
    return schemas


class TianshuBackend(SceneBackend):
    runtime_version = "OVPhysX / OpenUSD / Iluvatar COREX"
    supports_retained_interaction = True
    scene_schemas: ClassVar = {**retained_sensor_schemas(), PREVIEW_OPERATION: PREVIEW_PARAMETER_SCHEMA}
    scene_schemas["scene.capture"]["properties"]["expected_state_version"] = {"type": "integer", "minimum": 1}

    features: ClassVar = {"scene.assemble", "usd.stage_output", *("sessions." + name for name in scene_schemas)}

    def __init__(self, settings):
        super().__init__(settings)
        for name in ("physics.step", "world.observe", "scene.capture", "physics.act"):
            self.operations[name] = replace(self.operations[name], parameter_schema=self.scene_schemas[name])

    @staticmethod
    def configure(settings):
        # This deployment owns just its generic and retained-scene workers.
        state = Path(os.environ["A100SIM_STATE_ROOT"])
        roots = (Path(os.environ["TIANSHU_GENERIC_STATE"]) / "jobs", state / "scenes/jobs")
        return replace(
            settings,
            backend_urls={"generic": settings.backend_urls["generic"]},
            artifact_roots=settings.artifact_roots + roots,
        )

    async def health(self):
        workers = await super().health()
        if workers.get("scenes", {}).get("frozen_authored_views") and workers.get("generic"):
            return {**workers, "generic": {**workers["generic"], "frozen_authored_views": True,
                                            "hybrid_render_ready": bool(workers["scenes"].get("hybrid_render_ready"))}}
        return workers

    @staticmethod
    def health_metadata(workers):
        worker = workers.get("scenes", {})
        fields = ("status", "physical_gpu", "queue_depth", "active_job",
                  "compute_ready", "gpu_quarantined", "frozen_authored_views", "hybrid_queue_ready", "hybrid_render_ready")
        scene = {name: worker[name] for name in (*fields, "worker_revision", "usd_layers", "bvh_reuse",
                                                    "capture_array_zstd", "retained_joint_control", "retained_control", "retained_multi_room", "retained_gripper_joint", "sensor_history") if name in worker}
        scene["gateway_revision"] = "isaac-gateway-native-evidence-v3"
        scene["gateway_retained_interaction"] = True
        scene["gateway_retained_control"] = True
        scene["gateway_retained_multi_room"] = True
        scene["gateway_retained_gripper_joint"] = True
        scene["gateway_sensor_history"] = True
        return (("x-benchforge-scene-health", json.dumps(scene, separators=(",", ":"))),)

    @staticmethod
    def runtime_health(worker):
        return {
            "engine": "tianshu",
            "renderer": worker.get("renderer", ""),
            "render_backend": "tianshu",
            "isaac_sim": TianshuBackend.runtime_version,
            "native_rtx": False,
            "cpu_fallback": True,
            "cuda_required": False,
            "physical_gpu": worker.get("physical_gpu"),
            "gpu_uuid": worker.get("gpu_uuid"),
            "capabilities": [
                "native_operations",
                "native_task_api",
                "registered_mesh_npz",
                "multiview_final",
                "multiview_frames",
                "metric_depth",
                "semantic_masks",
                "instance_ids",
                *(["hybrid_render_ready"] if worker.get("hybrid_render_ready") else []),
                *(["frozen_authored_views"] if worker.get("frozen_authored_views") else []),
            ],
        }

    async def scene_task(self, operation, arguments, directory):
        result = await super().scene_task(operation, arguments, directory)
        if operation == "world.observe":
            scenes = (await self.health()).get("scenes", {})
            result["frozen_authored_views"] = bool(scenes.get("frozen_authored_views"))
        return result

    async def describe(self):
        permitted = {"simulate", "randomize", *("extension." + name for name in self.scene_schemas)}
        values = [item for item in await super().describe() if item.name in permitted]
        health = await self.health()
        for item in values:
            if item.name in {"simulate", "randomize"}:
                item.scope = "COREX vertical contacts and centered cuboid stacks, or general CPU PhysX, with optional COREX RGB-D and IDs"
            if item.name in {"extension.physics.step", "extension.world.observe"}:
                item.scope = "Retained USD poses, velocities, optional ideal IMU and reported contacts from CPU PhysX"
            if item.name == "extension.physics.step":
                item.details["sensor_history"] = health.get("scenes", {}).get("sensor_history") is True
            if item.name == "extension.physics.act":
                ready = health.get("scenes", {}).get("retained_joint_control", False)
                item.availability = pb.AVAILABLE if ready else pb.UNAVAILABLE
                item.reason = "" if ready else "Transactional CPU joint-control worker is unavailable"
                if health.get("scenes", {}).get("retained_control") is True:
                    item.details["controller_versions"] = ["ovphysx-single-dof/v1", "ovphysx-rigid-body/v1",
                                                           "ovphysx-contact-gripper/v1"]
                if health.get("scenes", {}).get("retained_multi_room") is True:
                    item.details["controller_versions"] = [*item.details["controller_versions"],
                                                           "ovphysx-multi-room-gripper/v1"]
                if health.get("scenes", {}).get("retained_gripper_joint") is True:
                    item.details["controller_versions"] = [*item.details["controller_versions"],
                                                           "ovphysx-contact-gripper-joint/v1"]
            if item.name == "extension.scene.capture":
                item.details["hybrid_render_ready"] = bool(health.get("scenes", {}).get("hybrid_render_ready"))
                item.details["frozen_authored_views"] = bool(
                    health.get("scenes", {}).get("frozen_authored_views")
                )
            if item.name == "extension." + PREVIEW_OPERATION:
                preview = health.get("preview", {})
                item.availability = pb.AVAILABLE if preview.get("status") == "ready" else pb.UNAVAILABLE
                item.reason = preview.get("reason", "Preview worker is unavailable")
        return values

    def catalog(self, capabilities):
        catalog = build_catalog(capabilities)
        catalog.simulator_version = self.runtime_version
        catalog.validation_scope = "COREX vertical contacts, CPU PhysX, OpenUSD and COREX geometry camera on TG-V200"
        for d in list(catalog.domains):
            for f in list(d.features):
                if f.id not in self.features:
                    d.features.remove(f)
                else:
                    del f.evidence[:]
                    f.evidence.append("tianshu/README.md")
            if not d.features:
                catalog.domains.remove(d)
        sessions = catalog.domains.add(number=31, id="sessions", title="Retained USD scene operations")
        live = {item.name: item for item in capabilities}
        for name, schema in self.scene_schemas.items():
            item = live["extension." + name]
            feature = sessions.features.add(
                id="sessions." + name,
                title=name,
                support=pb.AVAILABLE,
                availability=item.availability,
                reason=item.scope,
                task_field="extension",
                request_type=pb.ExtensionRequest.DESCRIPTOR.full_name,
            )
            feature.request_schema.update(schema)
            feature.fixed_arguments.update({"operation": name})
        return catalog

    def resolve_feature(self, request):
        if request.feature_id not in self.features:
            raise ServiceError(grpc.StatusCode.UNIMPLEMENTED, "Feature is outside the TG-V200 deployment")
        if not request.feature_id.startswith("sessions."):
            return resolve_feature(request)
        task = pb.SubmitTaskRequest(request_id=request.request_id)
        task.extension.operation = request.feature_id.removeprefix("sessions.")
        task.extension.arguments.CopyFrom(request.arguments)
        return task

    async def execute(self, task, directory):
        if task.operation not in {"simulate", "randomize"} and not (
            task.operation.startswith("extension.") and task.operation.removeprefix("extension.") in self.scene_schemas
        ):
            raise ServiceError(grpc.StatusCode.UNIMPLEMENTED, "Operation is outside the TG-V200 deployment")
        return await super().execute(task, directory)
