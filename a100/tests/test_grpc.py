"""Exercise real gRPC channels, persistence, backpressure and isolated worker routing."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

try:
    import grpc
    from google.protobuf.empty_pb2 import Empty
    from google.protobuf.json_format import MessageToDict
    from grpc_health.v1 import health_pb2, health_pb2_grpc
    from grpc_reflection.v1alpha import reflection_pb2, reflection_pb2_grpc
except ModuleNotFoundError as error:
    raise unittest.SkipTest("Install requirements-grpc.txt to run the optional gRPC tests") from error

from a100sim.physics_service import PhysicsQueue
from a100sim.rpc.backend import SCOPES, RegisteredOperation, SimulatorBackend
from a100sim.rpc.catalog import DOMAINS, build_catalog
from a100sim.rpc.codec import Task, decode
from a100sim.rpc.config import Settings
from a100sim.rpc.jobs import JobManager
from a100sim.rpc.server import build_server
from a100sim.rpc.storage import ArtifactStore, AssetStore
from a100sim.rpc.v1 import simulator_pb2 as pb
from a100sim.service_queue import JobQueue, start_http

from rtx4090_grpc.server.rpc import native_pb2 as native
from rtx4090_grpc.server.rpc import simulation_pb2 as shared
from rtx4090_grpc.server.rpc import simulation_pb2_grpc

SERVICE = "isaacsim_rpc.v1.SimulationService"


def write_capture_view(directory, index):
    """Write distinct one-pixel PNGs, uint8 NumPy masks and JSON labels using the gateway's dependencies."""
    directory.mkdir(parents=True, exist_ok=True)
    name = ("front", "back")[index]
    image = directory / f"view_{index}.png"
    arrays = directory / f"view_{index}-annotations.npz"
    labels = directory / f"view_{index}-labels.json"
    image.write_bytes(base64.b64decode((
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGMQAAAAEgARpVbHTgAAAABJRU5ErkJggg==",
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAAAAAA6fptVAAAACklEQVR4nGM4AAAAwgDBUl5XUQAAAABJRU5ErkJggg==",
    )[index]))
    with zipfile.ZipFile(arrays, "w") as archive:
        header = b"{'descr': '|u1', 'fortran_order': False, 'shape': (1, 1), }".ljust(117) + b"\n"
        archive.writestr("instance_id.npy", b"\x93NUMPY\x01\x00v\x00" + header + bytes([index]))
    labels.write_text(json.dumps({"view_id": name}), encoding="utf-8")
    return {"view_id": name, "camera_world": [[1]], "fov_degrees": 45, "image": str(image),
            "annotations": {"arrays": str(arrays), "labels": str(labels)}}


class ControlledBackend:
    """Model worker admission in tests without claiming physics or rendering behavior."""

    def __init__(self) -> None:
        self.executions = 0
        self.release = asyncio.Event()
        self.release.set()
        self.artifact: Path | None = None

    async def start(self) -> None:
        """Keep the test backend independent of network worker startup."""

    async def close(self) -> None:
        """Leave no external worker connections to close."""

    async def describe(self) -> list[pb.Capability]:
        """Identify the backend explicitly as a test double."""
        return [pb.Capability(name="test.controlled", availability=pb.AVAILABLE)]

    async def execute(self, task: Task, directory: Path) -> tuple[dict[str, Any], dict[str, float]]:
        """Wait on a controllable barrier before returning a structural result."""
        self.executions += 1
        await self.release.wait()
        return {
            "operation": task.operation,
            "arguments": task.arguments,
            **({"file": str(self.artifact)} if self.artifact else {}),
        }, {}


class GrpcContractTests(unittest.IsolatedAsyncioTestCase):
    """Verify caller-visible behavior over a real localhost HTTP/2 transport."""

    async def asyncSetUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.settings = Settings(
            self.root / "state",
            self.root / "assets",
            (self.root / "results",),
            {},
            Path(__file__).resolve().parents[1],
            capacity=2,
            workers=1,
            min_free_bytes=0,
        )
        self.backend = ControlledBackend()
        self.manager = JobManager(self.settings, self.backend)
        await self.manager.start()
        self.metadata = (("authorization", "Bearer test-token"),)
        await self.connect_gateway()

    async def connect_gateway(self) -> None:
        self.server, port = build_server(self.manager, "127.0.0.1:0", token="test-token")
        await self.server.start()
        self.target = f"127.0.0.1:{port}"
        self.channel = grpc.aio.insecure_channel(self.target)
        self.client = simulation_pb2_grpc.SimulationServiceStub(self.channel)

    async def restart_gateway(self) -> None:
        await self.channel.close()
        await self.server.stop(0)
        await self.manager.close()
        self.manager = JobManager(self.settings, self.backend)
        await self.manager.start()
        await self.connect_gateway()

    async def asyncTearDown(self) -> None:
        await self.channel.close()
        await self.server.stop(0)
        await self.manager.close()
        self.temporary.cleanup()

    async def submit(self, request_id: str, **task: Any) -> shared.JobHandle:
        return await self.client.SubmitJob(
            shared.SubmitJobRequest(request_id=request_id, native_task=native.SubmitTaskRequest(**task)),
            metadata=self.metadata,
            timeout=2,
        )

    async def finish(self, handle: shared.JobHandle) -> shared.Job:
        query = shared.GetJobRequest(job_id=handle.id)
        updates = [job async for job in self.client.WatchJob(query, metadata=self.metadata, timeout=3)]
        job = updates[-1]
        self.assertEqual((job.id, job.native_job.job_id), (handle.id, handle.id))
        self.assertEqual(job, await self.client.GetJob(query, metadata=self.metadata, timeout=2))
        return job

    async def test_unified_submission_manifest_resume_and_release(self) -> None:
        results = self.root / "results"
        results.mkdir()
        self.backend.artifact = results / "state.npz"
        self.backend.artifact.write_bytes(b"example artifact")
        args = {"metadata": self.metadata, "timeout": 3}
        request = shared.SubmitJobRequest(request_id="shared", simulation=shared.SimulateRequest(steps=2))
        handle = await self.client.SubmitJob(request, **args)
        self.assertEqual((await self.client.SubmitJob(request, **args)).id, handle.id)
        request.simulation.steps = 3
        with self.assertRaises(grpc.aio.AioRpcError) as conflict:
            await self.client.SubmitJob(request, **args)
        self.assertEqual(conflict.exception.code(), grpc.StatusCode.ALREADY_EXISTS)
        query = shared.GetJobRequest(job_id=handle.id)
        updates = [job async for job in self.client.WatchJob(query, **args)]
        job = updates[-1]
        self.assertEqual((job.state, job.phase), ("succeeded", "succeeded"))
        (artifact,) = job.artifacts
        self.assertEqual(artifact.relative_path, handle.id + "/state.npz")
        self.assertEqual(artifact.sha256, hashlib.sha256(b"example artifact").hexdigest())
        download = shared.DownloadArtifactRequest(
            job_id=handle.id, artifact_id=artifact.artifact_id, offset=8, chunk_bytes=3
        )
        chunks = [part async for part in self.client.DownloadArtifact(download, **args)]
        self.assertEqual(chunks[0].offset, 8)
        self.assertEqual(b"".join(part.data for part in chunks), b"artifact")
        ack = shared.AckJobRequest(job_id=handle.id)
        released = await self.client.AckJob(ack, **args)
        self.assertTrue(released.released)
        self.assertEqual(released.freed_bytes, artifact.size_bytes)
        self.assertEqual((await self.client.AckJob(ack, **args)).freed_bytes, 0)
        self.assertEqual(self.backend.artifact.read_bytes(), b"example artifact")
        with self.assertRaises(grpc.aio.AioRpcError) as gone:
            await self.client.DownloadArtifact(download, **args).read()
        self.assertEqual(gone.exception.code(), grpc.StatusCode.NOT_FOUND)

    async def test_out_of_order_scene_views_cross_http_and_grpc_before_the_first_camera_finishes(self):
        from a100sim.rpc.scenes import SceneBackend
        from a100sim.service_queue import persist

        worker = JobQueue(self.root / "results")
        worker.ready = True
        http = start_http(worker, "127.0.0.1", 0, "/scene")
        release_writer = threading.Event()
        source_frames = {}
        session = "c" * 32
        def render(payload, directory):
            result = {"session_id": session, "physics_tick": 180, "frames": []}
            for index in (1, 0):
                if index == 0 and not release_writer.wait(10):
                    raise TimeoutError("Client did not download view_1 while view_0 was pending")
                source_frames[index] = write_capture_view(directory, index)
                result["frames"].append(source_frames[index])
                with worker.changed:
                    record = worker.status(directory.name)
                    persist(directory / "job.json", {**record, "ready_capture": result})
                    worker.changed.notify_all()
            return {"result": {**result, "frames": [source_frames[0], source_frames[1]]}}
        worker.process = render
        thread = threading.Thread(target=lambda: worker.run_one(worker.jobs.get(timeout=5)))
        thread.start()
        url = f"http://127.0.0.1:{http.server_address[1]}"
        with patch.dict(os.environ, A100SIM_SCENE_URL=url):
            backend = SceneBackend(self.settings)
        await backend.start()
        self.backend.execute = backend.execute
        options = {"metadata": self.metadata, "timeout": 5}
        try:
            args = {"session_id": session, "camera_views": [{"id": "front"}, {"id": "back"}]}
            handle = await self.submit("stream-retained", extension=native.ExtensionRequest(operation="scene.capture", arguments=args))
            request = shared.GetJobRequest(job_id=handle.id)
            watch = self.client.WatchJob(request, **options)
            async for early in watch:
                if early.artifacts:
                    break
            self.assertEqual(early.native_job.state, native.RUNNING)
            self.assertEqual(len(early.artifacts), 3)
            frame = early.native_job.result["frames"][0]
            self.assertEqual(frame["view_id"], "back")
            self.assertFalse(Path(source_frames[1]["image"]).with_name("view_0.png").exists())
            early_manifest = {item.artifact_id: item for item in early.artifacts}
            async def download_view_one():
                for artifact in early_manifest.values():
                    source = Path(source_frames[1]["image"]).with_name(Path(artifact.relative_path).name)
                    self.assertTrue(source.name.startswith("view_1"))
                    request = shared.DownloadArtifactRequest(job_id=handle.id, artifact_id=artifact.artifact_id)
                    self.assertEqual(b"".join([c.data async for c in self.client.DownloadArtifact(request, **options)]),
                                     source.read_bytes())
            await download_view_one()
            with self.assertRaises(grpc.aio.AioRpcError) as too_early:
                await self.client.AckJob(shared.AckJobRequest(job_id=handle.id), **options)
            self.assertEqual(too_early.exception.code(), grpc.StatusCode.FAILED_PRECONDITION)
            watch.cancel()
            release_writer.set()
            later = [job async for job in self.client.WatchJob(
                shared.GetJobRequest(job_id=handle.id, after_revision=early.native_job.revision), **options)]
            final = later[-1]
            self.assertEqual(final.native_job.state, native.SUCCEEDED, str(final.native_job.failure))
            self.assertEqual(len(final.artifacts), 6)
            self.assertEqual(final.frames_done, 2)
            final_frames = final.native_job.result["frames"]
            self.assertEqual([item["view_id"] for item in final_frames], ["front", "back"])
            self.assertEqual(frame, final_frames[1])
            final_manifest = {item.artifact_id: item for item in final.artifacts}
            self.assertEqual(early_manifest, {key: final_manifest[key] for key in early_manifest})
            await download_view_one()
            self.assertEqual((await self.client.AckJob(shared.AckJobRequest(job_id=handle.id), **options)).released, True)
        finally:
            release_writer.set()
            await backend.close()
            await asyncio.to_thread(thread.join, 5)
            await asyncio.to_thread(http.shutdown)
            http.server_close()

    async def test_capture_rejects_duplicate_views_misplaced_files_and_changed_final_frames(self):
        from a100sim.rpc.backend import simulation_progress

        session = "c" * 32
        for fault in ("duplicate", "misplaced", "changed_final"):
            with self.subTest(fault=fault):
                async def invalid_capture(task, directory):
                    owner = self.root / "results" / directory.name
                    front, back = [write_capture_view(owner, i) for i in range(2)]
                    base = {"session_id": session, "physics_tick": 180}
                    publish = simulation_progress.get()
                    await publish({"worker_id": owner.name, "ready_capture": {**base, "frames": [back]}})
                    next_frame = {"duplicate": back, "misplaced": {**front, "annotations": back["annotations"]},
                                  "changed_final": front}[fault]
                    await publish({"worker_id": owner.name, "ready_capture": {**base, "frames": [back, next_frame]}})
                    final_back = {**back, "fov_degrees": 30} if fault == "changed_final" else back
                    return {**base, "frames": [front, final_back]}, {}
                self.backend.execute = invalid_capture
                args = {"session_id": session, "camera_views": [{"id": "front"}, {"id": "back"}]}
                with self.assertLogs("a100sim.rpc.jobs", "ERROR") as logged:
                    handle = await self.submit(f"invalid-{fault}", extension=native.ExtensionRequest(
                        operation="scene.capture", arguments=args))
                    final = await self.finish(handle)
                self.assertEqual(final.native_job.state, native.FAILED)
                self.assertEqual(final.native_job.failure.code, "INVALID_ARGUMENT")
                self.assertEqual(final.frames_done, 2 if fault == "changed_final" else 1)
                cause = {"duplicate": "Invalid capture view", "misplaced": "misplaced capture artifact",
                         "changed_final": "Final capture disagrees"}[fault]
                self.assertIn(cause, "\n".join(logged.output))

    async def test_authentication_covers_unary_and_streaming_methods(self) -> None:
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.GetCapabilities(Empty(), timeout=1)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNAUTHENTICATED)
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            async for _ in self.client.WatchJob(shared.GetJobRequest(job_id="x"), timeout=1):
                pass
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNAUTHENTICATED)
        info = await self.client.GetCapabilities(Empty(), metadata=self.metadata, timeout=1)
        self.assertEqual(info.api_version, "a100sim.v1")

    async def test_standard_health_and_reflection_share_the_rpc_authentication(self) -> None:
        health = health_pb2_grpc.HealthStub(self.channel)
        status = await health.Check(health_pb2.HealthCheckRequest(service=SERVICE), metadata=self.metadata, timeout=2)
        self.assertEqual(status.status, health_pb2.HealthCheckResponse.SERVING)
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await health.Check(health_pb2.HealthCheckRequest(), timeout=1)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNAUTHENTICATED)

        async def list_services() -> Any:
            yield reflection_pb2.ServerReflectionRequest(list_services="")

        inspector = reflection_pb2_grpc.ServerReflectionStub(self.channel)
        replies = [
            reply async for reply in inspector.ServerReflectionInfo(list_services(), metadata=self.metadata, timeout=2)
        ]
        services = {item.name for item in replies[0].list_services_response.service}
        self.assertIn(SERVICE, services)
        self.assertNotIn("a100sim.v1.Simulator", services)
        retired = self.channel.unary_unary("/a100sim.v1.Simulator/GetCapabilities")
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await retired(b"", metadata=self.metadata, timeout=2)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNIMPLEMENTED)

    async def test_portable_cli_uploads_invokes_downloads_and_probes_health(self) -> None:
        adapter = Path(__file__).resolve().parents[1]
        environment = {**os.environ, "A100SIM_GRPC_TOKEN": "test-token", "PYTHONIOENCODING": "utf-8"}
        for name in ("A100SIM_GRPC_PROBE_TARGET", "A100SIM_GRPC_TLS_CERT", "A100SIM_GRPC_TLS_CA"):
            environment.pop(name, None)

        async def command(script: Path, *arguments: str) -> str:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                str(script),
                *arguments,
                env=environment,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                output, error = await asyncio.wait_for(process.communicate(), timeout=20)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
            self.assertEqual(process.returncode, 0, error.decode(errors="replace"))
            return output.decode()

        client = adapter / "examples/grpc_client.py"
        catalog = json.loads(await command(client, "--target", self.target, "catalog"))
        self.assertEqual(len(catalog["domains"]), 30)
        source = self.root / "source.glb"
        source.write_bytes(b"upload transport fixture; no asset conversion")
        uploaded = json.loads(await command(client, "--target", self.target, "upload", str(source)))
        self.assertEqual(uploaded["size_bytes"], str(source.stat().st_size))
        self.backend.artifact = self.root / "results/observation.json"
        self.backend.artifact.parent.mkdir()
        self.backend.artifact.write_bytes(b'{"fixture":true}')
        downloaded = self.root / "downloads"
        result = await command(client, "--target", self.target, "invoke", "joints.state", "--output", str(downloaded))
        request_id, final = result.split("\n", 1)
        self.assertEqual(json.loads(request_id)["request_id"], json.loads(final)["request_id"])
        self.assertEqual(json.loads(final)["state"], "SUCCEEDED")
        self.assertEqual([item.read_bytes() for item in downloaded.iterdir()], [b'{"fixture":true}'])
        health = await command(adapter / "scripts/wait_ready.py", "--grpc", "--timeout", "5", self.target)
        self.assertIn("Ready: simulator gRPC gateway", health)

    async def test_catalog_exposes_every_domain_and_rejects_gaps_before_admission(self) -> None:
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.GetApiCatalog(Empty(), timeout=2)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNAUTHENTICATED)
        catalog = await self.client.GetApiCatalog(Empty(), metadata=self.metadata, timeout=3)
        self.assertEqual(catalog.simulator_version, "6.2.0.0")
        self.assertEqual([domain.number for domain in catalog.domains], list(range(1, 31)))
        self.assertEqual(sum(len(domain.features) for domain in catalog.domains), 139)
        before = len(self.manager.records)
        for feature_id, code in [
            ("range_sensors.rtx_lidar", grpc.StatusCode.UNIMPLEMENTED),
            ("learning.reset_training", grpc.StatusCode.UNIMPLEMENTED),
            ("does.not.exist", grpc.StatusCode.NOT_FOUND),
        ]:
            with self.subTest(feature_id=feature_id), self.assertRaises(grpc.aio.AioRpcError) as failure:
                await self.client.SubmitJob(
                    shared.SubmitJobRequest(
                        request_id="gap", native_feature=native.FeatureRequest(feature_id=feature_id)
                    ),
                    metadata=self.metadata,
                    timeout=2,
                )
            self.assertEqual(failure.exception.code(), code)
        self.assertEqual(len(self.manager.records), before)

    async def test_feature_invocation_preserves_typed_validation_and_idempotency(self) -> None:
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.SubmitJob(
                shared.SubmitJobRequest(native_feature=native.FeatureRequest(feature_id="joints.state")), timeout=2
            )
        self.assertEqual(failure.exception.code(), grpc.StatusCode.UNAUTHENTICATED)
        feature = shared.SubmitJobRequest(
            request_id="same-operation",
            native_feature=native.FeatureRequest(
                feature_id="joints.velocity", arguments={"targets": [{"values": [0.2, -0.1]}], "steps": 2}
            ),
        )
        invoked = await self.client.SubmitJob(feature, metadata=self.metadata, timeout=2)
        direct = await self.submit(
            "same-operation",
            control=native.ControlRequest(
                mode=native.VELOCITY, targets=[native.JointTargets(values=[0.2, -0.1])], steps=2
            ),
        )
        self.assertEqual(invoked.id, direct.id)
        self.assertEqual((await self.finish(invoked)).native_job.state, native.SUCCEEDED)
        self.assertEqual(self.backend.executions, 1)
        for arguments in ({"unknown": True}, {"mode": "EFFORT"}, {"steps": -1}, {"steps": "not-an-integer"}):
            with self.subTest(arguments=arguments), self.assertRaises(grpc.aio.AioRpcError) as failure:
                await self.client.SubmitJob(
                    shared.SubmitJobRequest(
                        request_id="invalid",
                        native_feature=native.FeatureRequest(feature_id="joints.velocity", arguments=arguments),
                    ),
                    metadata=self.metadata,
                    timeout=2,
                )
            self.assertEqual(failure.exception.code(), grpc.StatusCode.INVALID_ARGUMENT)
        snapshot = await self.client.SubmitJob(
            shared.SubmitJobRequest(
                request_id="empty-message", native_feature=native.FeatureRequest(feature_id="joints.state")
            ),
            metadata=self.metadata,
            timeout=2,
        )
        self.assertEqual((await self.finish(snapshot)).native_job.operation, "snapshot")

    async def test_idempotency_executes_once_and_rejects_changed_payload(self) -> None:
        requests = [self.submit("same-id", step=native.StepRequest(steps=3)) for _ in range(12)]
        jobs = await asyncio.gather(*requests)
        self.assertEqual(len({job.id for job in jobs}), 1)
        job = await self.finish(jobs[0])
        self.assertEqual((job.state, job.native_job.state), ("succeeded", native.SUCCEEDED))
        self.assertEqual(self.backend.executions, 1)
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.submit("same-id", step=native.StepRequest(steps=4))
        self.assertEqual(failure.exception.code(), grpc.StatusCode.ALREADY_EXISTS)

    async def test_queue_backpressure_and_queued_only_cancellation(self) -> None:
        self.backend.release.clear()
        active = await self.submit("active", snapshot=Empty())
        for _ in range(50):
            if self.backend.executions:
                break
            await asyncio.sleep(0.002)
        queued = await self.submit("queued", snapshot=Empty())
        await self.submit("queued-2", snapshot=Empty())
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.submit("overflow", snapshot=Empty())
        self.assertEqual(failure.exception.code(), grpc.StatusCode.RESOURCE_EXHAUSTED)
        cancelled = await self.client.CancelJob(shared.GetJobRequest(job_id=queued.id), metadata=self.metadata)
        self.assertEqual((cancelled.state, cancelled.native_job.state), ("interrupted", native.CANCELLED))
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.CancelJob(shared.GetJobRequest(job_id=active.id), metadata=self.metadata)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.FAILED_PRECONDITION)
        self.backend.release.set()
        await self.finish(active)
        await asyncio.wait_for(self.manager.queue.join(), timeout=2)
        self.assertEqual(self.backend.executions, 2)

    async def test_watch_deadline_does_not_cancel_or_duplicate_mutation(self) -> None:
        self.backend.release.clear()
        job = await self.submit("deadline", step=native.StepRequest(steps=5))
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            async for _ in self.client.WatchJob(
                shared.GetJobRequest(job_id=job.id), timeout=0.03, metadata=self.metadata
            ):
                pass
        self.assertEqual(failure.exception.code(), grpc.StatusCode.DEADLINE_EXCEEDED)
        retry = await self.submit("deadline", step=native.StepRequest(steps=5))
        self.assertEqual(retry.id, job.id)
        self.backend.release.set()
        self.assertEqual((await self.finish(retry)).state, "succeeded")
        self.assertEqual(self.backend.executions, 1)

    async def test_asset_upload_download_resume_and_job_ownership(self) -> None:
        contents = b"uploaded robot description"

        async def upload(path: str = "robot.urdf", digest: str = "") -> Any:
            yield native.UploadChunk(asset_id="robot", relative_path=path, data=contents[:7], sha256=digest)
            yield native.UploadChunk(data=contents[7:])

        uploaded = await self.client.UploadAsset(
            upload(digest=hashlib.sha256(contents).hexdigest()), metadata=self.metadata
        )
        self.assertEqual(uploaded.size_bytes, len(contents))
        listed = await self.client.ListAssets(Empty(), metadata=self.metadata)
        self.assertEqual([(a.asset_id, list(a.files)) for a in listed.assets], [("robot", ["robot.urdf"])])
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.UploadAsset(upload(), metadata=self.metadata)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.ALREADY_EXISTS)
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.UploadAsset(upload("../escape"), metadata=self.metadata)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.INVALID_ARGUMENT)
        with self.assertRaises(grpc.aio.AioRpcError):
            await self.client.UploadAsset(upload("bad.urdf", "0" * 64), metadata=self.metadata)
        self.assertFalse((self.settings.asset_root / "robot/bad.urdf").exists())
        result = self.root / "results" / "image.png"
        result.parent.mkdir()
        result.write_bytes(contents)
        self.backend.artifact = result
        job = await self.finish(await self.submit("artifact", snapshot=Empty()))
        self.assertEqual(len(job.artifacts), 1)
        self.assertTrue(MessageToDict(job.native_job.result)["file"].startswith("artifact://"))
        blocks = [
            chunk.data
            async for chunk in self.client.DownloadArtifact(
                shared.DownloadArtifactRequest(
                    job_id=job.id, artifact_id=job.artifacts[0].artifact_id, offset=7, chunk_bytes=4
                ),
                metadata=self.metadata,
            )
        ]
        self.assertEqual(b"".join(blocks), contents[7:])
        self.backend.artifact = None
        another = await self.finish(await self.submit("other", snapshot=Empty()))
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            async for _ in self.client.DownloadArtifact(
                shared.DownloadArtifactRequest(job_id=another.id, artifact_id=job.artifacts[0].artifact_id),
                metadata=self.metadata,
            ):
                pass
        self.assertEqual(failure.exception.code(), grpc.StatusCode.NOT_FOUND)
        ack = await self.client.AckJob(shared.AckJobRequest(job_id=job.id), metadata=self.metadata)
        self.assertTrue(ack.released)
        self.assertEqual(ack.freed_bytes, len(contents))
        self.assertEqual(result.read_bytes(), contents)

    async def test_ordered_native_submissions_and_unknown_jobs(self) -> None:
        jobs = [
            await self.finish(await self.submit(f"ordered-{i}", step=native.StepRequest(steps=i + 1))) for i in range(4)
        ]
        self.assertEqual([job.native_job.request_id for job in jobs], [f"ordered-{i}" for i in range(4)])
        self.assertTrue(all(job.state == "succeeded" for job in jobs))
        self.assertEqual(self.backend.executions, len(jobs))
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.GetJob(shared.GetJobRequest(job_id="0" * 32), metadata=self.metadata)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.NOT_FOUND)

    async def test_restart_preserves_deduplication_and_does_not_replay(self) -> None:
        self.backend.release.clear()
        job = await self.submit("restart", snapshot=Empty())
        await self.restart_gateway()
        recovered = await self.submit("restart", snapshot=Empty())
        self.assertEqual(recovered.id, job.id)
        saved = await self.finish(recovered)
        self.assertEqual((saved.state, saved.native_job.state), ("interrupted", native.INTERRUPTED))
        self.assertTrue(self.manager.queue.empty())

    async def test_historical_native_artifacts_are_readable_under_the_original_job_id(self) -> None:
        source = self.root / "results" / "legacy.txt"
        source.parent.mkdir()
        source.write_bytes(b"historical artifact")
        self.backend.artifact = source
        # Seed a historical native job using the unchanged internal record format.
        original = await self.manager.submit(pb.SubmitTaskRequest(request_id="historical", snapshot=Empty()))
        await asyncio.wait_for(self.manager.queue.join(), timeout=2)
        record = self.manager.get_record(original.job_id)
        record.pop("snapshot_artifacts")
        record.pop("unified")
        self.manager._persist(record)
        await self.restart_gateway()
        recovered = await self.submit("historical", snapshot=Empty())
        self.assertEqual(recovered.id, original.job_id)
        job = await self.finish(recovered)
        self.assertEqual((job.state, job.native_job.state), ("succeeded", native.SUCCEEDED))
        (artifact,) = job.artifacts
        self.assertEqual(artifact.artifact_id, job.native_job.artifacts[0].artifact_id)
        download = shared.DownloadArtifactRequest(job_id=job.id, artifact_id=artifact.artifact_id)
        stream = self.client.DownloadArtifact(download, metadata=self.metadata)
        contents = b"".join([part.data async for part in stream])
        self.assertEqual(contents, source.read_bytes())
        with self.assertRaises(grpc.aio.AioRpcError) as failure:
            await self.client.AckJob(shared.AckJobRequest(job_id=job.id), metadata=self.metadata)
        self.assertEqual(failure.exception.code(), grpc.StatusCode.FAILED_PRECONDITION)
        self.assertEqual(source.read_bytes(), b"historical artifact")
        self.assertEqual(self.backend.executions, 1)

    async def test_watch_delivers_terminal_revision_if_job_finishes_between_reads(self) -> None:
        self.backend.release.clear()
        handle = await self.submit("watch-race", snapshot=Empty())
        query = shared.GetJobRequest(job_id=handle.id)
        updates = self.client.WatchJob(query, metadata=self.metadata, timeout=3)
        first = await updates.read()
        self.assertIn(first.native_job.state, (native.QUEUED, native.RUNNING))
        self.backend.release.set()
        await asyncio.wait_for(self.manager.queue.join(), timeout=2)
        query.after_revision = first.native_job.revision
        resumed = [job async for job in self.client.WatchJob(query, metadata=self.metadata, timeout=2)]
        self.assertEqual([job.state for job in resumed], ["succeeded"])
        self.assertEqual(resumed[0].native_job.state, native.SUCCEEDED)
        self.assertGreater(resumed[0].native_job.revision, first.native_job.revision)
        updates.cancel()


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    """Check typed operation coverage and actual internal HTTP job observation."""

    async def test_legacy_worker_is_observed_without_queries_or_resubmitting_work(self) -> None:
        from aiohttp import web

        submissions = 0
        observations = 0

        async def health(request: web.Request) -> web.Response:
            return web.json_response({"status": "ready", "engine": "legacy transport fixture; no GPU"})

        async def submit(request: web.Request) -> web.Response:
            nonlocal submissions
            submissions += 1
            return web.json_response({"id": "a" * 32, "state": "queued"}, status=202)

        async def observe(request: web.Request) -> web.Response:
            nonlocal observations
            self.assertFalse(request.query)
            observations += 1
            return web.json_response({"state": "succeeded" if observations >= 3 else "running", "verified": True})

        app = web.Application()
        app.router.add_get("/health", health)
        app.router.add_post("/simulate", submit)
        app.router.add_get("/jobs/{identity}", observe)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        try:
            with tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                url = "http://127.0.0.1:" + str(site._server.sockets[0].getsockname()[1])
                settings = Settings(root / "state", root / "assets", (), {"generic": url}, root)
                backend = SimulatorBackend(settings)
                await backend.start()
                try:
                    result, _ = await backend.execute(Task("simulate", {}), root / "output")
                finally:
                    await backend.close()
        finally:
            await runner.cleanup()
        self.assertTrue(result["verified"])
        self.assertEqual(submissions, 1)
        self.assertEqual(observations, 3)

    async def test_registered_operation_exposes_schema_and_job_scoped_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            settings = Settings(root / "state", root / "assets", (root / "state/workflows",), {}, root)
            backend = SimulatorBackend(settings)

            async def write_sample(arguments: dict[str, Any], directory: Path) -> dict[str, Any]:
                path = directory / "sample.txt"
                path.write_text(str(arguments["value"]), encoding="utf-8")
                return {"file": str(path), "value": arguments["value"]}

            backend.register(
                "write_sample",
                RegisteredOperation(write_sample, "test file output", {"type": "object", "required": ["value"]}),
            )
            manager = JobManager(settings, backend)
            await manager.start()
            try:
                capabilities = await backend.describe()
                operation = next(item for item in capabilities if item.name == "extension.write_sample")
                self.assertEqual(operation.availability, pb.AVAILABLE)
                self.assertEqual(operation.details["parameter_schema"]["required"], ["value"])
                job = await manager.submit(
                    pb.SubmitTaskRequest(
                        request_id="registered",
                        extension=pb.ExtensionRequest(operation="write_sample", arguments={"value": 3}),
                    )
                )
                async for job in manager.observe(job.job_id):
                    pass
                self.assertEqual(job.state, pb.SUCCEEDED, str(job.failure))
                self.assertEqual(job.result["value"], 3)
                self.assertEqual(len(job.artifacts), 1)
                self.assertTrue(job.result["file"].startswith("artifact://"))
            finally:
                await manager.close()

    async def test_protocol_maps_every_builtin_operation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            assets = AssetStore(Path(temporary), 1024)
            robot = assets.root / "robot"
            robot.mkdir()
            (robot / "robot.urdf").write_text("<robot/>")
            (robot / "scene.glb").write_bytes(b"glb")
            requests = {
                "simulate": pb.SimulateRequest(bodies=[pb.Body(shape=pb.MESH, asset_id="robot")]),
                "render_asset": pb.RenderSettings(),
                "snapshot": Empty(),
                "step": pb.StepRequest(steps=1),
                "control": pb.ControlRequest(targets=[pb.JointTargets(values=[0, 0])]),
                "dynamics": Empty(),
                "scan": Empty(),
                "capture": pb.CaptureRequest(),
                "gripper": pb.GripperRequest(operation="cycle"),
                "trajectory": pb.TrajectoryRequest(),
                "differential_drive": pb.DifferentialDriveRequest(),
                "rl_step": pb.ControlRequest(targets=[pb.JointTargets(values=[0, 0])]),
                "cloth": pb.ClothRequest(),
                "import_robot": pb.ImportRobotRequest(asset_id="robot", relative_path="robot.urdf"),
                "newton": pb.NewtonRequest(),
                "convert_asset": pb.ConvertAssetRequest(asset_id="robot", relative_path="scene.glb"),
                "export_scene": Empty(),
                "inspect_gains": Empty(),
                "ros2_status": Empty(),
                "randomize": pb.RandomizeRequest(scene=pb.SimulateRequest(bodies=[pb.Body(id="sample")])),
            }
            for name, message in requests.items():
                with self.subTest(name=name):
                    task = decode(pb.SubmitTaskRequest(request_id="test", **{name: message}), assets)
                    self.assertEqual(task.operation, name)
            zero = decode(
                pb.SubmitTaskRequest(request_id="zero", simulate=pb.SimulateRequest(gravity=0, ground=False)), assets
            )
            self.assertEqual(zero.arguments["gravity"], 0)
            self.assertFalse(zero.arguments["ground"])
            with self.assertRaises(ValueError):
                decode(
                    pb.SubmitTaskRequest(request_id="nan", simulate=pb.SimulateRequest(gravity=float("nan"))), assets
                )

    async def test_catalog_covers_protocol_operations_and_keeps_scope_separate_from_readiness(self) -> None:
        operations = set(SCOPES)
        mapped = {feature.task for domain in DOMAINS for feature in domain.features if feature.task}
        self.assertEqual(operations | {"extension"}, mapped)
        extensions = {
            feature.fixed["operation"]
            for domain in DOMAINS
            for feature in domain.features
            if feature.task == "extension"
        }
        self.assertEqual(extensions, {"scene.preview"})
        ready = [pb.Capability(name=name, availability=pb.AVAILABLE) for name in operations]
        for capabilities, expected in (([], pb.UNAVAILABLE), (ready, pb.PARTIAL)):
            catalog = build_catalog(capabilities)
            item = next(
                feature for domain in catalog.domains for feature in domain.features if feature.id == "rendering.pbr"
            )
            self.assertEqual(item.support, pb.PARTIAL)
            self.assertEqual(item.availability, expected)
            self.assertIn("material", item.request_schema["properties"]["bodies"]["items"]["properties"])
        ids = [domain.name + "." + feature.name for domain in DOMAINS for feature in domain.features]
        self.assertEqual(len(ids), len(set(ids)))

    async def test_randomization_is_reproducible_and_routes_materials_to_generic(self) -> None:
        from a100sim.batch_physics import ResidentPhysics

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = AssetStore(root / "assets", 1024)
            message = pb.RandomizeRequest(
                scene=pb.SimulateRequest(
                    bodies=[pb.Body(id="a"), pb.Body(id="b")], render=pb.RenderSettings(size=256, spp=4)
                ),
                seed=0,
                position_min=[-1, -2, 2],
                position_max=[1, 2, 3],
                randomize_color=True,
                metallic_range=[0.1, 0.6],
                roughness_range=[0.2, 0.8],
                mass_range=[0.1, 2],
            )
            request = pb.SubmitTaskRequest(request_id="random", randomize=message)
            first = decode(request, store)
            self.assertEqual(first, decode(request, store))
            self.assertEqual(first.arguments["_randomization"]["seed"], 0)
            for body in first.arguments["bodies"]:
                self.assertLessEqual(0.1, body["material"]["metallic"])
                self.assertLessEqual(body["material"]["metallic"], 0.6)
            queue = PhysicsQueue(root / "jobs")
            arguments = {
                key: value for key, value in first.arguments.items() if not key.startswith("_") and key != "route"
            }
            normalized = queue.prepare(arguments)
            self.assertFalse(ResidentPhysics.accepts(normalized))
            message.seed = 1
            self.assertNotEqual(
                first.arguments, decode(pb.SubmitTaskRequest(request_id="other", randomize=message), store).arguments
            )
            for patch in ({"position_min": [1, 2]}, {"roughness_range": [1, 0]}, {"mass_range": [0, 1]}):
                invalid = pb.RandomizeRequest()
                invalid.CopyFrom(message)
                for key, values in patch.items():
                    getattr(invalid, key)[:] = values
                with self.subTest(patch=patch), self.assertRaises(ValueError):
                    decode(pb.SubmitTaskRequest(request_id="invalid", randomize=invalid), store)

    async def test_real_internal_job_queue_supports_long_poll_and_artifacts(self) -> None:
        class Worker(JobQueue):
            def process(self, payload: dict[str, Any], directory: Path) -> dict[str, Any]:
                time.sleep(0.03)
                path = directory / "result.bin"
                path.write_bytes(b"worker-output")
                return {"echo": payload["bodies"], "result_file": str(path)}

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            state = Worker(root / "results")
            state.ready = True
            http = start_http(state, "127.0.0.1", 0, "/simulate")
            threading.Thread(target=lambda: state.run_one(state.jobs.get()), daemon=True).start()
            settings = Settings(
                root / "state",
                root / "assets",
                (root / "results",),
                {"generic": f"http://127.0.0.1:{http.server_port}"},
                root,
            )
            backend = SimulatorBackend(settings)
            manager = JobManager(settings, backend)
            await manager.start()
            try:
                job = await manager.submit(
                    pb.SubmitTaskRequest(
                        request_id="http", simulate=pb.SimulateRequest(bodies=[pb.Body(id="cube")], route=pb.GENERIC)
                    )
                )
                async for job in manager.observe(job.job_id):
                    pass
                self.assertEqual(job.state, pb.SUCCEEDED, str(job.failure))
                self.assertGreater(job.timings.upstream_execution_seconds, 0.02)
                self.assertEqual(len(job.artifacts), 1)
                self.assertTrue(
                    ArtifactStore(settings.artifact_roots)
                    .validate(manager.get_record(job.job_id)["artifacts"][0]["path"])
                    .is_file()
                )
            finally:
                await manager.close()
                await asyncio.to_thread(http.shutdown)
                http.server_close()


if __name__ == "__main__":
    unittest.main()
