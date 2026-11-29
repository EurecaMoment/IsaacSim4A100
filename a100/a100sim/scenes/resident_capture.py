"""Own the single CUDA capture process and its most recently used immutable snapshot."""

from __future__ import annotations

import json
import subprocess
import sys

from a100sim.scenes.capture_worker import FRAME_EVENT, JOB_DONE, worker_env


class ResidentCapture:
    """All calls are serialized by the CUDA capture pool's single executor slot."""

    def __init__(self):
        self.process = None
        self.key = None

    def close(self):
        proc, self.process, self.key = self.process, None, None
        if proc is None:
            return
        try:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass  # A crashed child has already closed its end.
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        finally:
            proc.stdout.close()

    def render(self, snapshot, directory, threads, on_view=None):
        stat = snapshot.stat()
        meta = json.loads((directory / "capture-session.json").read_bytes())
        key = (
            snapshot,
            stat.st_dev,
            stat.st_ino,
            stat.st_mtime_ns,
            stat.st_size,
            meta["session_id"],
            meta["physics_tick"],
        )
        if key != self.key or self.process is None or self.process.poll() is not None:
            self.close()
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    "-m",
                    "a100sim.scenes.capture_worker",
                    "--resident",
                    str(snapshot),
                    str(threads),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                env=worker_env(threads),
            )
            self.key = key
        proc = self.process
        try:
            proc.stdin.write((json.dumps(str(directory)) + "\n").encode())
            proc.stdin.flush()
            with (directory / "capture-worker.log").open("wb") as log:
                for line in proc.stdout:
                    if line.rstrip() == JOB_DONE:
                        break
                    if line.startswith(FRAME_EVENT) and on_view is not None:
                        on_view(json.loads(line[len(FRAME_EVENT) :]))
                    else:
                        log.write(line)
                        log.flush()
                else:
                    raise RuntimeError(
                        f"CUDA capture process exited {proc.wait()}; see {directory / 'capture-worker.log'}"
                    )
            result = json.loads((directory / "capture-result.json").read_bytes())
            if "error" in result:
                raise ValueError(result["error"])
            return result
        except BaseException:
            self.close()
            raise
