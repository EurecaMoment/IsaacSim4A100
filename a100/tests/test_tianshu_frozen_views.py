"""Check shared scene leases and authored camera identity on Tianshu."""

import contextlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from a100sim.scenes.capture_cameras import capture_camera_views, validate_capture_state
from a100sim.service_queue import persist
from tianshu.fleet_queue import PendingJobs, SceneFleet, claim, pending_markers


class TianshuFrozenViewsTests(unittest.TestCase):
    def test_two_device_dispatchers_share_closed_snapshot_and_fence_writes(self):
        with TemporaryDirectory() as path:
            root = Path(path)
            output = root / "host" / "gpu-0" / "scenes" / "jobs"
            output.mkdir(parents=True)
            session = "a" * 32
            queue = PendingJobs(output, 64)
            frozen = {"operation": "scene.capture", "session_id": session, "frozen_cameras": ["/World/Authored"]}
            edit = {"operation": "scene.edit", "session_id": session}

            def add(name, order, request):
                directory = output / name
                directory.mkdir()
                persist(directory / "job.json", {"state": "queued", "queued_at": order})
                persist(directory / "request.json", request)
                queue.put_nowait((name, request))
                return directory

            first = add("b" * 32, 1, frozen)
            second = add("c" * 32, 2, frozen)
            barrier = add("d" * 32, 3, edit)
            last = add("e" * 32, 4, frozen)
            self.assertEqual([job for _, _, job, _ in pending_markers(root)], [first.name, second.name])

            ran = []
            with patch.dict(os.environ, ISAACSIM_GPU_INDEX="1"):
                dispatcher = SceneFleet(SimpleNamespace(output=output), root)
            dispatcher.run = lambda marker, directory, *args, **kwargs: ran.append(directory)
            session_lock = output.parent / f".session-{session}.lock"
            with contextlib.ExitStack() as leases:
                leases.enter_context(claim(session_lock, shared=True))
                leases.enter_context(claim(first / ".executor.lock"))
                self.assertTrue(dispatcher.take_one(dispatcher.device, None, render=True))
                self.assertEqual(ran, [second])
                with claim(session_lock) as exclusive:
                    self.assertIsNone(exclusive)
            for marker in queue.index.iterdir():
                if first.name in marker.name or second.name in marker.name:
                    marker.unlink()
            self.assertEqual([job for _, _, job, _ in pending_markers(root)], [barrier.name])
            for marker in queue.index.glob(f"*.{barrier.name}"):
                marker.unlink()
            self.assertEqual([job for _, _, job, _ in pending_markers(root)], [last.name])

    def test_translation_only_retains_a_camera_basis_and_explicit_rotation_overrides_it(self):
        from pxr import Gf, Usd, UsdGeom
        from a100sim.scenes.sessions import Sessions

        with TemporaryDirectory() as directory:
            stage = Usd.Stage.CreateInMemory()
            parent = UsdGeom.Xform.Define(stage, "/World")
            parent.AddTranslateOp().Set(Gf.Vec3d(3, 4, 5))
            camera = UsdGeom.Camera.Define(stage, "/World/View0")
            transform = Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 1, 0), 63))
            camera.AddTransformOp().Set(transform)
            session = Sessions(Path(directory))
            change = {"op": "transform", "path": "/World/View0", "translation": [2, 4, 6]}
            for reset, position in ((False, [5, 8, 11]), (True, [2, 4, 6])):
                camera.SetResetXformStack(reset)
                result = session.scene_edit(stage, {}, {"changes": [change]}, Path(directory))
                matrix = result["camera_world"]["/World/View0"]
                self.assertEqual([row[:3] for row in matrix[:3]], [list(row)[:3] for row in transform.GetTranspose()][:3])
                self.assertEqual([row[3] for row in matrix[:3]], position)
                self.assertEqual(camera.GetResetXformStack(), reset)
            result = session.scene_edit(stage, {}, {"changes": [{**change, "rotation_deg": [0, 0, 0]}]}, Path(directory))
            self.assertEqual([row[:3] for row in result["camera_world"]["/World/View0"][:3]],
                             [[1, 0, 0], [0, 1, 0], [0, 0, 1]])

    def test_frozen_camera_selection_reuses_authored_usd_pose(self):
        from pxr import Usd, UsdGeom

        stage = Usd.Stage.CreateInMemory()
        camera = UsdGeom.Camera.Define(stage, "/World/Authored")
        camera.CreateFocalLengthAttr(38)
        camera.GetPrim().GetAttribute("exposure").Set(1.2)
        authored = {"frozen_cameras": ["/World/Authored"]}
        validate_capture_state({"state": "closed", "observation": {}}, authored)
        with self.assertRaises(ValueError):
            validate_capture_state({"state": "open", "observation": {}}, authored)
        original_usd = stage.GetRootLayer().ExportToString()
        with capture_camera_views(stage, authored) as (paths, ids):
            self.assertEqual(paths, ["/World/Authored"])
            self.assertIsNone(ids)
            self.assertEqual(UsdGeom.Camera.Get(stage, paths[0]).GetFocalLengthAttr().Get(), 38)
        self.assertEqual(stage.GetRootLayer().ExportToString(), original_usd)
