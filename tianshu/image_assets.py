"""Open renderer image maps without treating package members as OS paths."""
from io import BytesIO
from pathlib import Path

from pxr import Ar


def open_image_asset(path):
    """Read loose and package-relative images through their owning resolver."""
    if not Ar.IsPackageRelativePath(path):
        return Path(path).open("rb")
    asset = Ar.GetResolver().OpenAsset(Ar.ResolvedPath(path))
    if asset is None:
        raise ValueError(f"Cannot open packaged USD image: {path}")
    return BytesIO(asset.GetBuffer())
