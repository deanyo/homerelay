import json

from homerelay import gpu

NVIDIA = "NVIDIA GeForce RTX 4080 SUPER, 41, 9830, 16376, 63.5, 212.40\n"
NVIDIA_NA = "NVIDIA GeForce GTX 1650, 12, 1024, 4096, 55, [N/A]\n"

# Shape of `rocm-smi --showproductname --showmeminfo vram --showuse --showtemp --showpower --json`.
ROCM = json.dumps({"card0": {
    "Card Series": "Radeon RX 7900 XTX", "Card SKU": "D70701", "GPU use (%)": "37",
    "Temperature (Sensor edge) (C)": "61.0", "Current Socket Graphics Package Power (W)": "198.0",
    "VRAM Total Memory (B)": str(24 * 2**30), "VRAM Total Used Memory (B)": str(6 * 2**30)}})


def tools(monkeypatch, outputs):
    """Pretend exactly these tools are installed, each printing the given output."""
    monkeypatch.setattr(gpu.shutil, "which", lambda tool: tool if tool in outputs else None)
    monkeypatch.setattr(gpu, "_run", lambda cmd, timeout=5: outputs.get(cmd[0]))


def test_nvidia(monkeypatch):
    tools(monkeypatch, {"nvidia-smi": NVIDIA})
    g = gpu.probe()
    assert g == {"name": "NVIDIA GeForce RTX 4080 SUPER", "util": 41, "used": 9830, "total": 16376, "free": 6546,
                 "temp": 63.5, "power": 212.4, "vendor": "nvidia", "tested": True}


def test_nvidia_without_power_reading(monkeypatch):
    tools(monkeypatch, {"nvidia-smi": NVIDIA_NA})
    g = gpu.probe()
    assert g["power"] is None and g["free"] == 3072


def test_amd_is_marked_untested(monkeypatch):
    tools(monkeypatch, {"rocm-smi": ROCM})
    g = gpu.probe()
    assert g["vendor"] == "amd" and g["tested"] is False
    assert g["name"] == "Radeon RX 7900 XTX"
    assert (g["total"], g["used"], g["free"]) == (24576, 6144, 18432)
    assert (g["util"], g["temp"], g["power"]) == (37, 61.0, 198.0)


def test_no_tools_means_no_gpu(monkeypatch):
    tools(monkeypatch, {})
    assert gpu.probe() is None


def test_garbage_output_falls_through(monkeypatch):
    tools(monkeypatch, {"nvidia-smi": "something went wrong", "rocm-smi": ROCM})
    assert gpu.probe()["vendor"] == "amd"
