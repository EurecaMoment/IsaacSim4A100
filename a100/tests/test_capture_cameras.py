"""Check frozen camera admission and temporary USD camera authoring."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from a100sim.scenes.capture_cameras import _view_definitions, capture_camera_views, validate_capture_state
from a100sim.scenes.contracts import PARAMETER_SCHEMAS

try:
    from pxr import Usd, UsdGeom
except ImportError:
    Usd = UsdGeom = None


class FrozenCameraTests(unittest.TestCase):
    def setUp(self):
        self.view = {"id": "top/right", "position": [1, 2, 3], "target": [1, 2, 0]}

    @unittest.skipUnless(Usd, "requires OpenUSD")
    def test_fresh_camera_retains_photographic_controls(self):
        stage = Usd.Stage.CreateInMemory()
        view = {"id": "photo", "position": [2, -2, 2], "target": [0, 0, 0],
                "exposure": {"compensation_ev": -.5, "f_stop": 6.3, "time_seconds": .0125,
                             "iso": 320, "responsivity": .85}}
        with capture_camera_views(stage, {"camera_views": [view]}) as (paths, ids):
            camera = UsdGeom.Camera(stage.GetPrimAtPath(paths[0]))
            expected = 2 ** -.5 * .0125 * 320 / 100 * .85 / 6.3 ** 2
            self.assertAlmostEqual(camera.ComputeLinearExposureScale(), expected, places=9)
            self.assertEqual(ids, ["photo"])
        self.assertFalse(stage.GetPrimAtPath(paths[0]))

    def test_capture_selector_schema_and_session_state(self):
        schema = PARAMETER_SCHEMAS["scene.capture"]
        self.assertEqual(schema["oneOf"], [{"required": ["cameras"]}, {"required": ["camera_views"]}])
        views = {"camera_views": [self.view]}
        validate_capture_state({"state": "closed", "observation": {}}, views)
        for state, observation, arguments in (
            ("open", {}, views),
            ("closed", None, views),
            ("closed", {}, {"cameras": ["/World/Old"]}),
            ("closed", {}, {"cameras": ["/World/Old"], **views}),
        ):
            with self.subTest(state=state, observation=observation, arguments=arguments), self.assertRaises(ValueError):
                validate_capture_state({"state": state, "observation": observation}, arguments)

    def test_invalid_definitions(self):
        invalid = [[], [self.view, self.view], [self.view] * 33]
        for changed in ({"id": ""}, {"position": [1, 2, 0]}, {"target": [0, False, 1]},
                        {"focal_length_mm": float("nan")}, {"horizontal_aperture_mm": 0}, {"typo": 4}):
            invalid.append([{**self.view, **changed}])
        for views in invalid:
            with self.subTest(views=views), self.assertRaises(ValueError):
                _view_definitions(views)

    @unittest.skipUnless(Usd, "requires OpenUSD")
    def test_overlay_preserves_root_and_cleans_up_on_render_failure(self):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Camera.Define(stage, "/SceneCam")
        original = stage.GetRootLayer().ExportToString()
        view = {**self.view, "focal_length_mm": 37}
        with self.assertRaisesRegex(RuntimeError, "render failed"):
            with capture_camera_views(stage, {"camera_views": [view]}) as (paths, ids):
                self.assertEqual(ids, ["top/right"])
                (path,) = paths
                camera = UsdGeom.Camera.Get(stage, path)
                world = camera.ComputeLocalToWorldTransform(Usd.TimeCode.Default())
                self.assertEqual(list(world.ExtractTranslation()), [1, 2, 3])
                self.assertAlmostEqual(world[2][2], 1)
                self.assertEqual(camera.GetFocalLengthAttr().Get(), 37)
                self.assertEqual(camera.GetVerticalApertureAttr().Get(), 36)
                raise RuntimeError("render failed")
        self.assertFalse(stage.GetPrimAtPath(path))
        self.assertEqual(stage.GetRootLayer().ExportToString(), original)
        self.assertEqual(list(stage.GetSessionLayer().subLayerPaths), [])

    @unittest.skipUnless(Usd, "requires OpenUSD")
    def test_closed_session_reopens_once_and_never_persists_readbacks(self):
        from a100sim.scenes.sessions import Sessions

        with tempfile.TemporaryDirectory() as root:
            sessions = Sessions(Path(root))
            identity = "a" * 32
            home = Path(root) / identity
            home.mkdir()
            retained = home / "stage.usdc"
            stage = SimpleNamespace(GetRootLayer=lambda: SimpleNamespace(realPath=str(retained.resolve())))
            metadata = home / "session.json"
            metadata.write_text(json.dumps({"state": "closed", "observation": {"bodies": []}}))
            original = metadata.stat().st_mtime_ns
            context = SimpleNamespace(get_stage=Mock(return_value=stage), open_stage=Mock(return_value=True))
            usd = SimpleNamespace(get_context=lambda: context)
            sessions.scene_capture = Mock(return_value={"frames": []})
            request = {"operation": "scene.capture", "session_id": identity, "camera_views": [self.view]}
            with patch.dict(sys.modules, {"omni": SimpleNamespace(usd=usd), "omni.usd": usd}):
                for _ in range(2):
                    sessions.execute(request, Path(root))
                context.open_stage.assert_called_once_with(str(home / "stage.usdc"))
                self.assertEqual(sessions.scene_capture.call_count, 2)
                context.get_stage.side_effect = [object(), stage]
                sessions.execute(request, Path(root))
                self.assertEqual(context.open_stage.call_count, 2)
                with self.assertRaisesRegex(ValueError, "closed"):
                    sessions.execute({"operation": "scene.edit", "session_id": identity}, Path(root))
            self.assertEqual(metadata.stat().st_mtime_ns, original)
