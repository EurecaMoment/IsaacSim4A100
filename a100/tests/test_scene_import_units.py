"""Verify measured import sizes for native USD roots before a scene is posed."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from pxr import Usd, UsdGeom

from a100sim.scenes.sessions import Sessions


class ImportUnitsTests(TestCase):
    def test_source_units_and_root_geometry_survive_reference(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            sessions = Sessions(root)
            for unit, side, expected in [(1.0, 1, 1.0), (0.01, 100, 1.0), (None, 1, 0.01)]:
                for group_root in (False, True):
                    with self.subTest(unit=unit, group_root=group_root):
                        path = root / f"source-{unit}-{group_root}.usdc"
                        source = Usd.Stage.CreateNew(str(path))
                        if unit is not None:
                            UsdGeom.SetStageMetersPerUnit(source, unit)
                        cube = UsdGeom.Cube.Define(source, "/Asset/Cube" if group_root else "/Asset")
                        cube.CreateSizeAttr(side)
                        source.SetDefaultPrim(source.GetPrimAtPath("/Asset"))
                        source.GetRootLayer().Save()

                        stage = Usd.Stage.CreateInMemory()
                        UsdGeom.SetStageMetersPerUnit(stage, 1)
                        result = sessions.asset_import(stage, {}, {
                            "source_path": str(path), "path": "/Object", "fix_base": True, "source_up_axis": "Z",
                        }, root)
                        self.assertEqual(result["imported_size_m"], [expected] * 3)
