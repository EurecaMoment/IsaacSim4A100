"""Ensure camera grouping bounds CUDA wavefronts and publishes complete views in order."""

import importlib.util
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch


@unittest.skipUnless(all(importlib.util.find_spec(n) for n in ("mitsuba", "pxr", "PIL")),
                     "Requires the initialized Isaac/Mitsuba environment")
class RenderGroupTests(unittest.TestCase):
    def setUp(self):
        group_config = patch.dict(os.environ, {"A100SIM_CAPTURE_GROUP_VIEWS": "2"})
        group_config.start()
        self.addCleanup(group_config.stop)

    def test_formal_and_odd_sample_budgets(self):
        from a100sim.usd_renderer import _render_budget

        self.assertEqual(_render_budget("cuda_ad_rgb", 1024, 16, 256), (2, 2))
        self.assertEqual(_render_budget("cuda_ad_rgb", 2048, 8, 256), (1, 1))
        self.assertEqual(_render_budget("cuda_ad_rgb", 1024, 16, 255), (2, 1))
        self.assertEqual(_render_budget("llvm_ad_rgb", 1024, 16, 256), (16, 1))
        self.assertEqual(_render_budget("scalar_rgb", 64, 3, 7), (3, 7))
        with patch.dict(os.environ, {"A100SIM_CAPTURE_GROUP_VIEWS": "1"}):
            self.assertEqual(_render_budget("cuda_ad_rgb", 1024, 16, 256), (1, 4))
        with patch.dict(os.environ, {"A100SIM_CAPTURE_GROUP_VIEWS": "3"}):
            with self.assertRaisesRegex(ValueError, "must be 1 or 2"):
                _render_budget("cuda_ad_rgb", 1024, 16, 256)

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

        from a100sim import usd_renderer
        main_thread = threading.get_ident()
        second_launch, group_written = threading.Event(), threading.Event()
        published = []
        actual_render, actual_write = mi.render, usd_renderer._write_camera_group

        def render_group(*args, **kwargs):
            self.assertEqual(threading.get_ident(), main_thread)
            if render.call_count == 2:
                second_launch.set()
                self.assertTrue(group_written.wait(10))
            return actual_render(*args, **kwargs)

        def write_group(views, metrics, started, callback):
            self.assertNotEqual(threading.get_ident(), main_thread)
            for _, _, rgb, (arrays, _), _ in views:
                self.assertIsInstance(rgb, np.ndarray)
                self.assertTrue(all(a.flags.owndata for a in arrays.values()))
            if metrics["first_camera_index"] == 0:
                self.assertTrue(second_launch.wait(10))
            result = actual_write(views, metrics, started, callback)
            group_written.set()
            return result

        with tempfile.TemporaryDirectory() as tmp, patch.object(mi, "render", side_effect=render_group) as render, \
                patch.object(usd_renderer, "_write_camera_group", side_effect=write_group):
            def on_view(index, frame):
                published.append(index)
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
        self.assertEqual(published, [0, 1, 2])
        self.assertEqual(result["geometry_builds"], 1)
        self.assertEqual(result["render_launches"], 2)
        self.assertEqual(result["camera_parallelism"], 2)
        self.assertLess(result["render_groups"][1]["render_started_seconds"],
                        result["render_groups"][0]["ready_seconds"])

        with tempfile.TemporaryDirectory() as tmp, patch.object(usd_renderer, "_write_camera_group",
                                                               side_effect=OSError("host output failure")):
            with self.assertRaisesRegex(OSError, "host output failure"):
                render_stage(stage, cameras[0], "mesh", tmp, size=64, spp=1, annotations=True,
                             cameras=cameras, individual_views=True)

    @unittest.skipUnless(os.environ.get("A100SIM_RENDER_VARIANT") == "cuda_ad_rgb",
                         "Requires an available CUDA/OptiX device")
    def test_resident_stage_renders_new_pose_and_request_settings(self):
        import mitsuba as mi
        import numpy as np
        from PIL import Image
        from pxr import Usd, UsdGeom, UsdLux
        from a100sim.usd_renderer import render_stage

        def make_stage():
            stage = Usd.Stage.CreateInMemory()
            UsdGeom.Cube.Define(stage, "/Box")
            UsdLux.DomeLight.Define(stage, "/Light").CreateIntensityAttr(1)
            for i in range(2):
                camera = UsdGeom.Camera.Define(stage, f"/View{i}")
                camera.AddTranslateOp().Set((1.5 * i, 0, 7))
            return stage

        stage, cache = make_stage(), {}
        with tempfile.TemporaryDirectory() as tmp, patch.object(mi, "render", wraps=mi.render) as exposures:
            def capture(name, scene, paths, size, spp, annotated):
                directory = Path(tmp) / name
                directory.mkdir()
                result = render_stage(scene, paths[0], "mesh", directory, size=size, spp=spp,
                                      annotations=annotated, cameras=paths, individual_views=True,
                                      resident_cache=cache)
                with Image.open(directory / result["frames"][0]["image"]) as file:
                    rgb = np.array(file)
                self.assertEqual(rgb.shape[:2], (size, size))
                self.assertEqual(result["render_groups"][0]["spp"], spp)
                self.assertEqual("annotations" in result["frames"][0], annotated)
                return result, rgb

            cold, a = capture("cold", stage, ["/View0"], 64, 2, False)
            warm, b = capture("warm", stage, ["/View1"], 64, 7, True)
            resized, _ = capture("resized", stage, ["/View1", "/View0"], 72, 9, False)
            other, _ = capture("other", make_stage(), ["/View1"], 64, 3, True)
            self.assertFalse(np.array_equal(a, b))
            self.assertEqual(exposures.call_count, 4)
        self.assertEqual([r["geometry_builds"] for r in (cold, warm, resized, other)], [1, 0, 0, 1])
        self.assertFalse(cold["geometry_cache_hit"])
        self.assertTrue(warm["geometry_cache_hit"])
        self.assertEqual(cold["geometry_cache_id"], resized["geometry_cache_id"])
        self.assertNotEqual(cold["geometry_cache_id"], other["geometry_cache_id"])
