"""Render the README screenshots as SVGs from the real UI code, using made-up sample data.

    python docs/make_screenshots.py

The models, folders and stats shown are samples, so nothing personal ends up in the images. Re-run after UI changes.
"""

import os
import re
import sys
import tempfile
from pathlib import Path

os.environ["HOMERIG_HOME"] = tempfile.mkdtemp()  # shipped defaults only, never the local user's config
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rich.console import Console  # noqa: E402
from rich.text import Text  # noqa: E402
from rich.theme import Theme  # noqa: E402

from homerig import engine, ui  # noqa: E402
from homerig.config import CONFIG  # noqa: E402

OUT = Path(__file__).resolve().parent
WIDTH = 124
ACCENT = ui.ACCENT


class Demo:
    workdir = "~/code/shop-api"
    local_only = False


# Sample values instead of anything read from this machine (paths, the local Codex config).
ui.tilde = lambda path: path
engine.codex_default_model = lambda: "default"


def console():
    c = Console(record=True, width=WIDTH, force_terminal=True, color_system="truecolor",
                theme=Theme({"markdown.code": "#e5c07b"}))
    ui.console = c
    return c


def prompt(c, text, colour=ACCENT):
    c.print(Text.assemble(("❯ ", f"bold {colour}"), text))


def sized(path):
    """Give the SVG its real size: with only a viewBox, a standalone view (GitHub's file page) draws it at 300x150."""
    p = Path(path)
    s = p.read_text(encoding="utf-8")
    s = re.sub(r'viewBox="0 0 ([\d.]+) ([\d.]+)"',
               lambda m: f'viewBox="0 0 {m[1]} {m[2]}" width="{round(float(m[1]))}" height="{round(float(m[2]))}"', s, count=1)
    p.write_text(s, encoding="utf-8")


def toolbar(c, uncensored=False, gpu="gpu 97%  vram 14.6/16G  71°C  → cloud"):
    left = (" UNCENSORED ", "bold #1c1c1c on #e06c75") if uncensored else ("review auto", f"bold {ACCENT}")
    parts = [left] if uncensored else [left, ("·claude", "#5c5c5c"), ("  │  ", "#5c5c5c"),
                                       ("claude codex", "#98c379")]
    c.print(Text.assemble(" ", *parts, ("  │  ", "#5c5c5c"), ("shop-api", "#8a8a8a"), ("  │  ", "#5c5c5c"),
                          ("cpu 18%  ram 21/32G", "#8a8a8a"), ("  │  ", "#5c5c5c"), (gpu, "#8a8a8a"), " ",
                          style="on #1c1c1c"))


def laptop():
    """The README's first image: a laptop using the gaming PC's GPU, then the PC stepping aside for a game."""
    c = console()
    sh = lambda cmd: c.print(Text.assemble(("~ $ ", "#8a8a8a"), (cmd, "bold #ece9e2")))  # noqa: E731
    base = "http://gaming-pc:11435"
    sh("homerig connect gaming-pc")
    c.print(f"Connected to {base}: NVIDIA GeForce RTX 4080 SUPER, 14.5 GB free.\n")
    c.print("Registered. Start a new Claude Code session and ask it to use homerig.\n")
    c.print("Other apps on this computer can use it too.\n")
    c.print("  Apps that talk to Ollama (the ollama command, Open WebUI, Continue, Zed):")
    c.print(f"    [{ACCENT}]export OLLAMA_HOST={base}[/]    [dim](add it to your shell profile to keep it)[/]\n")
    c.print("  Apps that take an OpenAI-compatible server (Aider, LibreChat, Open WebUI):")
    c.print(f"    base URL [{ACCENT}]{base}/v1[/], model homerig, API key anything\n")
    # A real answer from qwen3 14B through the gateway (2026-12-23), asked exactly as shown.
    sh("ollama run homerig --think=false 'Why does ^(a+)+$ hang on aaaaaaaaaaaaaaaaaaaaaab? Two sentences.'")
    c.print("The regex `^(a+)+$` hangs on `aaaaaaaaaaaaaaaaaaaaab` because it tries to match the entire string with "
            "multiple repetitions of `a+`, leading to excessive backtracking. The presence of `b` at the end causes the "
            "engine to repeatedly adjust the number of `a`s matched, resulting in a significant slowdown.\n",
            markup=False, highlight=False)
    c.print("[dim]  ... you start a game on the PC ...[/]\n")
    why = "a game is running (Cyberpunk2077.exe), so homerig is staying off the GPU"
    sh("ollama run homerig --think=false 'Write a regex for one or more a that cannot backtrack.'")
    c.print(f"[#e06c75]Error: 503 Service Unavailable: {why}[/]")
    sh("homerig status")
    # The real status command, fed what the gateway reports while the game runs.
    import contextlib
    import io

    from homerig import config, mcp_server, remote
    config.CONFIG["remote"] = {"url": base, "token": None}
    replies = {"/health": {"version": "0.1.0", "state": "gaming", "games": ["Cyberpunk2077.exe"], "policy": "gaming_first",
                           "route": None, "reason": why,
                           "gpu": {"name": "NVIDIA GeForce RTX 4080 SUPER", "free": 6350, "total": 16376, "util": 97}},
               "/stats": {"requests": 0}}
    mcp_server.request = lambda path, body=None, timeout=10: (200, replies[path])
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        remote.status()
    first, rest = out.getvalue().split("\n", 1)
    c.print(first, style=ACCENT, markup=False, highlight=False)
    c.print(rest.rstrip(), markup=False, highlight=False)
    c.save_svg(str(OUT / "laptop.svg"), title="homerig on a laptop")
    sized(OUT / "laptop.svg")


def chat():
    c = console()
    ui.banner(Demo)
    prompt(c, "Users get a 500 instead of the login page when their session expires. Why? Cite file:line.")
    c.rule(style="#2a2a2a")
    c.print("  [#e5c07b]⚠ GPU busy (3.1 GB VRAM free); using the light model[/]")
    ui.show_result({
        "answer": (
            "An expired token crashes the auth middleware. "
            "**`auth/middleware.py:58`** calls `jwt.decode()` without catching `ExpiredSignatureError`, so the "
            "error reaches the catch-all handler in **`app/errors.py:21`**, which answers 500.\n\n"
            "To fix it:\n\n"
            "1. Catch `jwt.ExpiredSignatureError` at `middleware.py:58` and clear the session cookie.\n"
            "2. Answer 401, which `web/api.ts:34` already turns into a redirect to /login.\n"
            "3. Add a test with an expired token. `tests/test_auth.py` only covers a missing one."),
        "reviews": {"claude:claude-opus": "VERDICT: REVISE\n\n1. `middleware.py:71` decodes the refresh token the "
                                          "same way and has the same bug.\n2. Only redirect page loads. An API "
                                          "call should get the 401 as JSON."},
        "revised": True, "seconds": 41.8,
        "trace": [{"step": "orchestrator", "model": "qwen3:8b", "s": 3.1},
                  {"step": "worker", "model": "claude-sonnet", "s": 21.2},
                  {"step": "review", "model": "claude-opus", "s": 14.9},
                  {"step": "orchestrator", "model": "qwen3:8b", "s": 2.6}],
    })
    toolbar(c)
    c.save_svg(str(OUT / "chat.svg"), title="homerig")
    sized(OUT / "chat.svg")


def uncensored():
    c = console()
    Demo.local_only = True
    ui.banner(Demo)
    prompt(c, "/uncensored", "#e06c75")
    c.print("  [bold #e06c75]UNCENSORED on[/] [dim]local models only · no reviews or cloud workers · "
            "if the GPU is busy it runs slowly instead of falling back to the cloud[/]")
    prompt(c, "/stats", "#e06c75")
    c.print("  [dim]cpu   [/]  18%  [dim](16 threads)[/]")
    c.print("  [dim]ram   [/]  21.3 / 32.0 GB")
    c.print("  [dim]gpu   [/]  NVIDIA GeForce RTX 4080  41%  63°C  212 W")
    c.print("  [dim]vram  [/]  9.8 / 16.0 GB  [dim](next turn → 14b)[/]")
    c.print(f"  [dim]loaded[/]  {CONFIG['orchestrator']['model']}  9.4 GB  [dim]100% on GPU[/]")
    c.print()
    toolbar(c, uncensored=True, gpu="gpu 41%  vram 9.8/16G  63°C  → 14b")
    c.save_svg(str(OUT / "uncensored.svg"), title="homerig · uncensored")
    sized(OUT / "uncensored.svg")


def doctor():
    c = console()
    c.print("[dim]$[/] homerig doctor")
    rows = [("ok", "python", "3.13.1"), ("ok", "config", "~/.config/homerig/config.json"),
            ("ok", "ollama", "http://127.0.0.1:11434"), ("ok", "orchestrator", "qwen3:14b"),
            ("ok", "orchestrator_light", "qwen3:8b"), ("ok", "thinker", "qwen3:30b-a3b"),
            ("ok", "gpu", "13.2 GB VRAM free"), ("ok", "claude", "logged in (claude.ai)"),
            ("ok", "codex", "logged in with ChatGPT"), ("ok", "paid APIs", "no API keys in the environment"),
            ("warn", "gateway", "not running (optional: `homerig gateway` for Claude Code offload)")]
    marks = {"ok": "[#98c379]✓[/]", "warn": "[#e5c07b]![/]"}
    for status, name, detail in rows:
        c.print(f" {marks[status]} {name:<19} {detail}")
    c.print("\nAll good.")
    c.save_svg(str(OUT / "doctor.svg"), title="homerig doctor")
    sized(OUT / "doctor.svg")


if __name__ == "__main__":
    laptop()
    chat()
    uncensored()
    doctor()
    print("wrote", ", ".join(p.name for p in OUT.glob("*.svg")))
