"""Record complete legacy views before handing an existing capture to another worker."""
import argparse
import json
from pathlib import Path

from pxr import Usd
from tianshu.camera import CameraScene, path_bounces
from tianshu.capture_checkpoints import inspect_legacy_bundle, publish_view, read_view, stage_version, view_key


def checkpoint_authored_views(job, original_pci):
    job = job.resolve()
    request = json.loads((job / "request.json").read_text())
    record = json.loads((job / "job.json").read_text())
    if request.pop("operation") != "scene.capture" or record["state"] != "running" or record["id"] != job.name:
        raise ValueError("Expected the original running capture")
    session = job.parent.parent / "sessions" / request.pop("session_id")
    stage = Usd.Stage.Open(str(session / "stage.usdc"))
    metadata = json.loads((session / "session.json").read_text())
    revision = stage_version(stage)
    started = int(record["started_at"] * 1e9)
    if max(revision[2], (session / "session.json").stat().st_mtime_ns) > started:
        raise ValueError("The session changed after the capture began")
    scene = CameraScene(stage)
    size, spp = int(request["size"]), int(request["spp"])
    bounces = path_bounces()
    completed = []
    for index, camera in enumerate(request["cameras"]):
        image = job / f"view_{index}.png"
        if not image.exists():
            continue
        key = view_key(request, metadata, revision, index, bounces)
        receipt = job / f"view_{index}.receipt.json"
        if read_view(receipt, key) is None:
            annotation = inspect_legacy_bundle(image, size, request.get("annotations", True), started, scene)
            matrix, tangent, _ = scene.cameras[camera]
            frame = scene.frame_receipt(camera, image, size, spp, bounces, matrix, tangent, original_pci)
            if annotation is not None:
                frame["annotations"] = annotation
            # The legacy renderer validates PCI before writing its image. Keep that
            # origin distinct from the device used to finish the remaining views.
            frame["receipt_origin"] = "legacy view files and original worker configuration"
            publish_view(receipt, key, frame)
        completed.append(index)
    return completed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job", type=Path)
    parser.add_argument("original_pci")
    args = parser.parse_args()
    print("Complete original views:", checkpoint_authored_views(args.job, args.original_pci))

