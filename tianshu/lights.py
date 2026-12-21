"""Read authored USD lighting into COREX light and linear HDR buffers."""
from functools import lru_cache
from pathlib import Path
import re
import numpy as np
from pxr import Ar, UsdLux

from tianshu.image_assets import open_image_asset

def radiance_pixels(path):
    """Decode Radiance RGBE scanlines without clipping HDR values."""
    container = Ar.SplitPackageRelativePathOuter(path)[0] if Ar.IsPackageRelativePath(path) else path
    try:
        stat = Path(container).stat()
    except OSError:
        # Custom Ar resolvers need not expose a filesystem-backed container.
        with open_image_asset(path) as source:
            return _decode_radiance(source, path)
    return _cached_radiance(path, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))


@lru_cache(maxsize=1)
def _cached_radiance(path, version):
    # Trajectory frames often rebuild stage geometry while sharing one environment.
    with open_image_asset(path) as source:
        pixels = _decode_radiance(source, path)
    pixels.setflags(write=False)
    return pixels


def _decode_radiance(source, path):
    if not source.readline().startswith(b"#?"):
        raise ValueError(f"Invalid Radiance image: {path}")
    header = []
    while True:
        line = source.readline()
        if not line:
            raise ValueError(f"Missing Radiance resolution: {path}")
        if not line.strip():
            break
        header.append(line.strip())
    if b"FORMAT=32-bit_rle_rgbe" not in header:
        raise ValueError(f"Unsupported Radiance encoding: {path}")
    resolution = source.readline().decode("ascii").strip()
    match = re.fullmatch(r"([+-])Y (\d+) ([+-])X (\d+)", resolution)
    if not match:
        raise ValueError(f"Unsupported Radiance axes: {resolution}")
    height, width = int(match[2]), int(match[4])
    rgbe = np.empty((height, width, 4), np.uint8)
    for row in range(height):
        start = source.read(4)
        if len(start) != 4:
            raise ValueError(f"Truncated Radiance scanline: {path}")
        if start[:2] != b"\x02\x02" or start[2] & 128 or width < 8 or width > 32767:
            raw = start + source.read(width * 4 - 4)
            if len(raw) != width * 4:
                raise ValueError(f"Truncated Radiance pixels: {path}")
            rgbe[row] = np.frombuffer(raw, np.uint8).reshape(width, 4)
            continue
        if start[2] * 256 + start[3] != width:
            raise ValueError(f"Radiance scanline width mismatch: {path}")
        for channel in range(4):
            offset = 0
            while offset < width:
                packet = source.read(1)
                if not packet:
                    raise ValueError(f"Truncated Radiance run: {path}")
                count = packet[0]
                if count > 128:
                    count -= 128
                    value = source.read(1)
                    if not value or offset + count > width:
                        raise ValueError(f"Invalid Radiance run: {path}")
                    rgbe[row, offset:offset + count, channel] = value[0]
                else:
                    values = source.read(count)
                    if not count or len(values) != count or offset + count > width:
                        raise ValueError(f"Invalid Radiance literal: {path}")
                    rgbe[row, offset:offset + count, channel] = np.frombuffer(values, np.uint8)
                offset += count
    if match[1] == "+":
        rgbe = rgbe[::-1]
    if match[3] == "-":
        rgbe = rgbe[:, ::-1]
    pixels = np.ones((height, width, 4), np.float32)
    pixels[:, :, :3] = np.ldexp(rgbe[:, :, :3].astype(np.float32), rgbe[:, :, 3:4].astype(np.int32) - 136)
    pixels[rgbe[:, :, 3] == 0, :3] = 0
    if not np.isfinite(pixels).all():
        raise ValueError(f"Nonfinite Radiance pixels: {path}")
    return pixels

class Lighting:
    def __init__(self):
        self.ambient = np.zeros(3)
        self.lights = []
        self.images = []
        self.records = []

    def add(self, prim, matrix):
        if not prim.HasAPI(UsdLux.LightAPI):
            return
        light = UsdLux.LightAPI(prim)
        energy = (np.array(light.GetColorAttr().Get(), dtype=float)
                  * light.GetIntensityAttr().Get() * 2 ** light.GetExposureAttr().Get())
        if light.GetEnableColorTemperatureAttr().Get():
            energy *= UsdLux.BlackbodyTemperatureAsRgb(light.GetColorTemperatureAttr().Get())
        shadow = UsdLux.ShadowAPI(prim).GetShadowEnableAttr().Get()
        casts_shadow = float(True if shadow is None else shadow)
        axes = matrix[:3, :3].copy()
        axes /= np.linalg.norm(axes, axis=1)[:, None]
        record = {"path": str(prim.GetPath()), "type": prim.GetTypeName(),
                  "radiance": energy.tolist(), "cast_shadows": bool(casts_shadow)}
        if prim.IsA(UsdLux.DomeLight):
            dome = UsdLux.DomeLight(prim)
            texture = dome.GetTextureFileAttr().Get()
            if texture and texture.path:
                if dome.GetTextureFormatAttr().Get() not in ("latlong", "automatic"):
                    raise ValueError(f"Unsupported dome format on {prim.GetPath()}")
                path = texture.resolvedPath
                if not path:
                    raise ValueError(f"Unresolved dome texture on {prim.GetPath()}")
                pixels = radiance_pixels(path)
                offset = sum(image.shape[0] * image.shape[1] for image in self.images)
                self.images.append(pixels)
                height, width = pixels.shape[:2]
                self.lights.append([*axes[0], *energy, *axes[1], *axes[2],
                                    3, casts_shadow, 0, offset, width, height])
                record.update(texture=str(path), resolution=[width, height],
                              min_radiance=float(pixels[:, :, :3].min()),
                              max_radiance=float(pixels[:, :, :3].max()),
                              world_axes=axes.tolist())
            else:
                self.ambient += energy
        elif prim.IsA(UsdLux.DistantLight):
            angle = UsdLux.DistantLight(prim).GetAngleAttr().Get()
            self.lights.append([*axes[2], *energy, *([0] * 6), 1, casts_shadow, np.deg2rad(angle) / 2, 0, 0, 0])
            record["angle_degrees"] = angle
        elif prim.IsA(UsdLux.RectLight):
            rect = UsdLux.RectLight(prim)
            edge_u = matrix[0, :3] * rect.GetWidthAttr().Get()
            edge_v = matrix[1, :3] * rect.GetHeightAttr().Get()
            area = np.linalg.norm(np.cross(edge_u, edge_v))
            normalized = bool(light.GetNormalizeAttr().Get())
            record.update(area=float(area), normalized=normalized)
            if area > 0:
                weight = energy if normalized else energy * area
                self.lights.append([*matrix[3, :3], *weight, *edge_u, *edge_v,
                                    2, casts_shadow, 0, 0, 0, 0])
        elif prim.IsA(UsdLux.SphereLight):
            self.lights.append([*matrix[3, :3], *energy, *([0] * 6), 0, casts_shadow, 0, 0, 0, 0])
        else:
            raise ValueError(f"Unsupported COREX light {prim.GetTypeName()} at {prim.GetPath()}")
        self.records.append(record)

    def arrays(self):
        lights = np.ascontiguousarray(self.lights, dtype=np.float32).reshape(-1, 18)
        images = np.concatenate([p.reshape(-1, 4) for p in self.images]) if self.images else np.empty((0, 4), np.float32)
        return lights, np.ascontiguousarray(images, np.float32)
