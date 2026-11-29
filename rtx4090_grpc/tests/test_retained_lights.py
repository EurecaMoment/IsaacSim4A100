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
        self.assertIsNone(shader.GetSourceAssetSubIdentifier("mdl"))
        self.assertEqual(shader.GetSourceAsset("mdl").path, "OmniPBR.mdl")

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

