"""`homerelay setup` picks models for this machine's hardware; `homerelay doctor` checks everything works.

Models are never shipped with homerelay: they're referenced by name and Ollama pulls them. Any Ollama
name works in config, including GGUFs straight from Hugging Face (`hf.co/<user>/<repo>:<quant>`).
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.request

import psutil

from . import config
from .engine import PAID_ENV, gpu_state, installed, ollama_up

# (min VRAM GB, orchestrator, light, thinker or None). The thinker is also gated on system RAM below.
PRESETS = {
    "standard": [
        (15, "qwen3:14b", "qwen3:8b", "qwen3:30b-a3b"),
        (10, "qwen3:8b", "qwen3:4b", None),
        (0, "qwen3:4b", "qwen3:1.7b", None),
    ],
    "uncensored": [
        (15, "huihui_ai/qwen3-abliterated:14b", "huihui_ai/qwen3-abliterated:8b",
         "huihui_ai/Qwen4-abliterated:35b-a3b-UD-IQ4_XS"),
        (10, "huihui_ai/qwen3-abliterated:8b", "huihui_ai/qwen3-abliterated:4b", None),
        (0, "huihui_ai/qwen3-abliterated:4b", "huihui_ai/qwen3-abliterated:1.7b", None),
    ],
}
# Rough VRAM each size needs at the configured context (weights + KV cache), in MiB.
VRAM_MIB = {"14b": 11200, "8b": 7400, "4b": 4500, "1.7b": 2600}
THINKER_MIN_RAM_GB = 30  # MoE thinkers spill experts into system RAM


def hardware():
    """Total VRAM (GB, 0 if no NVIDIA GPU) and system RAM (GB)."""
    vram = 0.0
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5)
        vram = int(out.stdout.split("\n")[0]) / 1024
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return vram, psutil.virtual_memory().total / 2**30


def choose(preset, vram, ram):
    """Config overrides for a preset on this hardware."""
    # Tiers are listed largest first and the last has min_vram 0, so one always matches.
    _, orch, light, thinker = next(row for row in PRESETS[preset] if vram >= row[0])
    size = lambda m: VRAM_MIB.get(m.rsplit(":", 1)[-1].lower(), 7400)  # noqa: E731
    return {
        "orchestrator": {"model": orch, "vram_mib": size(orch)},
        "orchestrator_light": {"model": light, "vram_mib": size(light)},
        "thinker": {"model": thinker if thinker and ram >= THINKER_MIN_RAM_GB else None},
    }


def pull(model):
    print(f"  pulling {model} …", flush=True)
    return subprocess.run(["ollama", "pull", model]).returncode == 0


def setup(preset, yes=False, pull_models=True):
    vram, ram = hardware()
    picks = choose(preset, vram, ram)
    models = [picks[t]["model"] for t in ("orchestrator", "orchestrator_light", "thinker") if picks[t]["model"]]
    print(f"Hardware: {vram:.0f} GB VRAM, {ram:.0f} GB RAM → preset '{preset}':")
    for tier in ("orchestrator", "orchestrator_light", "thinker"):
        print(f"  {tier:<19} {picks[tier]['model'] or '(none: not enough VRAM/RAM)'}")
    if not yes and input("Write this to your config and pull the models? [Y/n] ").strip().lower() not in ("", "y", "yes"):
        print("Cancelled.")
        return 1
    config.save_user(picks)
    print(f"Saved {config.USER_CONFIG}")
    if pull_models:
        if not shutil.which("ollama"):
            print("Ollama isn't on PATH. Install it from https://ollama.com, then run: homerelay setup --yes")
            return 1
        failed = [m for m in models if not installed(m) and not pull(m)]
        if failed:
            print(f"Failed to pull: {', '.join(failed)}")
            return 1
    print()
    return doctor()


# --- doctor -----------------------------------------------------------------------

def _run(cmd, timeout=20):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


def checks():
    """Yield (status, name, detail): status is 'ok', 'warn' or 'fail'."""
    cfg = config.load()
    yield ("ok" if sys.version_info >= (3, 10) else "fail"), "python", sys.version.split()[0]
    yield "ok", "config", str(config.USER_CONFIG) + ("" if config.USER_CONFIG.exists() else " (defaults; run setup)")

    up = ollama_up()
    yield ("ok" if up else "fail"), "ollama", cfg["ollama_url"] + ("" if up else " unreachable: install/start Ollama")
    for tier in ("orchestrator", "orchestrator_light", "thinker"):
        model = cfg[tier]["model"]
        if not model:
            yield "ok", tier, "(none)"
        elif up:
            have = installed(model)
            yield ("ok" if have else "fail"), tier, model + ("" if have else f" missing: ollama pull {model}")

    g = gpu_state()
    yield ("ok" if g else "warn"), "gpu", (f"{g['free'] / 1024:.1f} GB VRAM free" if g else
                                          "nvidia-smi not found: GPU-aware routing off, local models always used")

    claude = shutil.which("claude")
    if not claude:
        yield "warn", "claude", "Claude Code not found: claude worker/reviewer unavailable"
    else:
        code, out = _run([claude, "auth", "status"])
        try:
            auth = json.loads(out[out.index("{"):out.rindex("}") + 1])
        except ValueError:
            auth = {}
        sub = auth.get("loggedIn") and auth.get("authMethod") not in (None, "api_key", "apiKey")
        yield ("ok" if sub else "fail"), "claude", (f"logged in ({auth.get('authMethod')})" if sub else
                                                    "not logged in with a subscription: run `claude` and /login")

    codex = shutil.which("codex")
    if not codex:
        yield "warn", "codex", "Codex CLI not found: codex worker/reviewer unavailable"
    else:
        code, out = _run([codex, "login", "status"])
        chatgpt = "chatgpt" in out.lower()
        yield ("ok" if chatgpt else "fail"), "codex", ("logged in with ChatGPT" if chatgpt else
                                                       "not logged in with ChatGPT: run `codex login`")

    paid = [k for k in PAID_ENV if os.environ.get(k)]
    yield ("warn" if paid else "ok"), "paid APIs", (f"{', '.join(paid)} set; homerelay strips them from every call"
                                                     if paid else "no API keys in the environment")

    gw = cfg["gateway"]
    try:
        with urllib.request.urlopen(f"http://{gw['host']}:{gw['port']}/health", timeout=2) as r:
            yield ("ok" if json.load(r).get("ok") else "warn"), "gateway", f"{gw['host']}:{gw['port']}"
    except OSError:
        yield "warn", "gateway", "not running (optional: `homerelay gateway` for Claude Code offload)"


def doctor():
    marks = {"ok": "\033[32m✓\033[0m", "warn": "\033[33m!\033[0m", "fail": "\033[31m✗\033[0m"}
    failed = 0
    for status, name, detail in checks():
        failed += status == "fail"
        print(f" {marks[status]} {name:<19} {detail}")
    print("\nAll good." if not failed else f"\n{failed} problem(s) to fix.")
    return 1 if failed else 0
