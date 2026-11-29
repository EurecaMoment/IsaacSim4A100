"""Ensure camera grouping bounds CUDA wavefronts and publishes complete views in order."""

import importlib.util
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


@unittest.skipUnless(all(importlib.util.find_spec(n) for n in ("mitsuba", "pxr", "PIL")),
                     "Requires the initialized Isaac/Mitsuba environment")
class RenderGroupTests(unittest.TestCase):
    def test_formal_and_odd_sample_budgets(self):
        from a100sim.usd_renderer import _render_budget

        self.assertEqual(_render_budget("cuda_ad_rgb", 1024, 16, 256), (2, 2))
        self.assertEqual(_render_budget("cuda_ad_rgb", 2048, 8, 256), (1, 1))
        self.assertEqual(_render_budget("cuda_ad_rgb", 1024, 16, 255), (2, 1))
        self.assertEqual(_render_budget("llvm_ad_rgb", 1024, 16, 256), (16, 1))
        self.assertEqual(_render_budget("scalar_rgb", 64, 3, 7), (3, 7))

    @unittest.skipUnless(os.environ.get("A100SIM_RENDER_VARIANT") == "cuda_ad_rgb",
                         "Requires an available CUDA/OptiX device")
    def test_early_annotated_views_and_short_last_group(self):
        import mitsuba as mi
        import numpy as np
        from PIL import Image
        from pxr import Usd, UsdGeom, UsdLux
        from a100sim.usd_renderer import render_stage

        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Cube.Define(stage, "/Box")
        UsdLux.DomeLight.Define(stage, "/Dome").CreateIntensityAttr(1)
        cameras = []
        for index in range(3):
            camera = UsdGeom.Camera.Define(stage, f"/Camera{index}")
            camera.AddTranslateOp().Set((0.15 * index, 0, 7))
            cameras.append(str(camera.GetPath()))

        launched = []
        with tempfile.TemporaryDirectory() as tmp, patch.object(mi, "render", wraps=mi.render) as render:
            def on_view(index, frame):
                launched.append(render.call_count)
                self.assertEqual(frame["camera"], cameras[index])
                self.assertEqual(frame["spp"], 7)
                self.assertFalse(frame["cpu_fallback"])
                with Image.open(Path(tmp) / frame["image"]) as rgb:
                    self.assertEqual(rgb.size, (64, 64))
                with np.load(frame["annotations"]["arrays"]) as arrays:
                    self.assertEqual(set(arrays.files), {"valid", "depth_m", "normal_world", "range_m",
                                                         "instance_id", "semantic_id"})
                    self.assertTrue(arrays["valid"].any())
                self.assertTrue(Path(frame["annotations"]["labels"]).is_file())

            result = render_stage(stage, cameras[0], "mesh", tmp, size=64, spp=7, annotations=True,
                                  cameras=cameras, individual_views=True, on_view=on_view)
        self.assertEqual(launched, [1, 1, 2])
        self.assertEqual(result["geometry_builds"], 1)
        self.assertEqual(result["render_launches"], 2)
        self.assertEqual(result["camera_parallelism"], 2)
