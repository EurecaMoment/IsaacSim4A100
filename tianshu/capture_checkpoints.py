"""Durable per-view receipts for planned CoreX scene-worker handoffs."""
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image
from a100sim.annotation_archive import load_archive
from tianshu.photometry import LEGACY_METER_POLICY, RIG_METER_POLICY

TILE_PIXELS = 32768


def stage_version(stage):
    layer = Path(stage.GetRootLayer().realPath)
    stat = layer.stat()
    return [str(layer.resolve()), stat.st_size, stat.st_mtime_ns]


def view_key(values, metadata, revision, index, bounces):
    return {"request": values, "session": metadata["session_id"], "tick": metadata["physics_tick"],
            "stage": revision, "index": index, "bounces": bounces, "seed": 42}


def capture_meter_policy(directory):
    """Bind the display policy before any view or tile can be published."""
    receipt = directory / "exposure-policy.json"
    if receipt.is_file():
        policy = json.loads(receipt.read_text())["policy"]
        if policy not in (LEGACY_METER_POLICY, RIG_METER_POLICY):
            raise ValueError(f"Unknown capture exposure policy: {policy}")
        return policy
    checkpoints = any(directory.glob("view_*.receipt.json")) or any(directory.glob("view_*.tiles.json"))
    policy = LEGACY_METER_POLICY if checkpoints else RIG_METER_POLICY
    persist_capture_record(receipt, {"policy": policy})
    return policy


def read_view(path, key):
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record["key"] != key:
        raise ValueError(f"Capture checkpoint belongs to a different request or stage: {path}")
    frame = record["frame"]
    for item, expected in record["files"].items():
        f = Path(item)
        s = f.stat()
        if [s.st_size, s.st_mtime_ns] != expected:
            raise ValueError(f"Capture artifact changed after publication: {f}")
    return frame


def publish_view(path, key, frame):
    files = [frame["image"]]
    anno = frame.get("annotations")
    if anno:
        files.extend(anno[k] for k in ("arrays", "labels", "depth_preview", "normal_preview", "instance_preview"))
    sizes = {}
    for name in files:
        with Path(name).open("rb") as stream:
            os.fsync(stream.fileno())
            stat = os.fstat(stream.fileno())
        sizes[name] = [stat.st_size, stat.st_mtime_ns]
    persist_capture_record(path, {"key": key, "frame": frame, "files": sizes})


def inspect_legacy_bundle(image, size, annotations, started_ns, scene):
    """Read the original outputs before adopting a capture from a pre-checkpoint worker."""
    base = image.with_suffix("")
    files = {"image": image}
    if annotations:
        for key, suffix in (("arrays", "-annotations.npz"), ("labels", "-labels.json"),
                            ("depth_preview", "-depth.png"), ("normal_preview", "-normals.png"),
                            ("instance_preview", "-instances.png")):
            files[key] = Path(str(base) + suffix)
    if annotations and not files["arrays"].is_file():
        files["arrays"] = files["arrays"].with_suffix(".npz.zst")
    if any(f.stat().st_mtime_ns < started_ns for f in files.values()):
        raise ValueError(f"Pre-existing capture output: {image}")
    for file in files.values():
        if file.suffix == ".png":
            with Image.open(file) as pic:
                if pic.size != (size, size):
                    raise ValueError(f"Unexpected view size: {file}")
                pic.load()
    if not annotations:
        return None
    labels = json.loads(files["labels"].read_text())
    classes = {str(v): k for k, v in scene.classes.items()}
    if labels["instances"] != scene.instances or labels["classes"] != classes:
        raise ValueError("Saved labels differ from the retained stage")
    with load_archive(files["arrays"]) as arrays:
        for name in ("instance_id", "semantic_id", "depth_m", "range_m", "normal_world", "valid"):
            shape = (size, size, 3) if name == "normal_world" else (size, size)
            if arrays[name].shape != shape:
                raise ValueError(f"Incomplete {name} surface: {image}")
        valid = int(np.count_nonzero(arrays["valid"]))
    return {**{k: str(v) for k, v in files.items() if k != "image"}, **labels,
            "valid_pixels": valid, "instance_count": len(scene.instances), "class_count": len(classes)}



def sync_directory(directory):
    descriptor = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def persist_capture_record(path, record):
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())
    temporary.replace(path)
    sync_directory(path.parent)


def read_tile_prefix(path, key, size):
    if not path.is_file():
        return None
    record = json.loads(path.read_text())
    if record["key"] != key:
        raise ValueError(f"Tile checkpoint belongs to a different request or stage: {path}")
    count = record["pixels"]
    if not 0 < count <= size * size or (count != size * size and count % TILE_PIXELS):
        raise ValueError(f"Invalid completed tile boundary: {path}")
    if record.get("format") == "raw":
        pixels = np.fromfile(path.with_suffix(".pixels"), dtype=np.float32, count=count * 8).reshape(-1, 8)
        instances = np.fromfile(path.with_suffix(".instances"), dtype=np.int32, count=count)
    else:
        data = path.with_suffix(".npz")
        stat = data.stat()
        if [stat.st_size, stat.st_mtime_ns] != record["data"]:
            raise ValueError(f"Tile checkpoint changed after publication: {data}")
        with np.load(data, allow_pickle=False) as arrays:
            pixels, instances = arrays["pixels"], arrays["instances"]
        record["sources"] = [{"start_pixel": 0, "end_pixel": count, "gpu_pci": record["gpu_pci"]}]
    if pixels.shape != (count, 8) or pixels.dtype != np.float32:
        raise ValueError(f"Incomplete color and geometry tiles: {path}")
    if instances.shape != (count,) or instances.dtype != np.int32:
        raise ValueError(f"Incomplete instance tiles: {path}")
    return pixels, instances, record


def tile_checkpoint_writer(path, key, tile_prefix):
    previous = tile_prefix[2] if tile_prefix is not None else {"pixels": 0, "sources": []}

    def write(done, pixels, instances, gpu_pci):
        nonlocal previous
        start = previous["pixels"]
        if not start < done <= len(instances) or done - start > TILE_PIXELS:
            raise ValueError(f"Unexpected completed tile boundary: {start} to {done}")
        append = previous.get("format") == "raw"
        begin = start if append else 0
        for suffix, values in ((".pixels", pixels), (".instances", instances)):
            packed = memoryview(values[begin:done]).cast("B")
            with path.with_suffix(suffix).open("r+b" if append else "wb") as stream:
                stream.seek(begin * values.strides[0])
                if stream.write(packed) != len(packed):
                    raise OSError(f"Short tile checkpoint write: {path}")
                stream.truncate()
                stream.flush()
                os.fsync(stream.fileno())
        sources = previous["sources"]
        if sources and sources[-1]["gpu_pci"] == gpu_pci:
            sources = [*sources[:-1], {**sources[-1], "end_pixel": done}]
        else:
            sources = [*sources, {"start_pixel": start, "end_pixel": done, "gpu_pci": gpu_pci}]
        current = {"format": "raw", "key": key, "pixels": done, "gpu_pci": gpu_pci, "sources": sources}
        persist_capture_record(path, current)
        previous = current

    return write


def remove_tile_prefix(path):
    removed = False
    for artifact in (path, *(path.with_suffix(suffix) for suffix in (".pixels", ".instances", ".npz", ".tmp"))):
        try:
            artifact.unlink()
        except FileNotFoundError:
            continue
        removed = True
    if removed:
        sync_directory(path.parent)
