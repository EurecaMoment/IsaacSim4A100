import json
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event, get_ident
from unittest.mock import MagicMock, patch

import numpy as np
from PIL import Image


root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
sys.path.insert(0, str(root.parent / "a100"))


class RetainedCameraBatchTests(unittest.TestCase):
    def test_native_tiles_are_row_major_and_retain_global_semantic_labels(self):
        try:
            from pxr import Usd
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.retained_sessions import camera_buffers, tiled_render_product

        renderer, carb = MagicMock(), MagicMock()
        with patch.dict(sys.modules, {"carb": carb}):
            tiled_render_product(renderer, ["/a", "/b"], 128)
            tiled_render_product(renderer, ["/c", "/d", "/e"], 256)
        calls = renderer.create.render_product_tiled.call_args_list
        self.assertNotEqual(calls[0].kwargs["name"], calls[1].kwargs["name"])
        self.assertEqual(calls[1].args, (["/c", "/d", "/e"], (256, 256)))
        self.assertEqual([c.args[1] for c in carb.settings.get_settings().set_int.call_args_list],
                         [128, 128, 256, 256])

        values = np.arange(24, dtype=np.uint32).reshape(4, 6)
        readers = {"rgb": MagicMock(), "instance": MagicMock()}
        readers["rgb"].get_data.return_value = np.repeat(values[..., None], 3, axis=2)
        readers["instance"].get_data.return_value = {"data": values, "info": {"idToLabels": {"3": "/Sofa"}}}
        buffers = list(camera_buffers([{"annotators": readers}], 2, 5, True))
        self.assertEqual([buf["instance"]["data"][0, 0] for buf in buffers], [0, 2, 4, 12, 14])
        self.assertEqual(buffers[4]["instance"]["info"]["idToLabels"], {"3": "/Sofa"})
        for reader in readers.values():
            reader.get_data.assert_called_once()

    def test_sixteen_fresh_views_use_bounded_groups_on_one_frozen_stage(self):
        self.check_frozen_batch(defer_geometry=False)

    def test_late_geometry_preserves_full_exposure_before_extra_frozen_step(self):
        self.check_frozen_batch(defer_geometry=True)

    def test_mixed_focal_lengths_share_a_step_without_sharing_a_tiled_lens(self):
        self.check_frozen_batch(defer_geometry=False, mixed_lenses=True)

    def check_frozen_batch(self, defer_geometry, mixed_lenses=False):
        try:
            from pxr import Sdf, Usd, UsdGeom
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.retained_sessions import RetainedSessions, write_annotated_frame

        stage = Usd.Stage.CreateInMemory()
        subject = UsdGeom.Cube.Define(stage, "/Subject").GetPrim()
        subject.CreateAttribute("a100sim:semanticLabel", Sdf.ValueTypeNames.String).Set("sofa")
        original = stage.GetRootLayer().ExportToString()
        views = [
            {"id": f"angle-{i}", "position": [math.cos(i * math.pi / 8), math.sin(i * math.pi / 8), 1],
             "target": [0, 0, 0], "focal_length_mm": 35, "horizontal_aperture_mm": 36}
            for i in range(16)
        ]
        if mixed_lenses:
            for view in views[1::2]:
                view["focal_length_mm"] = 80
        values = {"camera_views": views, "spp": 256, "size": 64, "annotations": True}
        metadata = {"state": "closed", "observation": {"bodies": []}, "physics_tick": 180}
        omni = MagicMock()
        rep = omni.replicator.core
        semantics = MagicMock()
        semantics.add_labels.side_effect = lambda prim, labels: prim.CreateAttribute(
            "testLabel", Sdf.ValueTypeNames.String).Set(labels[0])
        products = []
        rendered = []

        def product(path, resolution):
            self.assertTrue(stage.GetPrimAtPath(path))
            self.assertEqual(resolution, (64, 64))
            products.append(path)
            return path

        rep.create.render_product.side_effect = product
        ids = np.full((64, 64), 23, dtype=np.uint32)
        depth = np.full((64, 64), 2.5, dtype=np.float32)
        depth[0, 0] = np.inf
        data = {
            "rgb": np.full((64, 64, 4), 125, np.uint8), "distance_to_image_plane": depth,
            "distance_to_camera": np.full_like(depth, 3), "normals": np.ones((64, 64, 4), np.float32),
            "instance_id_segmentation": {"data": ids, "info": {"idToLabels": {"23": "/Subject"}}},
            "semantic_segmentation": {"data": ids, "info": {"idToLabels": {"23": {"class": "sofa"}}}},
        }

        def annotator(name, **kwargs):
            reader = MagicMock()
            reader.get_data.return_value = data[name]
            return reader

        rep.AnnotatorRegistry.get_annotator.side_effect = annotator
        rep.orchestrator.get_sim_times_to_write.side_effect = [[], [(0, 1)]]
        kit_thread = get_ident()
        writer_blocked = Event()
        second_group_rendering = Event()

        def write_frame(image, path, arrays, arrays_path, ready, frame):
            self.assertNotEqual(get_ident(), kit_thread)
            if frame["view_id"] == "angle-7":
                writer_blocked.set()
                self.assertTrue(second_group_rendering.wait(10), "GPU waited for previous group's last writer")
            write_annotated_frame(image, path, arrays, arrays_path, ready, frame)

        exposures = []

        def frozen_step(**kwargs):
            self.assertEqual(get_ident(), kit_thread)
            count = len(set(products))
            self.assertIn(count, (1, 8))
            if kwargs["rt_subframes"] == 256:
                if exposures:
                    self.assertTrue(writer_blocked.wait(10))
                    self.assertNotIn("angle-7", [c.args[1]["view_id"] for c in queue.publish_retained_frame.call_args_list])
                    # Replicator can recycle the previous group's buffers even while its writer is blocked.
                    data["rgb"].fill(79)
                    depth[1, 1] = 4.5
                    second_group_rendering.set()
                exposures.append(count)
            elif count == 8:
                data["rgb"].fill(0)
            rendered.extend(products)
            self.assertIn(kwargs["rt_subframes"], (1, 256))
            self.assertEqual(kwargs, {"rt_subframes": kwargs["rt_subframes"], "delta_time": 0.0, "pause_timeline": True})
            complete = MagicMock()
            complete.done.return_value = True
            return complete

        rep.orchestrator.step_async.side_effect = frozen_step
        carb = MagicMock()
        carb.settings.get_settings.return_value.get.return_value = False
        omni.graph.core.get_node_by_path.return_value = None
        modules = {"carb": carb, "omni": omni, "omni.graph": omni.graph, "omni.graph.core": omni.graph.core,
                   "omni.replicator": omni.replicator, "omni.replicator.core": rep,
                   "omni.timeline": omni.timeline, "isaacsim.core.experimental.utils.semantics": semantics}
        queue = MagicMock()
        queue._shutdown_frame_render.side_effect = lambda ctx: products.clear()
        queue.gpu = 2

        def check_publication(meta, frame):
            with Image.open(frame["image"]) as image:
                image.load()
            with np.load(frame["annotations"]["arrays"]) as arrays:
                self.assertEqual(arrays["normal_world"].shape, (64, 64, 3))
            self.assertTrue(json.loads(Path(frame["annotations"]["labels"]).read_text())["instances"])

        queue.publish_retained_frame.side_effect = check_publication
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, RTX4090_RETAINED_PRODUCT_LIMIT="8", RTX4090_RETAINED_TILED="0"), patch.dict(sys.modules, modules), patch(
                "server.retained_sessions.asyncio.ensure_future", side_effect=lambda future: future), patch(
                "server.retained_sessions.write_annotated_frame", new=write_frame):
            settings_file = Path(tmp) / "operator.json"
            settings_file.write_text(json.dumps({"defer_geometry": defer_geometry, "tiled": mixed_lenses}))
            os.environ["RTX4090_RETAINED_RENDER_SETTINGS"] = str(settings_file)
            result = RetainedSessions(Path(tmp), queue).scene_capture(stage, metadata, values, Path(tmp))
            first, second = result["render_groups"]
            if mixed_lenses:
                rep.create.render_product_tiled.assert_not_called()
                self.assertFalse(first["tiled"] or second["tiled"])
            self.assertLessEqual(first["readback_complete_unix"], second["render_start_unix"])
            self.assertLessEqual(second["render_start_unix"], first["last_write_unix"])
            self.assertGreaterEqual(first["writer_tail_seconds"], 0)
            self.assertGreaterEqual(result["writer_drain_seconds"], 0)
            self.assertEqual([call.kwargs["rt_subframes"] for call in rep.orchestrator.step_async.call_args_list],
                             [1, 256, 1, 256, 1] if defer_geometry else [1, 256, 256])
            self.assertEqual([g["initialized_capture_gate"] for g in result["render_groups"]], [True, False])
            self.assertEqual(len(set(rendered)), 16)
            self.assertEqual(result["render_launches"], 2)
            self.assertEqual(result["camera_parallelism"], 8)
            self.assertEqual(result["render_groups"][0]["aov_device"], "cuda:2")
            self.assertEqual(queue.publish_retained_frame.call_count, 16)
            for call in queue.publish_retained_frame.call_args_list:
                meta, frame = call.args
                self.assertEqual(meta["physics_tick"], 180)
                self.assertTrue(Path(frame["annotations"]["arrays"]).is_file())
                self.assertTrue(Path(frame["annotations"]["labels"]).is_file())
                self.assertTrue(Path(frame["image"]).is_file())
            self.assertEqual([g["first_view"] for g in result["render_groups"]], [0, 8])
            self.assertEqual(result["physics_tick"], 180)
            self.assertEqual(queue._shutdown_frame_render.call_count, 3)
            self.assertEqual([frame["view_id"] for frame in result["frames"]], [v["id"] for v in views])
            for i, (view, frame) in enumerate(zip(views, result["frames"])):
                np.testing.assert_allclose(np.asarray(frame["camera_world"])[:3, 3], view["position"], atol=1e-6)
                self.assertAlmostEqual(frame["fov_degrees"],
                                       math.degrees(2 * math.atan(18 / view["focal_length_mm"])), places=4)
                self.assertFalse(stage.GetPrimAtPath(frame["camera"]))
                with Image.open(frame["image"]) as image:
                    self.assertEqual(image.size, (64, 64))
                    self.assertEqual(image.getpixel((0, 0)), (125,) * 3 if i < 8 else (79,) * 3)
                with np.load(frame["annotations"]["arrays"]) as arrays:
                    self.assertEqual(set(arrays.files),
                                     {"depth_m", "range_m", "normal_world", "valid", "instance_id", "semantic_id"})
                    self.assertEqual(arrays["instance_id"].dtype, np.uint32)
                    np.testing.assert_array_equal(arrays["instance_id"], ids)
                    self.assertEqual(arrays["depth_m"][0, 0], 0)
                    self.assertEqual(arrays["depth_m"][1, 1], 2.5 if i < 8 else 4.5)
                labels = json.loads(Path(frame["annotations"]["labels"]).read_text())
                self.assertEqual(labels["instances"]["23"]["semantic_label"], "sofa")
            self.assertEqual(stage.GetRootLayer().ExportToString(), original)
            self.assertEqual(len(stage.GetSessionLayer().subLayerPaths), 0)

    def test_final_annotation_write_error_reaches_caller_before_success(self):
        try:
            from pxr import Usd
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.png_writer import frame_writer
        from server.retained_sessions import write_annotated_frame

        ready = MagicMock()
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "rgb.png"
            missing_parent = Path(tmp) / "missing" / "annotations.npz"
            with self.assertRaises(FileNotFoundError):
                with frame_writer(4) as submit:
                    submit(write_annotated_frame, np.zeros((8, 8, 3), np.uint8), image, {},
                           missing_parent, ready, {"view_id": "last"})
            self.assertTrue(image.is_file())
            ready.assert_not_called()

    def test_same_snapshot_is_opened_once_and_camera_cleanup_survives_failure(self):
        try:
            from pxr import Usd, UsdGeom
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.retained_sessions import RetainedSessions

        identity = "a" * 32
        view = {"id": "left", "position": [2, 0, 1], "target": [0, 0, 0]}
        args = {"operation": "scene.capture", "session_id": identity, "camera_views": [view]}
        omni = MagicMock()
        context = omni.usd.get_context.return_value
        with tempfile.TemporaryDirectory() as tmp, patch.dict(sys.modules, {"omni": omni, "omni.usd": omni.usd}):
            home = Path(tmp) / identity
            home.mkdir()
            metadata = {"state": "closed", "session_id": identity, "observation": {"bodies": []}, "physics_tick": 180}
            (home / "session.json").write_text(json.dumps(metadata))
            stage = Usd.Stage.CreateNew(str(home / "stage.usdc"))
            UsdGeom.Cube.Define(stage, "/Subject")
            stage.GetRootLayer().Save()
            context.get_stage.return_value = None

            def open_stage(path):
                context.get_stage.return_value = Usd.Stage.Open(path)
                return True

            context.open_stage.side_effect = open_stage
            sessions = RetainedSessions(Path(tmp), MagicMock())
            with patch.object(sessions, "_render_views", side_effect=RuntimeError("render interrupted")):
                with self.assertRaisesRegex(RuntimeError, "render interrupted"):
                    sessions.execute(args, Path(tmp))
            frozen = context.get_stage.return_value
            self.assertEqual(len(frozen.GetSessionLayer().subLayerPaths), 0)
            with patch.object(sessions, "_render_views", side_effect=lambda st, meta, vals, out, views: {"frames": views}):
                result = sessions.execute({**args, "camera_views": [{**view, "id": "right"}]}, Path(tmp))
            self.assertEqual(result["frames"][0]["view_id"], "right")
            context.open_stage.assert_called_once_with(str(home / "stage.usdc"))
            self.assertFalse(frozen.GetPrimAtPath(result["frames"][0]["camera"]))


if __name__ == "__main__":
    unittest.main()
