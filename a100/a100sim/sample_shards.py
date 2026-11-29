"""Partition independent sampler streams and combine completed scene-linear RGB films."""

from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
import time

import numpy as np


def sample_partition(total_spp, shard_index, shard_count, seed):
    if not all(type(n) is int for n in (total_spp, shard_index, shard_count, seed)):
        raise ValueError("Sample counts, shard index and seed must be integers")
    if not (1 <= shard_count <= total_spp <= 1024 and 0 <= shard_index < shard_count and 0 <= seed <= 0xFFFFFFFF):
        raise ValueError("Invalid sample partition or 32-bit base seed")
    begin = total_spp * shard_index // shard_count
    end = total_spp * (shard_index + 1) // shard_count
    # Every interval in this exposure gets a distinct PCG seeding input.
    # Multiplication by an odd constant permutes the 32-bit seed space.
    stream_seed = (seed + begin * 0x9E3779B9) & 0xFFFFFFFF
    return {
        "total_spp": total_spp,
        "shard_index": shard_index,
        "shard_count": shard_count,
        "sample_begin": begin,
        "sample_end": end,
        "spp": end - begin,
        "base_seed": seed,
        "seed": stream_seed,
    }


@contextmanager
def _atomic_file(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    file = NamedTemporaryFile(dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False)
    try:
        with file:
            yield file
        Path(file.name).replace(path)
    finally:
        Path(file.name).unlink(missing_ok=True)


def write_linear_film(path, image):
    with _atomic_file(path) as file:
        np.save(file, np.asarray(image, dtype=np.float32), allow_pickle=False)


def merge_sample_shards(receipts, output_png, *, total_spp):
    """Combine sample means in float64, then apply the sRGB transfer once to the final RGB."""
    from PIL import Image

    started = time.perf_counter()
    rows = sorted(receipts, key=lambda row: row["shard_index"])
    if not rows:
        raise ValueError("At least one completed sample shard is required")
    owner = rows[0]
    width, height = owner["resolution"]
    if not (type(width) is int and type(height) is int and 1 <= width <= 2048 and 1 <= height <= 2048):
        raise ValueError("Invalid linear-film resolution")
    common = ("resolution", "camera_world", "fov_degrees", "render_backend", "stage_identifier")
    paths = set()
    equal_weights = total_spp % len(rows) == 0
    accumulator = np.zeros((height, width, 3), dtype=np.float64)
    streams = []
    for i, row in enumerate(rows):
        expected = sample_partition(total_spp, i, len(rows), owner["base_seed"])
        if any(row.get(k) != v for k, v in expected.items()):
            raise ValueError("Incomplete, duplicated or inconsistent sample partition")
        if any(row[k] != owner[k] for k in common) or (i and "annotations" in row):
            raise ValueError("Shards must share a camera, backend and frozen stage; shard zero owns annotations")
        path = Path(row["linear_path"]).resolve()
        if path in paths:
            raise ValueError("Each sample shard requires its own linear film")
        paths.add(path)
        film = np.load(path, mmap_mode="r", allow_pickle=False)
        if film.dtype != np.float32 or film.shape != accumulator.shape or not np.isfinite(film).all():
            raise ValueError("Invalid scene-linear RGB film")
        if equal_weights:
            accumulator += film
        else:
            accumulator += np.multiply(film, row["spp"], dtype=np.float64)
        streams.append(expected)
    accumulator /= len(rows) if equal_weights else total_spp
    # Use the same host-only sRGB conversion and dithering as the native PNG path.
    import mitsuba as mi

    bitmap = mi.Bitmap(accumulator.astype(np.float32))
    encoded = bitmap.convert(mi.Bitmap.PixelFormat.RGB, mi.Struct.Type.UInt8, True)
    with _atomic_file(output_png) as file:
        Image.fromarray(np.asarray(encoded)).save(file, format="PNG", compress_level=1)
    frame = {
        k: owner[k]
        for k in (
            "mode",
            "renderer",
            "render_backend",
            "native_rtx",
            "cpu_fallback",
            "resolution",
            "camera",
            "camera_world",
            "fov_degrees",
            "geometry_cache_hit",
            "geometry_cache_id",
            "geometry_builds",
        )
    }
    if "annotations" in owner:
        frame["annotations"] = owner["annotations"]
    return {
        **frame,
        "image": str(Path(output_png).resolve()),
        "spp": total_spp,
        "sample_shards": streams,
        "merge_seconds": time.perf_counter() - started,
    }
