"""USD-only regression test for fresh, independent RTX job stages."""

import tempfile
import unittest
import sys
from pathlib import Path

import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "a100"))
try:
    from pxr import Usd, UsdGeom, UsdShade
except ModuleNotFoundError as error:
    if error.name != "pxr":
        raise
    raise unittest.SkipTest("Test requires OpenUSD") from error
from server.mesh_visual import MeshVisuals


class RegisteredMeshVisualTest(unittest.TestCase):
    def test_material_paths_invalidation_and_independent_stages(self):
        with tempfile.TemporaryDirectory() as name:
            cache = MeshVisuals()
            directory = Path(name)
            body = {"asset": name, "asset_id": "registered"}
            path = "/World/Target/Visual"
            points = np.eye(3, dtype=np.float32)

            def save(colors):
                np.savez(directory / "mesh.npz", vertices=points, faces=[[0, 1, 2]], normals=points,
                         colors=colors, colors_linear=True, roughness=np.ones(3), metallic=np.zeros(3))

            def assemble(spec):
                stage = Usd.Stage.CreateInMemory()
                UsdGeom.Xform.Define(stage, "/World/Target")
                mesh = cache.add(stage, path, spec)
                return stage, mesh

            save(points)
            original, _ = assemble({"asset": name})
            first, mesh = assemble(body)
            second, other = assemble(body)
            self.assertEqual(len(cache.layers), 1)
            self.assertEqual(original.GetRootLayer().ExportToString(), second.GetRootLayer().ExportToString())
            self.assertEqual(str(UsdShade.MaterialBindingAPI(other).ComputeBoundMaterial()[0].GetPath()),
                             path + "/Material")
            mesh.GetPointsAttr().Set([])
            self.assertEqual(len(other.GetPointsAttr().Get()), 3)
            self.assertNotEqual(first.GetRootLayer().ExportToString(), second.GetRootLayer().ExportToString())
            modified, _ = assemble({**body, "material": {"roughness": .25}})
            self.assertNotEqual(modified.GetRootLayer().ExportToString(), second.GetRootLayer().ExportToString())
            (directory / "mesh.npz").rename(directory / "old.npz")
            save(1 - points)
            replacement, _ = assemble(body)
            self.assertNotEqual(replacement.GetRootLayer().ExportToString(), second.GetRootLayer().ExportToString())
            cache = MeshVisuals(byte_limit=1)
            assemble(body)
            self.assertFalse(cache.layers)


if __name__ == "__main__":
    unittest.main()
