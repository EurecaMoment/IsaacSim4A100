"""Render fixed USD snapshots outside Kit, retaining a CUDA scene across camera jobs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import traceback
from pathlib import Path
from uuid import uuid4

from a100sim.scenes.capture_cameras import capture_camera_views, validate_capture_state
from a100sim.service_queue import integer, persist

FRAME_EVENT = b"A100SIM_CAPTURE_VIEW_READY "
JOB_DONE = b"A100SIM_CAPTURE_JOB_DONE"


def run_capture(stage, metadata, values, directory, publish=False, resident_cache=None):
    if set(values) - {"cameras", "camera_views", "size", "spp", "annotations"}:
        raise ValueError("Unsupported capture fields")
    size = integer(values.get("size", 768), "size", 64, 2048)
    spp = integer(values.get("spp", 32), "spp", 1, 1024)
    validate_capture_state(metadata, values)
    from a100sim.scenes.physics_state import validate_retained_poses
    from a100sim.usd_renderer import render_stage

    validate_retained_poses(stage, metadata["observation"]["bodies"])
    with capture_camera_views(stage, values) as (cameras, view_ids):

        def complete_frame(index, frame):
            item = {**frame, "image": str(directory / frame["image"])}
            if view_ids is not None:
                item["view_id"] = view_ids[index]
            if "annotations" in frame:
                item["annotations"] = dict(frame["annotations"])
                for key in ("arrays", "labels"):
                    item["annotations"][key] = str(directory / item["annotations"][key])
            return item

        def on_view(index, frame):
            # The renderer closes RGB, arrays, labels and previews before calling this hook.
            event = {
                "session_id": metadata["session_id"],
                "physics_tick": metadata["physics_tick"],
                "frame": complete_frame(index, frame),
            }
            print("\n" + FRAME_EVENT.decode() + json.dumps(event, allow_nan=False), flush=True)

        rendered = render_stage(
            stage,
            cameras[0],
            "mesh",
            directory,
            size=size,
            spp=spp,
            annotations=values.get("annotations", True),
            cameras=cameras,
            individual_views=True,
            resident_cache=resident_cache,
            on_view=on_view if publish and view_ids is not None and values.get("annotations", True) else None,
        )
    frames = [complete_frame(index, frame) for index, frame in enumerate(rendered["frames"])]
    return {
        "frames": frames,
        **{
            key: rendered[key]
            for key in (
                "geometry_builds",
                "render_launches",
                "camera_parallelism",
                "setup_seconds",
                "render_seconds",
                "annotation_seconds",
                "geometry_cache_hit",
                "geometry_cache_id",
                "render_groups",
                "setup_timing",
            )
            if key in rendered
        },
        "physics_tick": metadata["physics_tick"],
        "cpu_fallback": any(frame.get("cpu_fallback", False) for frame in frames),
    }


def worker_env(threads):
    env = os.environ.copy()
    root = Path(env["A100SIM_ROOT"]) / "packages" / "isaacsim"
    (usd,) = (root / "extscache").glob("omni.usd.libs-*")
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        map(str, (usd / "bin", root / "kit", root / "kit/kernel/plugins", env.get("LD_LIBRARY_PATH", "")))
    )
    env["PYTHONPATH"] = str(usd) + os.pathsep + env.get("PYTHONPATH", "")
    env.update(
        PXR_WORK_THREAD_LIMIT=str(threads),
        TBB_NUM_THREADS=str(threads),
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    return env


def render_snapshot(snapshot, directory, threads, on_view=None):
    """Use exec, never fork a copy of a running Kit/CUDA context."""
    with (directory / "capture-worker.log").open("wb") as log:
        command = [sys.executable, "-m", "a100sim.scenes.capture_worker", str(snapshot), str(directory), str(threads)]
        if on_view is None:
            proc = subprocess.run(command, env=worker_env(threads), stdout=log, stderr=subprocess.STDOUT, check=False)
        else:
            with subprocess.Popen(
                command, env=worker_env(threads), stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            ) as proc:
                for line in proc.stdout:
                    if line.startswith(FRAME_EVENT):
                        on_view(json.loads(line[len(FRAME_EVENT) :]))
                    else:
                        log.write(line)
                        log.flush()
    receipt = directory / "capture-result.json"
    if not receipt.exists():
        raise RuntimeError(f"Capture worker exited {proc.returncode}; see {directory / 'capture-worker.log'}")
    result = json.loads(receipt.read_text())
    if proc.returncode or "error" in result:
        raise ValueError(result.get("error", f"Capture worker exited {proc.returncode}"))
    return result


def execute_job(stage, directory, resident_cache=None):
    metadata = json.loads((directory / "capture-session.json").read_text())
    request = json.loads((directory / "request.json").read_text())
    values = {k: v for k, v in request.items() if k not in ("session_id", "operation")}
    return {
        "session_id": metadata["session_id"],
        **run_capture(stage, metadata, values, directory, True, resident_cache),
    }


def open_snapshot(snapshot, threads):
    import drjit as dr
    from pxr import Usd

    dr.set_thread_count(int(threads))
    stage = Usd.Stage.Open(str(snapshot))
    if not stage:
        raise ValueError("The retained stage could not be opened")
    return stage


def serve_snapshot(snapshot, threads):
    stage = open_snapshot(snapshot, threads)
    scene_id, cache = uuid4().hex, {}
    for line in sys.stdin:
        directory = Path(json.loads(line))
        try:
            result = execute_job(stage, directory, cache)
            result.update(resident_scene_id=scene_id, resident_worker_pid=os.getpid())
        except Exception as exc:
            traceback.print_exc()
            result = {"error": str(exc)}
        persist(directory / "capture-result.json", result)
        print("\n" + JOB_DONE.decode(), flush=True)
    return 0


def main():
    if sys.argv[1] == "--resident":
        return serve_snapshot(Path(sys.argv[2]), sys.argv[3])
    snapshot, directory = map(Path, sys.argv[1:3])
    try:
        result = execute_job(open_snapshot(snapshot, sys.argv[3]), directory)
    except Exception as exc:
        traceback.print_exc()
        persist(directory / "capture-result.json", {"error": str(exc)})
        return 1
    persist(directory / "capture-result.json", result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
