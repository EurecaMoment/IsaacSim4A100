"""Exercise render-only light opinions against a real OpenUSD stage."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))
sys.path.insert(0, str(root.parent / "a100"))


class RetainedLightTests(unittest.TestCase):
    def test_legacy_omnipbr_subidentifier_and_module_resolve_only_in_render_layer(self):
        try:
            from pxr import Sdf, Usd, UsdShade
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.retained_sessions import RetainedSessions, rtx_light_units

        stage = Usd.Stage.CreateInMemory()
        shader = UsdShade.Shader.Define(stage, "/Materials/Sofa/Surface")
        shader.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
        shader.GetPrim().CreateAttribute("info:mdl:sourceAsset:subIdentifier",
                                         Sdf.ValueTypeNames.String).Set("OmniPBR")
        color = shader.CreateInput("diffuse_texture", Sdf.ValueTypeNames.Asset)
        color.Set(Sdf.AssetPath("base_color.png"))
        shader.CreateInput("enable_ORM_texture", Sdf.ValueTypeNames.Bool).Set(True)
        shader.CreateInput("ORM_texture", Sdf.ValueTypeNames.Asset).Set(Sdf.AssetPath("orm.png"))
        shader.CreateInput("RoughnessMultiplier", Sdf.ValueTypeNames.Float).Set(0.75)
        shader.CreateInput("metallic_constant", Sdf.ValueTypeNames.Float).Set(1.0)
        native = UsdShade.Shader.Define(stage, "/Materials/Native/Surface")
        native.SetSourceAsset(Sdf.AssetPath("OmniPBR.mdl"), "mdl")
        native.SetSourceAssetSubIdentifier("OmniPBR", "mdl")
        native.CreateInput("metallic_texture_influence", Sdf.ValueTypeNames.Float).Set(0.4)
        self.assertIsNone(shader.GetSourceAssetSubIdentifier("mdl"))
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp)
            module = library / "OmniPBR.mdl"
            module.touch()
            sessions = RetainedSessions(library, Mock())
            with rtx_light_units(stage), patch.object(sessions, "mdl_library", return_value=library):
                self.assertEqual(sessions._resolve_omnipbr(stage), [str(shader.GetPath())])
                self.assertEqual(shader.GetSourceAssetSubIdentifier("mdl"), "OmniPBR")
                self.assertEqual(Path(shader.GetSourceAsset("mdl").resolvedPath).resolve(), module.resolve())
                self.assertEqual(color.Get().path, "base_color.png")
                self.assertEqual(shader.GetInput("reflection_roughness_texture_influence").Get(), 0.75)
                self.assertEqual(shader.GetInput("reflection_roughness_constant").Get(), 0.0)
                self.assertEqual(shader.GetInput("metallic_texture_influence").Get(), 1.0)
                self.assertEqual(shader.GetInput("metallic_constant").Get(), 0.0)
                self.assertIsNone(shader.GetInput("RoughnessMultiplier").Get())
                self.assertEqual(native.GetSourceAsset("mdl").path, "OmniPBR.mdl")
                self.assertAlmostEqual(native.GetInput("metallic_texture_influence").Get(), 0.4)
                self.assertFalse(stage.GetEditTarget().GetLayer().GetPrimAtPath(native.GetPath()))
        self.assertIsNone(shader.GetSourceAssetSubIdentifier("mdl"))
        self.assertEqual(shader.GetSourceAsset("mdl").path, "OmniPBR.mdl")
        self.assertEqual(shader.GetInput("RoughnessMultiplier").Get(), 0.75)
        self.assertEqual(shader.GetInput("metallic_constant").Get(), 1.0)

    def test_only_declared_linear_radiance_lights_convert_and_the_stage_is_restored(self):
        try:
            from pxr import Sdf, Usd, UsdLux
        except ImportError:
            self.skipTest("OpenUSD required")
        from server.retained_sessions import rtx_light_units

        stage = Usd.Stage.CreateInMemory()
        authored = UsdLux.DomeLight.Define(stage, "/Authored")
        marked = UsdLux.RectLight.Define(stage, "/Marked")
        for light in (authored, marked):
            light.CreateIntensityAttr(2.0)
        marked.GetPrim().CreateAttribute("benchforge:intensityUnit", Sdf.ValueTypeNames.String).Set("linear_radiance")
        original = stage.GetRootLayer().ExportToString()
        with rtx_light_units(stage):
            self.assertEqual(marked.GetIntensityAttr().Get(), 600)
            self.assertEqual(authored.GetIntensityAttr().Get(), 2)
        self.assertEqual(marked.GetIntensityAttr().Get(), 2)
        self.assertEqual(stage.GetRootLayer().ExportToString(), original)


if __name__ == "__main__":
    unittest.main()

