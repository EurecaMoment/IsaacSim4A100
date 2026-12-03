"""Select a physical NVIDIA or Iluvatar GPU for the matching deployment."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any


def classify_gpu(name: str, compute_capability: str) -> str | None:
    """Route SM 8.0 to the CUDA adapter and known RT hardware to native RTX."""
    if name.startswith("Iluvatar TG-V200"):
        return "tianshu"
    if compute_capability == "8.0":
        return "cuda"
    normalized = name.upper()
    if "RTX" in normalized or re.search(r"\b(?:L4|L40S?|A10G?|A16|A40)\b", normalized):
        return "rtx"
    return None


def read_gpus(backend: str = "auto") -> list[dict[str, Any]]:
    """Prefer the existing NVIDIA inventory and query COREX directly on TG hosts."""
    fields = "index,uuid,name,driver_version,memory.total,memory.used"
    def query(binary, columns, env=None):
        return subprocess.run([binary, "--query-gpu=" + columns, "--format=csv,noheader,nounits"],
                              capture_output=True, text=True, check=True, timeout=10, env=env)
    corex = Path(os.environ.get("COREX_ROOT", "/usr/local/corex"))
    ix = shutil.which("ixsmi") or str(corex / "bin/ixsmi")
    iluvatar = backend == "tianshu"
    if not iluvatar:
        try:
            result = query("nvidia-smi", fields + ",compute_cap")
        except FileNotFoundError:
            if not Path(ix).is_file():
                raise ValueError("Neither nvidia-smi nor the COREX ixsmi GPU inventory is installed")
            iluvatar = True
    if iluvatar:
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = str(corex / "lib64") + os.pathsep + env.get("LD_LIBRARY_PATH", "")
        result = query(ix, fields + ",pci.bus_id", env)
    devices = []
    for row in csv.reader(io.StringIO(result.stdout), skipinitialspace=True):
        pci = None
        if iluvatar and len(row) == 7:
            pci = row.pop().strip()
            row.append("")  # COREX does not expose an NVIDIA SM architecture.
        if len(row) != 7:
            raise ValueError("Unexpected GPU inventory format")
        index, uuid, name, driver, total, used, capability = (value.strip() for value in row)
        devices.append({"index": int(index), "uuid": uuid, "name": name, "driver": driver, "compute_capability": capability,
                        "memory_total_mib": int(total), "memory_used_mib": int(used),
                        **({"pci": pci} if pci else {})})
    if not devices:
        raise ValueError("No GPUs were reported")
    return devices


def select_gpu(devices: list[dict[str, Any]], selection: str, backend: str = "auto") -> dict[str, Any]:
    """Select one physical GPU and refuse unsupported or contradictory automatic routing."""
    if backend not in {"auto", "cuda", "rtx", "tianshu"}:
        raise ValueError("ISAACSIM_BACKEND must be auto, cuda, rtx or tianshu")
    if selection == "auto":
        allowed = {"rtx", "cuda", "tianshu"} if backend == "auto" else {backend}
        candidates = [device for device in devices if classify_gpu(device["name"], device["compute_capability"]) in allowed]
        if not candidates:
            raise ValueError("No recognized GPU is available; select a physical index and backend explicitly")
        device = min(candidates, key=lambda item: (item["memory_used_mib"], item["index"]))
    else:
        matches = [device for device in devices if selection in {str(device["index"]), device["uuid"]}
                   or (device.get("pci") and selection.lower() == device["pci"].lower())]
        if len(matches) > 1:
            raise ValueError(f"GPU identity {selection!r} is shared by multiple devices; select a physical index or PCI ID")
        if len(matches) != 1:
            raise ValueError(f"Physical GPU {selection!r} was not found")
        device = matches[0]
    known_backend = classify_gpu(device["name"], device["compute_capability"])
    if (known_backend == "tianshu" and backend not in {"auto", "tianshu"}) or (
        backend == "tianshu" and known_backend != "tianshu"
    ):
        raise ValueError(f"The tianshu backend requires a supported Iluvatar GPU; selected {device['name']} ({backend})")
    if backend == "cuda" and known_backend != "cuda":
        raise ValueError(f"The CUDA adapter requires SM 8.0; {device['name']} reports {device['compute_capability']}")
    if known_backend == "cuda" and backend == "rtx":
        raise ValueError(f"{device['name']} has no RT cores; select the cuda backend")
    if backend == "auto" and known_backend is None:
        raise ValueError(f"Unknown RT capability for {device['name']}; set ISAACSIM_BACKEND=rtx or cuda explicitly")
    return {**device, "backend": known_backend if backend == "auto" else backend,
            "detection": ("compute_capability" if known_backend == "cuda" else "model_table")
            if backend == "auto" else "explicit_override"}


def main() -> None:
    """Print the selected GPU as JSON or safely quoted shell assignments."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gpu", default=os.environ.get("ISAAC_GPU", "auto"))
    parser.add_argument("--backend", choices=["auto", "cuda", "rtx", "tianshu"],
                        default=os.environ.get("ISAACSIM_BACKEND", "auto"))
    parser.add_argument("--format", choices=["json", "shell"], default="json")
    args = parser.parse_args()
    try:
        if os.environ.get("CUDA_VISIBLE_DEVICES"):
            raise ValueError("Unset CUDA_VISIBLE_DEVICES and select a physical GPU with ISAAC_GPU")
        device = select_gpu(read_gpus(args.backend), args.gpu, args.backend)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"GPU detection failed: {exc}\n")
    if args.format == "json":
        print(json.dumps(device, ensure_ascii=False, indent=2))
    else:
        for field in ("index", "uuid", "name", "driver", "backend", "compute_capability", "pci"):
            if field not in device:
                continue
            print(f"export ISAACSIM_GPU_{field.upper()}={shlex.quote(str(device[field]))}")


if __name__ == "__main__":
    main()
