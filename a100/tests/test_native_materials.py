"""Native USD material dispatch stays on the explicit PBR adapter path."""

from unittest.mock import Mock, patch
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from pxr import Sdf, Usd, UsdGeom, UsdShade

from a100sim.scenes.materials import native_surface


class NativeMaterialTests(unittest.TestCase):
    def test_native_and_legacy_orm_weights_use_the_correct_texels(self):
        stage = Usd.Stage.CreateInMemory()
        mesh = UsdGeom.Mesh.Define(stage, "/mesh").GetPrim()
        mat = UsdShade.Material.Define(stage, "/mat")
        shader = UsdShade.Shader.Define(stage, "/mat/Surface")
        shader.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
        shader.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
        mat.CreateSurfaceOutput("mdl").ConnectToSource(shader.CreateOutput("out", Sdf.ValueTypeNames.Token))
        UsdShade.MaterialBindingAPI.Apply(mesh).Bind(mat)
        shader.CreateInput("enable_ORM_texture", Sdf.ValueTypeNames.Bool).Set(True)
        shader.CreateInput("RoughnessMultiplier", Sdf.ValueTypeNames.Float).Set(0.75)
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "orm.png"
            Image.new("RGB", (2, 2), (255, 192, 64)).save(path)
            shader.CreateInput("ORM_texture", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath(str(path)))
            legacy, _ = native_surface(mesh)
            def texel(surface, key):
                return float(np.asarray(surface["material"][key]["bitmap"]).flat[0])
            self.assertAlmostEqual(texel(legacy, "roughness"), 0.75 * 192 / 255)
            self.assertAlmostEqual(texel(legacy, "metallic"), 64 / 255)
            shader.CreateInput("reflection_roughness_texture_influence", Sdf.ValueTypeNames.Float).Set(0.25)
            shader.CreateInput("reflection_roughness_constant", Sdf.ValueTypeNames.Float).Set(0.5)
            shader.CreateInput("metallic_texture_influence", Sdf.ValueTypeNames.Float).Set(0.6)
            shader.CreateInput("metallic_constant", Sdf.ValueTypeNames.Float).Set(0.0)
            native, _ = native_surface(mesh)
            self.assertAlmostEqual(texel(native, "roughness"), 0.75 * 0.5 + 0.25 * 192 / 255)
            self.assertAlmostEqual(texel(native, "metallic"), 0.6 * 64 / 255)

    def test_preview_surface_returned_by_mdl_query_uses_preview_adapter(self):
        prim = Mock()
        shader = Mock()
        shader.GetIdAttr.return_value.Get.return_value = "UsdPreviewSurface"
        material = Mock()
        material.ComputeSurfaceSource.return_value = (shader, "")

        with patch("a100sim.scenes.materials.UsdShade.MaterialBindingAPI") as binding, patch(
            "a100sim.scenes.materials.read_usd_material", return_value={"type": "diffuse"}
        ) as read_preview:
            binding.return_value.ComputeBoundMaterial.return_value = (material, None)
            surface, emitter = native_surface(prim, vertex_color=True, channels=("metallic",))

        self.assertEqual(surface, {"type": "diffuse"})
        self.assertIsNone(emitter)
        read_preview.assert_called_once_with(prim, vertex_color=True, channels=("metallic",))
