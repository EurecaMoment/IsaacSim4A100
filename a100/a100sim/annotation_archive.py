"""Lossless native annotation archives with legacy NPZ compatibility."""

import io
from pathlib import Path
import shutil
import subprocess
from tempfile import NamedTemporaryFile
import zipfile


ZSTD = shutil.which("zstd")


def write_archive(path, arrays, *, use_zstd=False):
    import numpy as np

    use_zstd = bool(use_zstd and ZSTD)
    path = Path(str(path) + ".zst") if use_zstd else Path(path)

    def write(stream):
        method = zipfile.ZIP_STORED if use_zstd else zipfile.ZIP_DEFLATED
        with zipfile.ZipFile(stream, "w", compression=method, compresslevel=1) as archive:
            for name, array in arrays.items():
                with archive.open(name + ".npy", "w", force_zip64=True) as member:
                    np.lib.format.write_array(member, array, allow_pickle=False)

    with NamedTemporaryFile(dir=path.parent, prefix=".annotations-", delete=False) as output:
        temporary = Path(output.name)
        try:
            if use_zstd:
                with subprocess.Popen([ZSTD, "-1", "-q", "-c"], stdin=subprocess.PIPE, stdout=output) as encoder:
                    with encoder.stdin:
                        write(encoder.stdin)
                    if encoder.wait():
                        raise subprocess.CalledProcessError(encoder.returncode, encoder.args)
            else:
                write(output)
            output.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
    return str(path)


def load_archive(path):
    import numpy as np

    if Path(path).suffix == ".zst":
        raw = subprocess.check_output([ZSTD or "zstd", "-q", "-dc", "--", str(path)])
        return np.load(io.BytesIO(raw), allow_pickle=False)
    return np.load(path, allow_pickle=False)
