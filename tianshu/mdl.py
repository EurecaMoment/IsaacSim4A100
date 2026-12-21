"""Lower the authored OmniPBR and UE4 MDL material families to COREX PBR inputs."""

from pathlib import Path

import numpy as np
from PIL import Image
from pxr import Ar, UsdGeom, UsdShade

from tianshu.image_assets import open_image_asset


def input_value(shader, name, default=None):
    socket = shader.GetInput(name)
    value = socket.Get() if socket else None
    return default if value is None else value


def texture_file(shader, name):
    value = input_value(shader, name)
    if not value:
        return None
    path = value.resolvedPath or value.path
    if not Ar.IsPackageRelativePath(path) and not Path(path).is_file():
        raise ValueError(f"Missing MDL texture {name} on {shader.GetPath()}: {path}")
    return path


def image_pixels(path):
    with open_image_asset(path) as stream, Image.open(stream) as source:
        return np.array(source.convert("RGBA"), dtype=np.uint8, order="C", copy=True)


def register_texture(textures, key, pixels=None):
    if key not in textures:
        pixels = image_pixels(key) if pixels is None else np.ascontiguousarray(pixels, dtype=np.uint8)
        offset = sum(data.size // 4 for _, data in textures.values())
        textures[key] = ((offset, pixels.shape[1], pixels.shape[0]), pixels)
    return textures[key][0]


def texture_slot(out, textures, slot, path):
    if path:
        out["maps"][:, slot, :] = register_texture(textures, path)


def color_mask_texture(shader, base, textures):
    """Evaluate the exported MI_DoorA tint lerps at the source texture resolution."""
    colors = [tuple(input_value(shader, name, (1, 1, 1, 1))[:3])
              for name in ("Color04", "Color01", "Color02", "Color03")]
    if all(np.allclose(color, colors[0], rtol=0, atol=0) for color in colors):
        return base, colors[0]
    mask = texture_file(shader, "ColorMask")
    if not mask:
        raise ValueError(f"MI_DoorA requires ColorMask on {shader.GetPath()}")
    key = ("MI_DoorA", base, mask, tuple(colors))
    if key not in textures:
        pixels = image_pixels(base)
        mask_pixels = image_pixels(mask)
        if pixels.shape[:2] != mask_pixels.shape[:2]:
            raise ValueError("MI_DoorA tint and base textures need matching texel grids")
        rgb = pixels[:, :, :3].astype(np.float32) / 255
        rgb = np.where(rgb <= .04045, rgb / 12.92, ((rgb + .055) / 1.055) ** 2.4)
        tint = np.broadcast_to(np.asarray(colors[0], np.float32), rgb.shape).copy()
        for channel, color in enumerate(colors[1:]):
            weight = mask_pixels[:, :, channel:channel+1].astype(np.float32) / 255
            tint += (np.asarray(color) - tint) * weight
        rgb = np.maximum(rgb * tint, 0)
        rgb = np.where(rgb <= .0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - .055)
        pixels[:, :, :3] = np.rint(rgb.clip(0, 1) * 255).astype(np.uint8)
        register_texture(textures, key, pixels)
    return key, (1, 1, 1)


def apply_mdl_material(prim, out, per_corner, textures):
    material = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
    shader = material.ComputeSurfaceSource("mdl")[0] if material else None
    if not shader:
        return False
    family = shader.GetPrim().GetAttribute("info:mdl:sourceAsset:subIdentifier").Get()
    # ComputeSurfaceSource can return a universal PreviewSurface for an absent mdl context.
    if not family:
        return False
    supported = {"OmniPBR", "MI_Props", "MI_DoorA", "MI_Clock", "MI_TrashCan", "MI_DoorEntrance_glass"}
    if family not in supported:
        raise ValueError(f"Unsupported authored MDL material {family} at {shader.GetPath()}")
    primvars = UsdGeom.PrimvarsAPI(prim)
    if family == "OmniPBR":
        albedo = texture_file(shader, "diffuse_texture")
        orm = texture_file(shader, "ORM_texture") if input_value(shader, "enable_ORM_texture", False) else None
        normal = texture_file(shader, "normalmap_texture")
        out["colors"] = input_value(shader, "diffuse_color_constant", (1, 1, 1))
        out["metallic"] = input_value(shader, "metallic_texture_influence" if orm else "metallic_constant", 1 if orm else 0)
        out["roughness"] = input_value(shader, "reflection_roughness_texture_influence" if orm else "reflection_roughness_constant", 1 if orm else .5)
        out["normal_scale"] = input_value(shader, "bump_factor", 1.)
        out["normal_mode"] = 1
        if input_value(shader, "enable_emission", False):
            out["emission"] = np.asarray(input_value(shader, "emissive_color", (0, 0, 0))) * input_value(shader, "emissive_intensity", 1.)
            texture_slot(out, textures, 3, texture_file(shader, "emissive_color_texture"))
        if input_value(shader, "enable_opacity", False):
            out["opacity"] = input_value(shader, "opacity_constant", 1.)
            out["alpha_cutoff"] = input_value(shader, "opacity_threshold", 0.)
            out["transmission"] = 1. if int(input_value(shader, "opacity_mode", 0)) != 1 else 0.
    else:
        albedo = texture_file(shader, "BaseColor")
        orm = texture_file(shader, "AO_R_Rough_G_Metallic_B_")
        normal = texture_file(shader, "Normal")
        out["colors"] = input_value(shader, "Color", (1, 1, 1, 1))[:3]
        out["metallic"] = 1.
        out["roughness"] = input_value(shader, "RoughnessMultiplier", 1.)
        # OmniUe4Base reconstructs normal Z from XY and negates texture tangent V.
        out["normal_mode"] = 2
        if family == "MI_DoorA":
            if albedo:
                albedo, tint = color_mask_texture(shader, albedo, textures)
                out["colors"] = tint
        if family == "MI_Clock":
            emission = np.array(input_value(shader, "EmissionColor", (0, 0, 0, 0))[:3], copy=True)
            emission *= input_value(shader, "EmissionIntensity", 2.) * 2560.
            out["emission"] = emission
            if orm:
                key = ("MI_Clock_emission", orm)
                if key not in textures:
                    pixels = image_pixels(orm)
                    pixels[:, :, :3] = pixels[:, :, 3:4]
                    register_texture(textures, key, pixels)
                out["maps"][:, 3, :] = textures[key][0]
        if family == "MI_TrashCan":
            out["alpha_cutoff"] = .3333
        if family == "MI_DoorEntrance_glass":
            out["opacity"] = input_value(shader, "Opacity_Multiply", 1.)
            out["opacity_add"] = input_value(shader, "Opacity_Add", 0.)
            out["alpha_cutoff"] = 1. / 255
            out["transmission"] = 1.
            out["specular"] = input_value(shader, "Specular", .5)
    for slot, path in enumerate((albedo, orm, normal)):
        if path:
            if isinstance(path, tuple):
                out["maps"][:, slot, :] = textures[path][0]
            else:
                texture_slot(out, textures, slot, path)
    if any(path is not None for path in (albedo, orm, normal)):
        uv = per_corner(primvars.GetPrimvar("st"))
        if family == "OmniPBR":
            scale = input_value(shader, "texture_scale", (1, 1))
            angle = np.deg2rad(input_value(shader, "texture_rotate", 0.))
            rotation = np.array([[np.cos(angle), np.sin(angle)], [-np.sin(angle), np.cos(angle)]])
            uv = (uv * scale) @ rotation + input_value(shader, "texture_translate", (0, 0))
        out["uv"] = uv
    return True
