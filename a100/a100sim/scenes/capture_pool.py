"""Bounded render admission, snapshot ownership, and durable capture receipts."""

from __future__ import annotations

import json
import os
import re
import shutil
import time
from functools import partial
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from a100sim.scenes.capture_cameras import validate_capture_state
from a100sim.scenes.capture_worker import render_snapshot
from a100sim.scenes.resident_capture import ResidentCapture
from a100sim.service_queue import persist


def resource_budget():
    cpus = len(os.sched_getaffinity(0))
    reserved = min(8, cpus // 4)
    threads = min(max(1, cpus - reserved), max(1, int(os.getenv("A100SIM_CAPTURE_THREADS", "8"))))
    available = (
        int(
            next(
                line.split()[1]
                for line in Path("/proc/meminfo").read_text().splitlines()
                if line.startswith("MemAvailable:")
            )
        )
        * 1024
    )
    # Allow 16 GiB per process for mesh expansion, textures and frame buffers.
    # Keep at least one fourth of available memory for Kit and other processes.
    workers = min(
        16,
        max(1, int(os.getenv("A100SIM_CAPTURE_WORKERS", "16"))),
        max(1, (cpus - reserved) // threads),
        max(1, int(0.75 * available) // (16 << 30)),
    )
    if os.getenv("A100SIM_RENDER_VARIANT", "scalar_rgb") == "cuda_ad_rgb":
        workers = 1  # All children inherit this Kit service's single visible GPU.
    return workers, threads


class CapturePool:
    def __init__(self, state):
        self.state = state
        self.workers, self.threads = resource_budget()
        self.thread_budget = self.workers * self.threads
        peak = (
            int(os.getenv("A100SIM_CAPTURE_BURST_THREADS", "32"))
            if os.getenv("A100SIM_RENDER_VARIANT") == "llvm_ad_rgb"
            else self.threads
        )
        self.peak_threads = min(max(self.threads, peak), self.thread_budget - self.workers + 1)
        self.min_threads = (
            (self.thread_budget - self.peak_threads) // (self.workers - 1) if self.workers > 1 else self.threads
        )
        self.batch_peak_threads = self.peak_threads
        if os.getenv("A100SIM_RENDER_VARIANT") == "llvm_ad_rgb" and "A100SIM_CAPTURE_BURST_THREADS" not in os.environ:
            reserve = (self.workers - 1) * min(self.threads, 2)
            idle_batch = min(96, self.thread_budget * 3 // 4, self.thread_budget - reserve)
            self.batch_peak_threads = max(self.peak_threads, idle_batch)
        self.batch_min_threads = (
            (self.thread_budget - self.batch_peak_threads) // (self.workers - 1) if self.workers > 1 else self.threads
        )
        self.allocations = {}
        self.executor = ThreadPoolExecutor(max_workers=self.workers, thread_name_prefix="capture-supervisor")
        self.resident = None
        self.multi_gpu = False
        if os.getenv("A100SIM_RENDER_VARIANT") == "cuda_ad_rgb":
            devices = os.environ.get("A100SIM_CAPTURE_DEVICE_UUIDS")
            if devices:
                from a100sim.scenes.multi_gpu import MultiGpuCapture

                self.resident = MultiGpuCapture(devices.split(","))
                self.multi_gpu = True
            else:
                self.resident = ResidentCapture()
        self.pending = set()
        self.running = set()

    def allocate(self, job_id, camera_count=0):
        """Assign a fixed Dr.Jit pool for this snapshot, under the queue lock."""
        free = self.thread_budget - sum(self.allocations.values())
        unused_slots = self.workers - len(self.allocations) - 1
        # Keep even a late arrival runnable. When a batch is already waiting,
        # divide the free threads across its unstarted captures.
        waiting = min(unused_slots + 1, len(self.pending) + 1)
        share = free // waiting
        if camera_count >= 16 and not self.allocations and not self.pending and self.state.jobs.empty():
            threads = self.batch_peak_threads
        else:
            reserve = min(self.min_threads, free // (unused_slots + 1))
            threads = min(self.peak_threads, share, free - unused_slots * reserve)
        self.allocations[job_id] = threads
        return threads

    def dispatch(self, job_id, payload):
        state = self.state
        directory = state.output / job_id
        temporary_snapshot = None
        try:
            identity = payload.get("session_id")
            if not isinstance(identity, str) or not re.fullmatch(r"[a-f0-9]{32}", identity):
                raise ValueError("A retained session_id is required")
            home = state.sessions.root / identity
            frozen = "camera_views" in payload
            strategy = payload.get("gpu_strategy")
            if strategy is not None and (strategy not in ("view_parallel", "sample_parallel")
                                         or not self.multi_gpu or not frozen):
                raise ValueError("gpu_strategy requires a four-GPU worker and retained camera_views")
            if not frozen:
                temporary_snapshot = home / f".capture-{job_id}.usdc"
            snapshot = temporary_snapshot or home / "stage.usdc"
            metadata_path = directory / "capture-session.json"
            if frozen or not (snapshot.is_file() and metadata_path.is_file()):
                metadata = json.loads((home / "session.json").read_text())
                validate_capture_state(metadata, payload)
                # Only the Kit owner writes stages. Copy between mutations since
                # USD can overwrite an inode. Preserve the asset resolver anchor.
                # On an explicitly resumed job the existing pair pins its revision.
                if temporary_snapshot is not None:
                    shutil.copyfile(home / "stage.usdc", temporary_snapshot)
                persist(metadata_path, metadata)
            with state.lock:
                self.pending.add(job_id)
            cameras = payload.get("camera_views", payload.get("cameras"))
            camera_count = len(cameras) if isinstance(cameras, list) else 0
            progressive = "camera_views" in payload and payload.get("annotations", True)
            self.executor.submit(self.run, job_id, snapshot, temporary_snapshot, camera_count, progressive, strategy)
        except Exception as exc:
            self.finish(job_id, temporary_snapshot, None, exc)

    def run(self, job_id, snapshot, temporary_snapshot, camera_count, progressive=False, strategy=None):
        state = self.state
        result, error = None, None
        try:
            with state.lock:
                self.pending.discard(job_id)
                self.running.add(job_id)
                threads = self.allocate(job_id, camera_count)
                record = state.status(job_id)
                now = time.time()
                record.update(
                    state="running", started_at=now, queue_seconds=now - record["queued_at"], capture_threads=threads
                )
                persist(state.output / job_id / "job.json", record)
            directory = state.output / job_id
            render = render_snapshot
            if self.resident is not None:
                if temporary_snapshot is None:
                    render = self.resident.render
                    if strategy is not None:
                        render = partial(render, strategy=strategy)
                else:
                    # Leave VRAM available for the separate mutable snapshot worker.
                    self.resident.close()
            if progressive:

                def publish(event):
                    with state.changed:
                        record = state.status(job_id)
                        ready = record.setdefault(
                            "ready_capture",
                            {"session_id": event["session_id"], "physics_tick": event["physics_tick"], "frames": []},
                        )
                        ready["frames"].append(event["frame"])
                        persist(directory / "job.json", record)
                        state.changed.notify_all()

                result = render(snapshot, directory, threads, publish)
            else:
                result = render(snapshot, directory, threads)
        except Exception as exc:
            error = exc
        finally:
            self.finish(job_id, temporary_snapshot, result, error)

    def finish(self, job_id, snapshot, result, error):
        state = self.state
        try:
            if snapshot is not None:
                snapshot.unlink(missing_ok=True)
        finally:
            with state.changed:
                self.allocations.pop(job_id, None)
                now = time.time()
                record = state.status(job_id)
                if error is None:
                    record.pop("ready_capture", None)
                    record.update(state="succeeded", result=result)
                    state.completed += 1
                else:
                    record.update(state="failed", error=str(error)[:1000])
                    state.failed += 1
                record.update(finished_at=now, execution_seconds=now - record.get("started_at", now))
                persist(state.output / job_id / "job.json", record)
                self.pending.discard(job_id)
                self.running.discard(job_id)
                state.changed.notify_all()
                state.jobs.task_done()
