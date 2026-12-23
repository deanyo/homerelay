"""GPU probes, one per vendor. The first backend whose tool is installed and answers wins.

probe() returns None (no supported GPU found) or a dict:
  name, vendor, tested, total/used/free (MiB), util (%), temp (°C or None), power (W or None)

Only backends marked tested=True have been checked on real hardware. docs/hardware.md lists what has been
tested and explains how to add or test a backend.
"""

import json
import shutil
import subprocess


def _run(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.stdout if p.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def _number(value):
    """float from tool output such as '63', '212.4 W' or '[N/A]'; None if there's no number."""
    try:
        return float(str(value).split()[0].strip("[]"))
    except (ValueError, IndexError):
        return None


def nvidia():
    out = _run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw",
                "--format=csv,noheader,nounits"])
    if not out:
        return None
    try:
        name, util, used, total, temp, power = [x.strip() for x in out.splitlines()[0].split(",")]
        used, total = int(used), int(total)
    except ValueError:
        return None
    return {"name": name, "util": int(_number(util) or 0), "used": used, "total": total, "free": total - used,
            "temp": _number(temp), "power": _number(power)}


def amd():
    """AMD on Linux through ROCm. Written from rocm-smi's documented JSON output; not yet tested on real hardware."""
    out = _run(["rocm-smi", "--showproductname", "--showmeminfo", "vram", "--showuse", "--showtemp", "--showpower",
                "--json"])
    if not out:
        return None
    try:
        card = next(v for k, v in json.loads(out).items() if k.startswith("card"))
        total = int(card["VRAM Total Memory (B)"]) // 2**20
        used = int(card["VRAM Total Used Memory (B)"]) // 2**20
    except (ValueError, KeyError, StopIteration, TypeError):
        return None
    pick = lambda word: next((_number(v) for k, v in card.items() if word in k.lower()), None)  # noqa: E731
    return {"name": card.get("Card Series") or card.get("Card series") or card.get("Card SKU") or "AMD GPU",
            "util": int(pick("gpu use") or 0), "used": used, "total": total, "free": total - used,
            "temp": pick("temperature"), "power": pick("power")}


# (vendor, tool that must be on PATH, probe, tested on real hardware)
BACKENDS = [
    ("nvidia", "nvidia-smi", nvidia, True),
    ("amd", "rocm-smi", amd, False),
]


def probe():
    for vendor, tool, fn, tested in BACKENDS:
        if shutil.which(tool):
            result = fn()
            if result:
                return {**result, "vendor": vendor, "tested": tested}
    return None
