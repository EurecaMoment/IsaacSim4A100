"""A CUDA process owns one immutable USD stage and its compiled geometry."""

import json
import os
import subprocess
import sys
import traceback
from pathlib import Path
from uuid import uuid4

from .capture_worker import open_snapshot, worker_env

REPLY = b"A100SIM_GPU_RESULT "


class GpuProcess:
    def __init__(self, gpu, snapshot, threads):
        self.gpu = gpu
        env = worker_env(threads)
        env.update(CUDA_VISIBLE_DEVICES=gpu, A100SIM_RENDER_VARIANT="cuda_ad_rgb", CUDA_DEVICE_ORDER="PCI_BUS_ID")
        self.process = subprocess.Popen(
            [sys.executable, "-u", "-m", __name__, str(snapshot), str(threads)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
        )

    def call(self, command, log):
        proc = self.process
        proc.stdin.write((json.dumps(command, allow_nan=False) + "\n").encode())
        proc.stdin.flush()
        with log.open("ab") as stream:
            for line in proc.stdout:
                if line.startswith(REPLY):
                    reply = json.loads(line[len(REPLY) :])
                    if "error" in reply:
                        raise RuntimeError(f"GPU {self.gpu}: {reply['error']}; see {log}")
                    return reply
                stream.write(line)
                stream.flush()
        raise RuntimeError(f"GPU {self.gpu} worker exited {proc.wait()}; see {log}")

    def close(self):
        try:
            try:
                self.process.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        finally:
            self.process.stdout.close()


def expose(stage, cache, task, metadata):
    from a100sim.scenes.capture_cameras import capture_camera_views
    from a100sim.usd_renderer import render_matched_view, render_stage

    directory = Path(task["directory"])
    prefix = directory / f"view_{task['index']}"
    with capture_camera_views(stage, {"camera_views": [task["view"]]}) as (paths, _):
        if task["strategy"] == "view_parallel":
            dest = prefix.with_suffix(".png")
            if task["spp"] >= 4:
                result = render_matched_view(
                    stage,
                    paths[0],
                    output=dest,
                    size=task["size"],
                    spp=task["spp"],
                    annotations=task["annotations"],
                    resident_cache=cache,
                )
            else:
                result = render_stage(
                    stage,
                    paths[0],
                    "mesh",
                    dest,
                    size=task["size"],
                    spp=task["spp"],
                    annotations=task["annotations"],
                    resident_cache=cache,
                    seed=42,
                )
            result["image"] = str(dest)
        else:
            from a100sim.usd_renderer import render_sample_shard

            result = render_sample_shard(
                stage,
                paths[0],
                size=task["size"],
                total_spp=task["spp"],
                shard_index=task["rank"],
                shard_count=4,
                output=task["linear_path"],
                seed=42,
                resident_cache=cache,
                annotation_prefix=prefix if task["annotations"] and task["rank"] == 0 else None,
            )
    if result["render_backend"] != "cuda_ad_rgb" or result["cpu_fallback"]:
        raise RuntimeError("Four-GPU capture requires CUDA path tracing")
    result.pop("usd_sources", None)
    return {**result, **metadata, "view_id": task["view"]["id"]}


def main():
    from a100sim.scenes.physics_state import validate_retained_poses

    stage = open_snapshot(sys.argv[1], int(sys.argv[2]))
    identity = dict(
        gpu=os.environ["CUDA_VISIBLE_DEVICES"], resident_worker_pid=os.getpid(), resident_scene_id=uuid4().hex
    )
    cache = {}
    validated_directory = None
    for line in sys.stdin:
        try:
            task = json.loads(line)
            if task["operation"] == "merge":
                from a100sim.sample_shards import merge_sample_shards

                result = merge_sample_shards(task["shards"], task["output"], total_spp=task["spp"])
            else:
                if validated_directory != task["directory"]:
                    session = Path(task["directory"]) / "capture-session.json"
                    metadata = json.loads(session.read_bytes())
                    validate_retained_poses(stage, metadata["observation"]["bodies"])
                    validated_directory = task["directory"]
                result = expose(stage, cache, task, identity)
        except Exception as exc:
            traceback.print_exc()
            result = {"error": str(exc)}
        print("\n" + REPLY.decode() + json.dumps(result, allow_nan=False), flush=True)


if __name__ == "__main__":
    main()
