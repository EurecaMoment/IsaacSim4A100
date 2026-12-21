"""Verify exposure from raw radiance without changing authored camera controls."""
import unittest
from unittest.mock import Mock
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from pxr import Sdf, Usd, UsdGeom

from tianshu.camera import CameraScene
from tianshu.capture_checkpoints import capture_meter_policy
from tianshu.photometry import (LEGACY_METER_POLICY, RIG_METER_POLICY, display_rgb, meter_samples,
                                 probe_cameras, rig_meter, scene_meter, uses_scene_meter)


class PhotometryTests(unittest.TestCase):
    def test_scene_meter_recovers_visible_texture_without_changing_radiance(self):
        rgb = np.repeat(np.linspace(1, 10, 1024, dtype=np.float32).reshape(32, 32, 1), 3, axis=2)
        original = rgb.copy()
        ids = np.ones((32, 32), np.int32)
        meter = scene_meter(rgb, ids)
        self.assertAlmostEqual(meter["gain"], .18 / 5.5)
        fixed, report = display_rgb(rgb, meter["gain"], meter=meter)
        self.assertEqual(report["pre_display_all_channels_above_white_fraction"], 0)
        self.assertGreater(np.unique(fixed[..., 0]).size, 100)
        np.testing.assert_array_equal(original, rgb)
        old, _ = display_rgb(rgb, 1)
        self.assertTrue((old == 255).all())

    def test_background_and_small_highlights_do_not_darken_the_scene(self):
        rgb = np.full((16, 16, 3), 500., np.float32)
        rgb[:4] = .18
        rgb[0, 0] = 50
        ids = np.zeros((16, 16), np.int32)
        ids[:4] = 1
        meter = scene_meter(rgb, ids)
        self.assertEqual(meter["gain"], 1)
        self.assertEqual(meter["surface_samples"], 64)
        metered, _ = display_rgb(rgb, meter["gain"], meter=meter)
        original, _ = display_rgb(rgb, 1)
        np.testing.assert_array_equal(metered[1, 0], original[1, 0])
        self.assertEqual(scene_meter(rgb, ids * 0)["gain"], 1)

    def test_camera_mode_respects_authored_controls_in_legacy_and_new_layers(self):
        stage = Usd.Stage.CreateInMemory()
        root = UsdGeom.Xform.Define(stage, "/World").GetPrim()
        prim = UsdGeom.Camera.Define(stage, "/World/View0").GetPrim()
        self.assertFalse(uses_scene_meter(prim))
        root.CreateAttribute("benchforge:exposure", Sdf.ValueTypeNames.Float).Set(0)
        self.assertTrue(uses_scene_meter(prim))
        prim.GetAttribute("exposure").Set(1)
        self.assertFalse(uses_scene_meter(prim))
        prim.CreateAttribute("benchforge:exposureMode", Sdf.ValueTypeNames.Token).Set("sceneMeter")
        self.assertTrue(uses_scene_meter(prim))
        prim.GetAttribute("exposure:time").Set(.02)
        self.assertFalse(uses_scene_meter(prim))

    def test_frozen_camera_rig_uses_one_repeatable_meter_for_all_views(self):
        scene = CameraScene.__new__(CameraScene)
        scene.metering_reference = "/World/Scene/Cameras/View0"
        scene.metering_cameras = probe_cameras([scene.metering_reference, "/World/Scene/Cameras/View1"])
        scene.exposure_meters = {}

        def render(path, size, spp, seed, **options):
            radiance = 5 if path.endswith("View1") else 1
            return np.full((size, size, 8), radiance, np.float32), np.ones((size, size), np.int32)

        scene._render_linear = Mock(side_effect=render)
        first = scene.meter_scene()
        self.assertIs(first, scene.meter_scene())
        self.assertAlmostEqual(first["gain"], .85 / 5)
        self.assertEqual([row["camera"] for row in first["probes"]], list(scene.metering_cameras))
        self.assertGreater(first["probe_elapsed_ms"], 0)
        scene._render_linear.assert_any_call(scene.metering_cameras[-1], 48, 4, 42,
                                            bounces=32, raster=False, progress=None)
        hybrid = scene.meter_scene("pytorch3d-sparse")
        self.assertIs(hybrid, scene.meter_scene("pytorch3d-sparse"))
        scene._render_linear.assert_called_with(scene.metering_cameras[-1], 48, 1, 42,
                                               bounces=0, raster="pytorch3d-sparse", progress=None)
        self.assertEqual(scene._render_linear.call_count, 4)
        legacy = scene.meter_scene(policy=LEGACY_METER_POLICY)
        self.assertEqual(legacy["gain"], 1)
        scene._render_linear.assert_called_with(scene.metering_reference, 64, 8, 42,
                                               bounces=32, raster=False, progress=None)
        self.assertEqual(probe_cameras(["3", "1", "4", "2", "0"]), ("0", "2", "4"))

    def test_gain_responds_continuously_to_highlights_and_reports_dim_surfaces(self):
        ids = np.ones((20, 20), np.int32)
        low = np.full((20, 20, 3), .40, np.float32)
        rgb = low.copy()
        rgb[:5] = [1.6, 1.2, 0.7]  # Warm highlights trip no three-channel cutoff.
        first = rig_meter([meter_samples(rgb, ids), meter_samples(low, ids)])
        rgb[:5] *= 1.03
        next_meter = rig_meter([meter_samples(rgb, ids), meter_samples(low, ids)])
        self.assertAlmostEqual(first["gain"], .85 / 1.6)
        self.assertAlmostEqual(next_meter["gain"], first["gain"] / 1.03)
        dark = low / 2
        rgb[:5] = [16, 12, 7]
        result = rig_meter([meter_samples(rgb, ids), meter_samples(dark, ids)])
        self.assertAlmostEqual(result["gain"], .85 / 16)
        self.assertAlmostEqual(result["dimmest_exposed_median_luminance"], .2 * .85 / 16)
        rgb[:] = low
        rgb[0, 0] = 100
        self.assertEqual(rig_meter([meter_samples(rgb, ids)])["gain"], 1)

    def test_migrated_checkpoint_keeps_its_original_exposure_policy(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            old, current = root / "old", root / "current"
            old.mkdir()
            current.mkdir()
            (old / "view_0.tiles.json").touch()
            self.assertEqual(capture_meter_policy(old), LEGACY_METER_POLICY)
            self.assertEqual(capture_meter_policy(current), RIG_METER_POLICY)
            (current / "view_0.receipt.json").touch()
            self.assertEqual(capture_meter_policy(current), RIG_METER_POLICY)
