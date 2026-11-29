import tempfile
import unittest
import importlib.util
from pathlib import Path

import numpy as np
from PIL import Image

from a100sim.sample_shards import merge_sample_shards, sample_partition, write_linear_film


class SampleShardTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.directory = Path(root.name)
        self.output = self.directory / "rgb.png"
        self.rows = []
        # The brighter HDR shard would clip if shards were converted to sRGB individually.
        for i, value in enumerate((1.35, 0.1)):
            path = self.directory / f"shard-{i}.npy"
            write_linear_film(path, np.full((2, 2, 3), value, np.float32))
            row = {**sample_partition(5, i, 2, 42), "linear_path": str(path), "resolution": [2, 2],
                   "camera": "temporary camera " + str(i), "stage_identifier": "same frozen stage",
                   "camera_world": np.eye(4).tolist(), "fov_degrees": 45,
                   "mode": "mesh", "renderer": "Mitsuba CUDA path tracer", "render_backend": "cuda_ad_rgb",
                   "geometry_cache_hit": True, "geometry_cache_id": str(i), "geometry_builds": 0,
                   "cpu_fallback": False, "native_rtx": False}
            if i == 0:
                row["annotations"] = {"labels": "labels.json", "arrays": "annotations.npz"}
            self.rows.append(row)

    @unittest.skipUnless(importlib.util.find_spec("mitsuba"), "Requires the native CPU Bitmap encoder")
    def test_weighted_linear_HDR_merge_and_annotation_owner(self):
        result = merge_sample_shards(reversed(self.rows), self.output, total_spp=5)
        with Image.open(self.output) as im:
            # (2 * 1.35 + 3 * 0.1) / 5 = 0.6 linear = 203 in 8-bit sRGB.
            self.assertTrue((np.abs(np.asarray(im).astype(int) - 203) <= 1).all())
        self.assertEqual(result["spp"], 5)
        self.assertEqual(result["annotations"], self.rows[0]["annotations"])
        self.assertEqual(len({r["seed"] for r in result["sample_shards"]}), 2)

    def test_validation_preserves_already_published_image(self):
        self.output.write_bytes(b"previous capture")
        invalid = [
            self.rows[:1], self.rows + self.rows[:1],
            [self.rows[0], dict(self.rows[1], seed=self.rows[0]["seed"])],
            [self.rows[0], dict(self.rows[1], sample_begin=0)],
            [self.rows[0], dict(self.rows[1], linear_path=self.rows[0]["linear_path"])],
            [self.rows[0], dict(self.rows[1], fov_degrees=75)],
            [self.rows[0], dict(self.rows[1], stage_identifier="other stage")],
            [self.rows[0], dict(self.rows[1], annotations={})],
        ]
        for rows in invalid:
            with self.assertRaises(ValueError):
                merge_sample_shards(rows, self.output, total_spp=5)
        path = self.rows[1]["linear_path"]
        write_linear_film(path, np.full((2, 2, 3), np.nan, np.float32))
        with self.assertRaises(ValueError):
            merge_sample_shards(self.rows, self.output, total_spp=5)
        self.assertEqual(self.output.read_bytes(), b"previous capture")

    def test_256_unique_seeds_and_intervals(self):
        rows = [sample_partition(256, i, 4, 0xffffffff) for i in range(4)]
        self.assertEqual([r["spp"] for r in rows], [64]*4)
        self.assertEqual([n for r in rows for n in range(r["sample_begin"], r["sample_end"])], list(range(256)))
        self.assertEqual(len({r["seed"] for r in rows}), 4)
        with self.assertRaises(ValueError):
            sample_partition(2, 1, 3, 42)
