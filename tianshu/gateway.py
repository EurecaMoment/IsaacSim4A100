"""Use the public BenchForge wire API with an inventory specific to COREX."""

import os
from dataclasses import replace
from pathlib import Path
from typing import ClassVar

import grpc
from a100sim.rpc.catalog import build_catalog, resolve_feature
from a100sim.rpc.errors import ServiceError
from a100sim.rpc.scenes import PREVIEW_OPERATION, PREVIEW_PARAMETER_SCHEMA, SceneBackend
from a100sim.rpc.v1 import simulator_pb2 as pb
from a100sim.scenes.contracts import PARAMETER_SCHEMAS


class TianshuBackend(SceneBackend):
    runtime_version = "OVPhysX / OpenUSD / Iluvatar COREX"
    scene_schemas: ClassVar = {**PARAMETER_SCHEMAS, PREVIEW_OPERATION: PREVIEW_PARAMETER_SCHEMA}
    features: ClassVar = {"scene.assemble", "usd.stage_output", *("sessions." + name for name in scene_schemas)}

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
            ],
        }

    async def describe(self):
        permitted = {"simulate", "randomize", *("extension." + name for name in self.scene_schemas)}
        values = [item for item in await super().describe() if item.name in permitted]
        health = await self.health()
        for item in values:
            if item.name in {"simulate", "randomize"}:
                item.scope = "COREX vertical contacts and centered cuboid stacks, or general CPU PhysX, with optional COREX RGB-D and IDs"
            if item.name in {"extension.physics.step", "extension.world.observe"}:
                item.scope = "Retained USD poses and velocities from CPU PhysX"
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
