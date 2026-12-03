"""Serve versioned previews of retained USD scenes using the COREX camera."""

import argparse
from io import BytesIO
from pathlib import Path

from pxr import Usd

from a100sim.scenes.preview_service import PreviewServer
from tianshu.camera import CameraScene


class PreviewEngine:
    def prepare(self, path, *, size):
        stage = Usd.Stage.Open(str(path))
        if not stage:
            raise ValueError(f"Could not open retained scene {path}")
        return CameraScene(stage)

    def render(self, scene, camera, *, size, spp, yaw_degrees):
        stream = BytesIO()
        scene.render(camera, stream, size, spp, 42, False, yaw_degrees=yaw_degrees)
        return stream.getvalue()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sessions", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    with PreviewServer(("127.0.0.1", args.port), PreviewEngine(), args.sessions, 32, 8) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
