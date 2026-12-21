"""Bound and persist task execution with idempotency and revisioned observations."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import sqlite3
import time
import uuid
from collections.abc import AsyncIterator
from functools import partial
from typing import Any

import grpc
from google.protobuf.struct_pb2 import Struct

from a100sim.rpc.backend import TaskBackend, simulation_progress
from a100sim.rpc.codec import Task, decode
from a100sim.rpc.config import Settings
from a100sim.rpc.errors import ServiceError
from a100sim.rpc.storage import ArtifactStore, AssetStore
from a100sim.rpc.v1 import simulator_pb2 as pb
from a100sim.scenes.contracts import OPERATIONS

LOGGER = logging.getLogger(__name__)
TERMINAL = {"SUCCEEDED", "FAILED", "CANCELLED", "INTERRUPTED"}


class JobManager:
    """Own bounded execution and durable deduplication in the gateway event loop."""

    def __init__(self, settings: Settings, backend: TaskBackend) -> None:
        settings.validate()
        self.settings = settings
        self.backend = backend
        self.assets = AssetStore(settings.asset_root, settings.max_upload_bytes)
        self.artifacts = ArtifactStore(settings.artifact_roots)
        settings.state_root.mkdir(parents=True, exist_ok=True)
        self.database = sqlite3.connect(settings.state_root / "jobs.sqlite3")
        self.database.execute("PRAGMA journal_mode=WAL")
        self.database.execute("PRAGMA synchronous=FULL")
        self.database.execute("CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, record TEXT NOT NULL)")
        self.records: dict[str, dict[str, Any]] = {}
        self.request_ids: dict[str, str] = {}
        self.tasks: dict[str, Task] = {}
        self.queue: asyncio.Queue[str] = asyncio.Queue(settings.capacity)
        self.changed = asyncio.Condition()
        self.workers: list[asyncio.Task[None]] = []
        self.accepting = True
        self.started_at = time.monotonic()
        self.downloads: dict[str, int] = {}
        for identity, text in self.database.execute("SELECT id, record FROM jobs").fetchall():
            record = json.loads(text)
            self.records[identity] = record
            self.request_ids[record["request_id"]] = identity
            interrupted = record["state"] == "INTERRUPTED" and record.get("failure", {}).get("code") == "ABORTED"
            if record["state"] not in TERMINAL or interrupted:
                recovered = self._recover_scene_observation(record)
                if recovered is not None and not self.queue.full():
                    self._enqueue_scene_observation(record, recovered)
                    continue
            if record["state"] not in TERMINAL:
                record.update(
                    state="INTERRUPTED",
                    revision=record["revision"] + 1,
                    failure={"code": "ABORTED", "message": "Gateway restarted; task was not replayed"},
                )
                self._persist(record)

    async def start(self) -> None:
        """Open the backend and start bounded dispatch workers."""
        await self.backend.start()
        self.workers = [asyncio.create_task(self._work(), name=f"rpc-worker-{i}") for i in range(self.settings.workers)]
        self.workers.append(asyncio.create_task(self._expire_artifacts(), name="rpc-artifact-retention"))

    async def close(self) -> None:
        """Stop local dispatch and persist interrupted work without retrying upstream effects."""
        self.accepting = False
        for worker in self.workers:
            worker.cancel()
        await asyncio.gather(*self.workers, return_exceptions=True)
        for record in self.records.values():
            if record["state"] not in TERMINAL and self._recover_scene_observation(record) is None:
                self._update(
                    record,
                    state="INTERRUPTED",
                    failure={"code": "ABORTED", "message": "Gateway stopped; task was not replayed"},
                )
        async with self.changed:
            self.changed.notify_all()
        await self.backend.close()
        self.database.close()

    def _persist(self, record: dict[str, Any]) -> None:
        with self.database:
            self.database.execute(
                "INSERT OR REPLACE INTO jobs VALUES (?, ?)", (record["job_id"], json.dumps(record, allow_nan=False))
            )

    def _update(self, record: dict[str, Any], **values: Any) -> None:
        record.update(values)
        record["revision"] += 1
        self._persist(record)

    def _scene_receipt(self, record: dict[str, Any]) -> dict[str, Any] | None:
        operation = record["operation"].removeprefix("extension.")
        if operation not in OPERATIONS or operation == record["operation"]:
            return None
        directory = self.settings.state_root / "workflows" / record["job_id"]
        try:
            receipt = json.loads((directory / "scene-worker.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            return None
        if isinstance(receipt, dict) and receipt.get("operation") == operation:
            identity = receipt.get("id")
            if isinstance(identity, str) and re.fullmatch(r"[a-f0-9]{32}", identity):
                return receipt
        return None

    def _recover_scene_observation(self, record: dict[str, Any]) -> Task | None:
        receipt = self._scene_receipt(record)
        if receipt is None:
            return None
        directory = self.settings.state_root / "workflows" / record["job_id"]
        try:
            snapshot = json.loads((directory / "scene-observation.json").read_text(encoding="utf8"))
        except (OSError, ValueError):
            return None
        if isinstance(snapshot, dict) and snapshot.get("id") == receipt["id"]:
            arguments = snapshot.get("arguments")
            if isinstance(arguments, dict):
                return Task(record["operation"], arguments)
        return None

    def _enqueue_scene_observation(self, record: dict[str, Any], task: Task) -> None:
        identity = record["job_id"]
        self.tasks[identity] = task
        record.pop("finished_at", None)
        self._update(record, state="QUEUED", failure={},
                     resumed_observations=record.get("resumed_observations", 0) + 1)
        self.queue.put_nowait(identity)

    def get_record(self, identity: str) -> dict[str, Any]:
        """Read a retained job or raise a stable NOT_FOUND error."""
        try:
            return self.records[identity]
        except KeyError as error:
            raise ServiceError(grpc.StatusCode.NOT_FOUND, "Job does not exist or has expired") from error

    def encode(self, record: dict[str, Any]) -> pb.Job:
        """Create a public snapshot without backend addresses or artifact file paths."""
        result = Struct()
        result.update(record.get("result", {}))
        return pb.Job(
            job_id=record["job_id"],
            request_id=record["request_id"],
            operation=record["operation"],
            state=pb.JobState.Value(record["state"]),
            revision=record["revision"],
            result=result,
            failure=pb.Failure(**record.get("failure", {})),
            artifacts=[
                pb.Artifact(**{key: item[key] for key in ("artifact_id", "name", "size_bytes", "media_type")})
                for item in record.get("artifacts", [])
            ],
            timings=pb.Timings(**record.get("timings", {})),
            created_at_unix=record["created_at_unix"],
        )

    async def submit(self, request: pb.SubmitTaskRequest, *, snapshot_artifacts: bool = False) -> pb.Job:
        """Atomically deduplicate, persist and enqueue one request."""
        if not self.accepting:
            raise ServiceError(grpc.StatusCode.UNAVAILABLE, "Gateway is stopping")
        identity_message = pb.SubmitTaskRequest()
        identity_message.CopyFrom(request)
        identity_message.ClearField("request_id")
        digest = hashlib.sha256(identity_message.SerializeToString(deterministic=True)).hexdigest()
        return self._admit(
            request.request_id, digest, lambda: decode(request, self.assets), snapshot_artifacts=snapshot_artifacts
        )

    def submit_simulation(self, request_id, simulation, decode_simulation):
        digest = hashlib.sha256(b"isaacsim_rpc.v1\0" + simulation.SerializeToString(deterministic=True)).hexdigest()
        return self._admit(request_id, digest, decode_simulation, unified=True)

    def _admit(self, request_id, digest, decode_task, *, unified=False, snapshot_artifacts=False):
        if not self.accepting:
            raise ServiceError(grpc.StatusCode.UNAVAILABLE, "Gateway is stopping")
        if not request_id.strip() or len(request_id) > 128:
            raise ValueError("request_id must contain 1-128 characters")
        if previous := self.request_ids.get(request_id):
            record = self.records[previous]
            if record["digest"] != digest:
                raise ServiceError(grpc.StatusCode.ALREADY_EXISTS, "request_id was already used for a different task")
            failure = record.get("failure", {})
            observation_ended = (
                record["state"] == "FAILED" and failure.get("code") == "DEADLINE_EXCEEDED"
            ) or (record["state"] == "INTERRUPTED" and failure.get("code") == "ABORTED")
            if observation_ended:
                receipt = self._scene_receipt(record)
                if receipt and (record["state"] == "INTERRUPTED" or receipt.get("retained") is True):
                    if self.queue.full():
                        raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED, "Gateway observation queue is full")
                    self._enqueue_scene_observation(record, decode_task())
            return self.encode(record)
        task = decode_task()
        if unified and shutil.disk_usage(self.settings.state_root).free < self.settings.min_free_bytes:
            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED, "Insufficient space in the artifact store")
        if self.queue.full():
            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED, "Gateway queue is full; no task was accepted")
        self._prune()
        identity = uuid.uuid4().hex
        record = {
            "job_id": identity,
            "request_id": request_id,
            "digest": digest,
            "operation": task.operation,
            "state": "QUEUED",
            "revision": 1,
            "created_at_unix": time.time(),
            "unified": unified,
            "snapshot_artifacts": snapshot_artifacts,
        }
        self._persist(record)
        self.records[identity] = record
        self.request_ids[request_id] = identity
        self.tasks[identity] = task
        self.queue.put_nowait(identity)
        return self.encode(record)

    async def cancel(self, identity: str) -> pb.Job:
        """Cancel only work that has not been dispatched to any simulator worker."""
        async with self.changed:
            record = self.get_record(identity)
            accepted_scene = record["state"] == "QUEUED" and record.get("resumed_observations")
            if record["state"] == "RUNNING" or accepted_scene:
                raise ServiceError(
                    grpc.StatusCode.FAILED_PRECONDITION,
                    "Running simulator work cannot be safely cancelled; observe its job to completion",
                )
            if record["state"] == "QUEUED":
                self._update(record, state="CANCELLED")
                self.tasks.pop(identity, None)
                self.changed.notify_all()
            return self.encode(record)

    async def observe(self, identity: str, revision: int = 0) -> AsyncIterator[pb.Job]:
        """Yield state transitions without polling the database or replaying execution."""
        while True:
            async with self.changed:
                record = self.get_record(identity)
                await self.changed.wait_for(
                    lambda current=record, after=revision: current["revision"] > after or current["state"] in TERMINAL
                )
                snapshot = self.encode(record)
            if snapshot.revision > revision:
                yield snapshot
                revision = snapshot.revision
            if snapshot.state in (pb.SUCCEEDED, pb.FAILED, pb.CANCELLED, pb.INTERRUPTED):
                return

    def _prune(self) -> None:
        if len(self.records) < self.settings.retained_jobs:
            return
        completed = sorted(
            (item for item in self.records.values() if item["state"] in TERMINAL
             and (not (item.get("unified") or item.get("snapshot_artifacts"))
                  or item.get("released") or item["state"] != "SUCCEEDED")
             and not self.downloads.get(item["job_id"])),
            key=lambda item: item["created_at_unix"],
        )
        if not completed:
            raise ServiceError(grpc.StatusCode.RESOURCE_EXHAUSTED, "Retained job capacity is occupied")
        for record in completed[: max(1, len(completed) // 4)]:
            if record.get("unified") or record.get("snapshot_artifacts"):
                self.release_artifacts(record)
            self.records.pop(record["job_id"])
            self.request_ids.pop(record["request_id"])
            with self.database:
                self.database.execute("DELETE FROM jobs WHERE id = ?", (record["job_id"],))

    async def _publish_capture(self, record, value):
        """Snapshot completed views before adding their handles to the observable job revision."""
        ready = value["ready_capture"]
        args = self.tasks[record["job_id"]].arguments
        if ready["session_id"] != args["session_id"]:
            raise ValueError("Capture publication belongs to another scene")
        old = record.get("result", {})
        if old and ready["physics_tick"] != old["physics_tick"]:
            raise ValueError("Capture publication changed physics tick")
        done = len(old.get("frames", []))
        fresh = ready["frames"][done:]
        if not fresh:
            return
        expected = args["camera_views"]
        indices = {view["id"]: i for i, view in enumerate(expected)}
        seen = {frame["view_id"] for frame in old.get("frames", [])}
        for frame in fresh:
            view_id = frame.get("view_id")
            index = indices.get(view_id)
            if index is None or view_id in seen or not frame.get("camera_world") or not frame.get("fov_degrees"):
                raise ValueError("Invalid capture view or calibration")
            seen.add(view_id)
            for path, filename in ((frame["image"], f"view_{index}.png"),
                                   (frame["annotations"]["arrays"], f"view_{index}-annotations.npz"),
                                   (frame["annotations"]["labels"], f"view_{index}-labels.json")):
                output = self.artifacts.validate(path)
                valid_names = {filename, filename + ".zst"} if filename.endswith("-annotations.npz") else {filename}
                if output.name not in valid_names or output.parent.name != value["worker_id"] or output.stat().st_size == 0:
                    raise ValueError("Incomplete or misplaced capture artifact")
        directory = self.settings.state_root / "downloads" / record["job_id"]
        existing = record.get("artifacts", [])
        partial, artifacts = await asyncio.to_thread(self.artifacts.snapshot, {"frames": fresh}, directory, existing)
        result = {"session_id": ready["session_id"], "physics_tick": ready["physics_tick"],
                  "frames": old.get("frames", []) + partial["frames"]}
        async with self.changed:
            self._update(record, result=result, artifacts=existing + artifacts, published_frame_count=len(result["frames"]),
                         phase="rendering", frames_done=len(result["frames"]), frames_total=len(expected))
            self.changed.notify_all()

    async def _work(self) -> None:
        while True:
            identity = await self.queue.get()
            record = self.records.get(identity)
            if record is None:
                self.queue.task_done()
                continue
            try:
                if record["state"] != "QUEUED":
                    continue
                started = time.perf_counter()
                timings = {"gateway_queue_seconds": time.time() - record["created_at_unix"]}
                async with self.changed:
                    self._update(record, state="RUNNING", phase="simulating", started_at=time.time(), timings=timings)
                    self.changed.notify_all()
                async def progress(value):
                    fields = {key: value[key] for key in ("phase", "frames_done", "frames_total")
                              if key in value and record.get(key) != value[key]}
                    if fields:
                        async with self.changed:
                            self._update(record, **fields)
                            self.changed.notify_all()

                task = self.tasks[identity]
                callback = progress if record.get("unified") else None
                if (record.get("snapshot_artifacts") and task.operation == "extension.scene.capture"
                        and task.arguments.get("camera_views") and task.arguments.get("annotations", True)):
                    callback = partial(self._publish_capture, record)
                token = simulation_progress.set(callback)
                try:
                    result, backend_timings = await self.backend.execute(
                        self.tasks[identity], self.settings.state_root / "workflows" / identity
                    )
                finally:
                    simulation_progress.reset(token)
                async with self.changed:
                    if record.get("cancel_requested"):
                        self._update(record, state="INTERRUPTED", finished_at=time.time(),
                                     failure={"code": "CANCELLED", "message": "Cancelled by client"})
                        self.changed.notify_all()
                        continue
                    self._update(record, phase="writing_artifacts")
                    self.changed.notify_all()
                if record.get("unified") or record.get("snapshot_artifacts"):
                    cleaned, artifacts = await asyncio.to_thread(
                        self.artifacts.snapshot, result, self.settings.state_root / "downloads" / identity,
                        record.get("artifacts", [])
                    )
                    if record.get("published_frame_count"):
                        ready = record["result"]
                        expected_ids = [view["id"] for view in task.arguments["camera_views"]]
                        final_frames = {frame["view_id"]: frame for frame in cleaned["frames"]}
                        if (expected_ids != [frame["view_id"] for frame in cleaned["frames"]]
                                or ready["session_id"] != cleaned["session_id"] or ready["physics_tick"] != cleaned["physics_tick"]
                                or any(frame != final_frames.get(frame["view_id"]) for frame in ready["frames"])):
                            raise ValueError("Final capture disagrees with published camera receipts")
                else:
                    cleaned, artifacts = await asyncio.to_thread(self.artifacts.collect, result)
                timings.update(backend_timings)
                timings["total_seconds"] = timings["gateway_queue_seconds"] + time.perf_counter() - started
                async with self.changed:
                    if record.get("cancel_requested"):
                        self.release_artifacts(record)
                        self._update(record, state="INTERRUPTED", finished_at=time.time(),
                                     failure={"code": "CANCELLED", "message": "Cancelled by client"})
                    else:
                        final_counts = {"frames_done": len(cleaned["frames"])} if record.get("published_frame_count") else {}
                        self._update(record, state="SUCCEEDED", result=cleaned, artifacts=artifacts, timings=timings,
                                     finished_at=time.time(), **final_counts)
                    self.changed.notify_all()
            except asyncio.CancelledError:
                raise
            except Exception as error:
                code = (
                    error.code
                    if isinstance(error, ServiceError)
                    else (
                        grpc.StatusCode.INVALID_ARGUMENT
                        if isinstance(error, (ValueError, TypeError))
                        else grpc.StatusCode.INTERNAL
                    )
                )
                message = (
                    str(error)
                    if isinstance(error, ServiceError)
                    else "Simulator operation failed; inspect gateway logs"
                )
                LOGGER.exception("Simulator task %s failed", identity)
                async with self.changed:
                    self._update(record, state="FAILED", failure={"code": code.name, "message": message},
                                 finished_at=time.time())
                    self.changed.notify_all()
            finally:
                self.tasks.pop(identity, None)
                self.queue.task_done()

    def release_artifacts(self, record):
        """Release only this gateway job's private download directory."""
        if record.get("released"):
            return True, 0
        identity = record["job_id"]
        if self.downloads.get(identity):
            return False, 0
        directory = self.settings.state_root / "downloads" / identity
        if directory.exists():
            shutil.rmtree(directory)
        size = sum(item["size_bytes"] for item in record.get("artifacts", []))
        self._update(record, released=True)
        return True, size

    async def _expire_artifacts(self):
        while True:
            cutoff = time.time() - self.settings.retention_seconds
            for record in list(self.records.values()):
                if ((record.get("unified") or record.get("snapshot_artifacts"))
                        and not record.get("released") and record["state"] in TERMINAL
                        and record.get("finished_at", record["created_at_unix"]) <= cutoff):
                    try:
                        self.release_artifacts(record)
                    except OSError:
                        LOGGER.exception("Could not expire artifacts for job %s", record["job_id"])
            await asyncio.sleep(min(self.settings.retention_seconds, 60))
