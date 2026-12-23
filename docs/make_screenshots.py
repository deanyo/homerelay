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
    workdir = "~/code/weather-station"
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
    c.print(Text.assemble(" ", *parts, ("  │  ", "#5c5c5c"), ("weather-station", "#8a8a8a"), ("  │  ", "#5c5c5c"),
                          ("cpu 18%  ram 21/32G", "#8a8a8a"), ("  │  ", "#5c5c5c"), (gpu, "#8a8a8a"), " ",
                          style="on #1c1c1c"))


def chat():
    c = console()
    ui.banner(Demo)
    prompt(c, "Why do the overnight temperature readings come out an hour off after midnight? Cite file:line.")
    c.rule(style="#2a2a2a")
    c.print("  [#e5c07b]⚠ GPU busy (3.1 GB VRAM free); using the light model[/]")
    ui.show_result({
        "answer": (
            "Readings are stamped in local time but grouped by UTC hour. **`logger/sample.py:42`** calls "
            "`datetime.now()`, while the hourly rollup in **`stats/rollup.py:118`** groups by `utcnow()`.\n\n"
            "Samples taken just after midnight local time land in the previous UTC hour. To fix it:\n\n"
            "1. Use `datetime.now(timezone.utc)` in `sample.py:42` and store UTC everywhere.\n"
            "2. Convert to local time only when drawing the dashboard (`web/charts.py:77`).\n"
            "3. Restart the logger afterwards: `rollup.py:131` caches the first bucket."),
        "reviews": {"claude:claude-opus": "VERDICT: REVISE\n\n1. The offset isn't always an hour; it changes with "
                                          "daylight saving.\n2. Misses the cached first bucket in `rollup.py:131`, "
                                          "so the fix doesn't apply until a restart."},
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
    chat()
    uncensored()
    doctor()
    print("wrote", ", ".join(p.name for p in OUT.glob("*.svg")))
