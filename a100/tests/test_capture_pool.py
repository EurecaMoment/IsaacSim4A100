"""Exercise FIFO snapshot isolation, bounded admission and durable worker failure."""
import json
import os
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from a100sim.scenes.capture_pool import CapturePool
from a100sim.scenes.service import SceneQueue
from a100sim.service_queue import persist


class CapturePoolTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.identity = "a" * 32
        self.home = root / "sessions" / self.identity
        self.home.mkdir(parents=True)
        self.update(1)
        self.state = SceneQueue(root / "jobs", 2)
        self.state.sessions = SimpleNamespace(root=self.home.parent)
        with patch("a100sim.scenes.capture_pool.resource_budget", return_value=(1, 2)):
            self.state.captures = CapturePool(self.state)
        self.state.ready = True
        self.addCleanup(self.state.captures.executor.shutdown)

    def update(self, tick):
        (self.home / "stage.usdc").write_text(str(tick))
        persist(self.home / "session.json", {"session_id": self.identity, "state": "open",
                                            "physics_tick": tick, "observation": {"bodies": []}})

    def capture(self):
        item = self.state.submit({"operation": "scene.capture", "session_id": self.identity})
        self.state.run_one(self.state.jobs.get())
        return item["id"]

    def test_fifo_capture_and_pending_limit(self):
        started, release = threading.Event(), threading.Event()

        def render(snapshot, directory, threads):
            started.set()
            if not release.wait(5):
                raise TimeoutError("test capture timed out")
            meta = json.loads((directory / "capture-session.json").read_text())
            self.assertEqual(int(snapshot.read_text()), meta["physics_tick"])
            return {"tick": meta["physics_tick"]}

        with patch("a100sim.scenes.capture_pool.render_snapshot", side_effect=render):
            first = self.capture()
            self.assertTrue(started.wait(2))
            self.update(2)
            second = self.capture()
            self.update(3)
            third = self.capture()
            try:
                self.assertEqual(self.state.status(second)["state"], "queued")
                self.assertEqual(self.state.health()["queue_depth"], 2)
                with self.assertRaises(queue.Full):
                    self.state.submit({"operation": "scene.inspect"})
            finally:
                release.set()
            self.state.jobs.join()
        self.assertEqual([self.state.status(i)["result"]["tick"] for i in (first, second, third)], [1, 2, 3])
        self.assertEqual(self.state.health()["active_jobs"], [])
        self.assertFalse(list(self.home.glob(".capture-*")))

    def configure_llvm_pool(self, peak="32"):
        self.state.jobs.maxsize = 64
        with patch("a100sim.scenes.capture_pool.resource_budget", return_value=(16, 8)), patch.dict(
            os.environ, {"A100SIM_RENDER_VARIANT": "llvm_ad_rgb"}
        ):
            if peak is None:
                os.environ.pop("A100SIM_CAPTURE_BURST_THREADS", None)
            else:
                os.environ["A100SIM_CAPTURE_BURST_THREADS"] = peak
            self.state.captures = CapturePool(self.state)
        self.addCleanup(self.state.captures.executor.shutdown)
        return self.state.captures

    def test_large_batch_only_borrows_idle_threads_and_all_late_jobs_fit(self):
        pool = self.configure_llvm_pool(peak=None)
        self.assertEqual(pool.allocate("batch", camera_count=16), 96)
        ordinary = [pool.allocate(str(i), camera_count=16) for i in range(15)]
        self.assertEqual(ordinary, [4] + [2] * 14)
        self.assertEqual(sum(pool.allocations.values()), 128)
        self.assertEqual(self.state.health()["capture_min_threads"], 2)
        pool.allocations.clear()
        self.assertEqual(pool.allocate("small", camera_count=15), 32)
        pool.allocations.clear()
        pool.pending.add("waiting")
        self.assertEqual(pool.allocate("under-load", camera_count=16), 32)

    def test_explicit_peak_also_limits_large_batches(self):
        pool = self.configure_llvm_pool(peak="24")
        self.assertEqual(pool.allocate("batch", camera_count=16), 24)
        self.assertEqual(self.state.health()["capture_peak_threads"], 24)

    def test_complete_waiting_batch_shares_budget_equally(self):
        pool = self.configure_llvm_pool()
        pool.pending.update(range(16))
        for job_id in range(16):
            pool.pending.remove(job_id)
            self.assertEqual(pool.allocate(job_id), 8)
        self.assertEqual(sum(pool.allocations.values()), 128)

    def test_late_arrivals_start_once_and_release_all_allocations(self):
        pool = self.configure_llvm_pool()
        started, release = queue.Queue(), threading.Event()

        def render(snapshot, directory, threads):
            started.put((directory.name, threads))
            if not release.wait(15):
                raise TimeoutError("test capture timed out")
            return {"threads": threads}

        with patch("a100sim.scenes.capture_pool.render_snapshot", side_effect=render) as worker:
            jobs, assignments = [], []
            try:
                for _ in range(16):
                    job = self.capture()
                    reported_id, count = started.get(timeout=3)
                    self.assertEqual(reported_id, job)
                    jobs.append(job)
                    assignments.append(count)
                self.assertEqual(assignments, [32, 12] + [6] * 14)
                self.assertEqual(self.state.health()["capture_allocated_threads"], 128)
                self.assertEqual(self.state.health()["capture_running"], 16)
            finally:
                release.set()
            self.state.jobs.join()
            self.assertEqual(worker.call_count, len(set(jobs)))
            self.assertEqual([self.state.status(j)["capture_threads"] for j in jobs], assignments)
            self.assertFalse(pool.allocations)
            next_job = self.capture()
            self.state.jobs.join()
            self.assertEqual(self.state.status(next_job)["capture_threads"], 32)

    def test_worker_failure_returns_slot_and_keeps_session(self):
        with patch("a100sim.scenes.capture_pool.render_snapshot", side_effect=ValueError("bad camera")):
            failed = self.capture()
            self.state.jobs.join()
        self.assertEqual(self.state.status(failed)["error"], "bad camera")
        self.assertEqual(self.state.health()["failed"], 1)
        self.assertFalse(self.state.captures.allocations)
        self.assertFalse(list(self.home.glob(".capture-*")))
        self.assertEqual((self.home / "stage.usdc").read_text(), "1")

    def test_frozen_view_jobs_read_the_same_immutable_stage(self):
        self.configure_llvm_pool(peak=None)
        metadata = json.loads((self.home / "session.json").read_text())
        metadata["state"] = "closed"
        persist(self.home / "session.json", metadata)
        stage = self.home / "stage.usdc"
        before = stage.stat().st_mtime_ns
        with patch("a100sim.scenes.capture_pool.render_snapshot", side_effect=[{}, ValueError("failed")]) as render:
            jobs = []
            for view_id in ("front", "rear"):
                views = [{"id": f"{view_id}-{i}", "position": [i, 1, 1], "target": [0, 0, 0]} for i in range(16)]
                job = self.state.submit({"operation": "scene.capture", "session_id": self.identity, "camera_views": views})
                self.state.run_one(self.state.jobs.get())
                self.state.jobs.join()
                jobs.append(job["id"])
        self.assertEqual([self.state.status(j)["state"] for j in jobs], ["succeeded", "failed"])
        self.assertEqual([call.args[0] for call in render.call_args_list], [stage, stage])
        self.assertEqual([call.args[2] for call in render.call_args_list], [96, 96])
        self.assertEqual(stage.stat().st_mtime_ns, before)
        self.assertEqual(set(p.name for p in self.home.iterdir()), {"session.json", "stage.usdc"})
