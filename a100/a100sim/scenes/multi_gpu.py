"""Four resident CUDA workers serve fresh camera jobs on a single frozen stage."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from queue import Queue
from tempfile import TemporaryDirectory
from threading import Lock

from a100sim.service_queue import integer, persist

from .capture_cameras import _view_definitions, validate_capture_state
from .multi_gpu_worker import GpuProcess


def _gpu_ids(values):
    if isinstance(values, str):
        values = values.split(",")
    ids = tuple(str(value).strip() for value in values)
    if len(ids) != 4 or len({gpu.lower() for gpu in ids}) != 4:
        raise ValueError("Four distinct CUDA devices are required")
    if not (
        all(re.fullmatch(r"0|[1-9][0-9]*", gpu) for gpu in ids)
        or all(re.fullmatch(r"GPU-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", gpu) for gpu in ids)
    ):
        raise ValueError("Use four device indices or four full GPU UUIDs")
    return ids


def _shard_info(row):
    return {
        **{
            key: row[key]
            for key in (
                "gpu",
                "resident_worker_pid",
                "resident_scene_id",
                "geometry_cache_id",
                "geometry_builds",
                "geometry_cache_hit",
                "render_seconds",
            )
        },
        "sample_start": row.get("sample_begin", 0),
        "sample_count": row["spp"],
        "seed": row.get("seed", 42),
    }


def _view_groups(workers, executor, tasks, ready):
    # Keep one exposure per device in flight and release each complete view immediately.
    def submit(index):
        rank = index % len(workers)
        task = tasks[index]
        future = executor.submit(workers[rank].call, task, _log(task, rank))
        pending[future] = index
        future.add_done_callback(finished.put)

    pending, finished = {}, Queue()
    for i in range(min(len(tasks), len(workers))):
        submit(i)
    while pending:
        future = finished.get()
        index = pending.pop(future)
        frame = future.result()
        exposures = frame.pop("_exposures", None)
        shards = [_shard_info({**frame, **part}) for part in exposures] if exposures else [_shard_info(frame)]
        if index + len(workers) < len(tasks):
            submit(index + len(workers))
        ready(
            {
                **frame,
                "gpu_shards": shards,
                "fusion": "sample_weighted_linear_rgb" if exposures else "single_exposure",
                "annotation_gpu": frame["gpu"] if tasks[index]["annotations"] else None,
            }
        )


def _log(task, rank):
    return Path(task["directory"]) / f"capture-gpu-{rank}.log"


def _sample_groups(workers, executor, tasks, ready):
    local_state = os.environ.get("A100SIM_LOCAL_STATE") or None
    for task in tasks:
        # Primary rays must use the same resident BVH as this camera's full-view exposure.
        owner = task["index"] % len(workers)
        with TemporaryDirectory(prefix="a100sim-linear-", dir=local_state) as scratch:
            pending = []
            for shard in range(len(workers)):
                device = (owner + shard) % len(workers)
                pending.append(
                    executor.submit(
                        workers[device].call,
                        {**task, "rank": shard, "linear_path": str(Path(scratch) / f"{shard}.npy")},
                        _log(task, device),
                    )
                )
            # No worker may still own a film when its private directory is removed.
            wait(pending)
            shards = [future.result() for future in pending]
            output = Path(task["directory"]) / f"view_{task['index']}.png"
            frame = workers[owner].call(
                {"operation": "merge", "shards": shards, "output": str(output), "spp": task["spp"]}, _log(task, owner)
            )
            ready(
                {
                    **frame,
                    "view_id": task["view"]["id"],
                    "gpu_shards": [_shard_info(s) for s in shards],
                    "annotation_gpu": shards[0]["gpu"] if task["annotations"] else None,
                    "fusion": "sample_weighted_linear_rgb",
                }
            )


class MultiGpuCapture:
    """Own four single-device subprocesses, serialized across capture jobs."""

    def __init__(self, gpus, threads=None):
        self.gpus = _gpu_ids(gpus)
        self.threads = threads
        self.workers = []
        self.key = None
        self.lock = Lock()

    def _stop(self):
        workers, self.workers, self.key = self.workers, [], None
        for worker in workers:
            worker.close()

    def close(self):
        with self.lock:
            self._stop()

    def render(self, snapshot, directory, threads=None, on_view=None, *, strategy=None):
        directory = Path(directory).resolve()
        with self.lock:
            try:
                return self._render(Path(snapshot).resolve(), directory, threads, on_view, strategy)
            except Exception as exc:
                persist(directory / "capture-result.json", {"error": str(exc)})
                raise

    def _render(self, snapshot, directory, threads, on_view, strategy):
        request = json.loads((directory / "request.json").read_bytes())
        metadata = json.loads((directory / "capture-session.json").read_bytes())
        if request.keys() - {"operation", "session_id", "camera_views", "size", "spp", "annotations", "gpu_strategy"}:
            raise ValueError("Unsupported four-GPU capture fields")
        if "camera_views" not in request or request.get("session_id") != metadata["session_id"]:
            raise ValueError("Four-GPU capture requires camera_views from the retained session")
        validate_capture_state(metadata, request)
        if strategy is not None and strategy != request.get("gpu_strategy", strategy):
            raise ValueError("Conflicting four-GPU capture strategies")
        strategy = strategy if strategy is not None else request.get("gpu_strategy", "view_parallel")
        if strategy not in ("view_parallel", "sample_parallel"):
            raise ValueError("Unknown four-GPU capture strategy")
        _view_definitions(request["camera_views"])
        size = integer(request.get("size", 768), "size", 64, 2048)
        spp = integer(request.get("spp", 32), "spp", 4 if strategy == "sample_parallel" else 1, 1024)
        annotations = request.get("annotations", True)
        if not isinstance(annotations, bool):
            raise ValueError("annotations must be a boolean")
        threads = integer(threads if threads is not None else (self.threads or 1), "threads", 1, 1024)
        stat = snapshot.stat()
        key = (
            snapshot,
            stat.st_dev,
            stat.st_ino,
            stat.st_size,
            stat.st_mtime_ns,
            metadata["session_id"],
            metadata["physics_tick"],
            threads,
        )
        frames, gpu_workers = {}, {}
        destinations = {view["id"]: directory / f"view_{i}" for i, view in enumerate(request["camera_views"])}

        def ready(frame):
            prefix = destinations[frame["view_id"]]
            if frame.get("image") != str(prefix.with_suffix(".png")):
                raise ValueError("Incomplete or misplaced four-GPU RGB output")
            if annotations:
                labels = frame.get("annotations", {})
                if (
                    labels.get("arrays") != str(prefix) + "-annotations.npz"
                    or labels.get("labels") != str(prefix) + "-labels.json"
                ):
                    raise ValueError("Incomplete or misplaced primary annotations from the owning GPU")
            frame.update(session_id=metadata["session_id"], physics_tick=metadata["physics_tick"])
            for shard in frame["gpu_shards"]:
                gpu = shard["gpu"]
                if gpu not in gpu_workers:
                    gpu_workers[gpu] = {
                        k: shard[k] for k in ("gpu", "resident_worker_pid", "resident_scene_id", "geometry_cache_id")
                    }
                    gpu_workers[gpu]["geometry_builds"] = 0
                gpu_workers[gpu]["geometry_builds"] += shard["geometry_builds"]
            frames[frame["view_id"]] = frame
            if on_view and annotations:
                on_view(
                    {"session_id": metadata["session_id"], "physics_tick": metadata["physics_tick"], "frame": frame}
                )

        tasks = [
            {
                "operation": "render",
                "directory": str(directory),
                "index": i,
                "view": view,
                "size": size,
                "spp": spp,
                "annotations": annotations,
                "strategy": strategy,
            }
            for i, view in enumerate(request["camera_views"])
        ]
        try:
            if self.key != key or any(w.process.poll() is not None for w in self.workers):
                self._stop()
                for gpu in self.gpus:
                    self.workers.append(GpuProcess(gpu, snapshot, threads))
                self.key = key
            with ThreadPoolExecutor(max_workers=4, thread_name_prefix="cuda-capture") as executor:
                dispatch = _view_groups if strategy == "view_parallel" else _sample_groups
                dispatch(self.workers, executor, tasks, ready)
        except BaseException:
            self._stop()
            raise
        result = {
            "session_id": metadata["session_id"],
            "physics_tick": metadata["physics_tick"],
            "frames": [frames[view["id"]] for view in request["camera_views"]],
            "cpu_fallback": False,
            "strategy": strategy,
            "gpu_workers": [gpu_workers[g] for g in self.gpus if g in gpu_workers],
            "geometry_builds": sum(g["geometry_builds"] for g in gpu_workers.values()),
        }
        persist(directory / "capture-result.json", result)
        return result
