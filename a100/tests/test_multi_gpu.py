import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

from a100sim.scenes import multi_gpu


class TestMultiGpuCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.local_state = self.root / "local-state"
        self.local_state.mkdir()
        self.enterContext(patch.dict(os.environ, A100SIM_LOCAL_STATE=str(self.local_state)))
        self.stage = self.root / "stage.usdc"
        self.stage.write_bytes(b"snapshot")
        self.instances = []
        self.second_view_finished = threading.Event()
        self.fail_rank = None
        self.missing_annotations = False
        self.films = []
        self.patch = patch.object(multi_gpu, "GpuProcess", self.start_worker)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.capture = multi_gpu.MultiGpuCapture("4,5,6,7")
        self.addCleanup(self.capture.close)

    def start_worker(self, gpu, snapshot, threads):
        gpu = str(gpu)
        worker = Mock(gpu=gpu)
        worker.process.poll.return_value = None
        calls = []
        def run(task, log):
            if task["operation"] == "merge":
                self.assertTrue(all(Path(row["linear_path"]).is_file() for row in task["shards"]))
                self.assertEqual(sum(row["spp"] for row in task["shards"]), task["spp"])
                owner = task["shards"][0]
                self.assertEqual(gpu, owner["gpu"])
                self.assertEqual(log.name, f"capture-gpu-{int(gpu) - 4}.log")
                self.assertTrue(all("annotations" not in shard for shard in task["shards"][1:]))
                return {"image": task["output"], "spp": task["spp"], "annotations": task["shards"][0].get("annotations", {})}
            if gpu == self.fail_rank:
                raise ValueError("shard failed")
            row = {"gpu": gpu, "geometry_cache_hit": bool(calls), "geometry_builds": int(not calls),
                   "resident_worker_pid": int(gpu), "resident_scene_id": "s" + gpu, "geometry_cache_id": "g" + gpu,
                   "spp": task["spp"], "render_seconds": 0.001, "view_id": task["view"]["id"]}
            calls.append(task["index"])
            prefix = str(Path(task["directory"]) / f"view_{task['index']}")
            if task["annotations"] and task.get("rank", 0) == 0 and not self.missing_annotations:
                row["annotations"] = {"labels": prefix + "-labels.json", "arrays": prefix + "-annotations.npz"}
            if task["strategy"] == "view_parallel":
                row["image"] = prefix + ".png"
                if task["spp"] >= 4:
                    row["_exposures"] = [
                        {"spp": 64, "sample_begin": rank * 64, "seed": rank + 42, "render_seconds": 0.001,
                         "geometry_builds": int(rank == 0) * row["geometry_builds"],
                         "geometry_cache_hit": rank != 0 or row["geometry_cache_hit"]} for rank in range(4)]
                if task["index"] == 0:
                    self.assertTrue(self.second_view_finished.wait(timeout=2))
            else:
                rank = task["rank"]
                path = Path(task["linear_path"])
                path.write_bytes(b"film")
                self.films.append(path)
                row.update(spp=64, sample_begin=rank * 64, seed=rank + 42, linear_path=str(path))
            return row
        worker.call.side_effect = run
        self.instances.append(worker)
        return worker

    def job(self, name, strategy, count=8):
        directory = self.root / name
        directory.mkdir()
        views = [{"id": f"v{i}", "position": [i, -2, 1], "target": [0, 0, 0]} for i in range(count)]
        session = {"state": "closed", "session_id": "s", "physics_tick": 180, "observation": {"bodies": []}}
        request = {"session_id": "s", "camera_views": views, "spp": 256, "gpu_strategy": strategy}
        (directory / "capture-session.json").write_text(json.dumps(session))
        (directory / "request.json").write_text(json.dumps(request))
        return directory

    def test_early_view_progress_and_both_strategies_on_same_resident_workers(self):
        self.views = self.job("views", "view_parallel")
        progress = []
        def publish(event):
            progress.append(event)
            if event["frame"]["view_id"] == "v1":
                self.second_view_finished.set()
        result = self.capture.render(self.stage, self.views, 2, publish)
        published = [e["frame"] for e in progress]
        self.assertNotEqual(published, result["frames"])
        self.assertEqual(sorted(published, key=lambda f: f["view_id"]), result["frames"])
        self.assertTrue(all(e["physics_tick"] == 180 and e["session_id"] == "s" for e in progress))
        self.assertEqual([f["view_id"] for f in result["frames"]], [f"v{i}" for i in range(8)])
        self.assertEqual([f["annotation_gpu"] for f in result["frames"]], ["4", "5", "6", "7"] * 2)
        self.assertEqual(result["geometry_builds"], 4)
        self.assertEqual(json.loads((self.views / "capture-result.json").read_bytes()), result)
        directory = self.job("shards", "sample_parallel", 8)
        progress.clear()
        sharded = self.capture.render(self.stage, directory, 2, progress.append)
        self.assertEqual(len(self.instances), 4)
        self.assertEqual(sharded["geometry_builds"], 0)
        self.assertEqual(sharded["frames"], [event["frame"] for event in progress])
        for i, frame in enumerate(sharded["frames"]):
            full_view = result["frames"][i]
            self.assertEqual(full_view["fusion"], frame["fusion"])
            self.assertEqual([s["gpu"] for s in full_view["gpu_shards"]], [frame["annotation_gpu"]] * 4)
            for key in ("sample_start", "sample_count", "seed"):
                self.assertEqual([s[key] for s in full_view["gpu_shards"]], [s[key] for s in frame["gpu_shards"]])
            self.assertEqual(frame["annotation_gpu"], full_view["annotation_gpu"])
            self.assertEqual([s["gpu"] for s in frame["gpu_shards"]], [str(4 + (i + s) % 4) for s in range(4)])
            for field in ("gpu", "resident_worker_pid", "resident_scene_id", "geometry_cache_id"):
                self.assertEqual(frame["gpu_shards"][0][field], full_view["gpu_shards"][0][field])
            self.assertEqual(frame["image"], str(directory / f"view_{i}.png"))
            self.assertEqual(frame["fusion"], "sample_weighted_linear_rgb")
            self.assertEqual([s["sample_start"] for s in frame["gpu_shards"]], [0, 64, 128, 192])
            self.assertEqual([s["sample_count"] for s in frame["gpu_shards"]], [64] * 4)
        self.assertTrue(all(path.parent.parent == self.local_state for path in self.films))
        self.assertTrue(all(not path.exists() for path in self.films))

    def test_view_with_fewer_than_four_samples_keeps_one_exposure(self):
        directory = self.job("small", "view_parallel", 1)
        p = directory / "request.json"
        p.write_text(json.dumps({**json.loads(p.read_bytes()), "spp": 3}))
        self.second_view_finished.set()
        frame, = self.capture.render(self.stage, directory, 2)["frames"]
        self.assertEqual(frame["fusion"], "single_exposure")
        self.assertEqual([s["sample_count"] for s in frame["gpu_shards"]], [3])

    def test_linear_films_use_system_temp_when_local_state_is_unset(self):
        del os.environ["A100SIM_LOCAL_STATE"]
        directory = self.job("default-temp", "sample_parallel", 1)
        self.capture.render(self.stage, directory, 2)
        self.assertEqual(len(self.films), 4)
        self.assertTrue(all(path.resolve().parent.parent == Path(tempfile.gettempdir()).resolve() for path in self.films))
        self.assertTrue(all(not path.parent.exists() for path in self.films))

    def test_failed_shard_is_never_published(self):
        directory = self.job("failed", "sample_parallel", 1)
        self.fail_rank = "6"
        progress = []
        with self.assertRaisesRegex(ValueError, "shard failed"):
            self.capture.render(self.stage, directory, 2, progress.append)
        self.assertEqual(progress, [])
        self.assertTrue(all(w.close.called for w in self.instances))
        self.assertEqual(json.loads((directory / "capture-result.json").read_bytes()), {"error": "shard failed"})
        self.assertTrue(all(not path.exists() for path in self.films))

    def test_missing_owner_annotations_are_never_published(self):
        directory = self.job("unlabeled", "sample_parallel", 1)
        self.missing_annotations = True
        progress = []
        with self.assertRaisesRegex(ValueError, "primary annotations"):
            self.capture.render(self.stage, directory, 2, progress.append)
        self.assertEqual(progress, [])

    def test_validate_ownership_and_input_before_starting_cuda(self):
        for devices in ("4,4,6,7", "5,6,7", "4,5,6,GPU-123", "4,-1,6,7"):
            with self.assertRaises(ValueError):
                multi_gpu.MultiGpuCapture(devices)
        directory = self.job("bad", "view_parallel")
        p = directory / "request.json"
        request = json.loads(p.read_bytes())
        request["session_id"] = "unrelated"
        p.write_text(json.dumps(request))
        with self.assertRaisesRegex(ValueError, "retained session"):
            self.capture.render(self.stage, directory, 2)
        self.assertEqual(self.instances, [])


if __name__ == "__main__":
    unittest.main()
