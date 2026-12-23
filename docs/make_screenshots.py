"""Render the README screenshots as SVGs from the real UI code, using made-up sample data.

    python docs/make_screenshots.py

The models, folders and stats shown are samples, so nothing personal ends up in the images. Re-run after UI changes.
"""

import os
import sys
import tempfile
from pathlib import Path

os.environ["HOMERELAY_HOME"] = tempfile.mkdtemp()  # shipped defaults only, never the local user's config
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rich.console import Console  # noqa: E402
from rich.text import Text  # noqa: E402
from rich.theme import Theme  # noqa: E402

from homerelay import engine, ui  # noqa: E402
from homerelay.config import CONFIG  # noqa: E402

OUT = Path(__file__).resolve().parent
WIDTH = 124
ACCENT = ui.ACCENT


class Demo:
    workdir = "~/code/dungeon-idle"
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


def toolbar(c, uncensored=False, gpu="gpu 97%  vram 14.6/16G  71°C  → cloud"):
    left = (" UNCENSORED ", "bold #1c1c1c on #e06c75") if uncensored else ("review auto", f"bold {ACCENT}")
    parts = [left] if uncensored else [left, ("·claude", "#5c5c5c"), ("  │  ", "#5c5c5c"),
                                       ("claude codex", "#98c379")]
    c.print(Text.assemble(" ", *parts, ("  │  ", "#5c5c5c"), ("dungeon-idle", "#8a8a8a"), ("  │  ", "#5c5c5c"),
                          ("cpu 18%  ram 21/32G", "#8a8a8a"), ("  │  ", "#5c5c5c"), (gpu, "#8a8a8a"), " ",
                          style="on #1c1c1c"))


def chat():
    c = console()
    ui.banner(Demo)
    prompt(c, "Where is the save file written, and what happens on load if the JSON is corrupt? Cite file:line.")
    c.rule(style="#2a2a2a")
    c.print("  [#e5c07b]⚠ GPU busy (3.1 GB VRAM free); using the light model[/]")
    ui.show_result({
        "answer": (
            "The save is written to `user://save.json` by **`scripts/save_state.gd:307`**, via a temp file "
            "and an atomic rename.\n\n"
            "On a corrupt load (`save_state.gd:754`):\n\n"
            "1. The bad file is quarantined as `save.json.corrupted-<ts>`.\n"
            "2. `.bak`, `.bak.2` and `.bak.3` are tried newest-first; future-schema files are skipped.\n"
            "3. If nothing loads, a placeholder character is returned and **saving it is refused** "
            "(`save_state.gd:581`), so a bad load can't overwrite your real progress."),
        "reviews": {"claude:claude-opus": "VERDICT: REVISE\n\n1. Missing the actual save path.\n"
                                          "2. Claims quarantined files are kept forever; retention cleanup "
                                          "deletes them (`save_state.gd:667`)."},
        "revised": True, "seconds": 41.8,
        "trace": [{"step": "orchestrator", "model": "qwen3:8b", "s": 3.1},
                  {"step": "worker", "model": "claude-sonnet", "s": 21.2},
                  {"step": "review", "model": "claude-opus", "s": 14.9},
                  {"step": "orchestrator", "model": "qwen3:8b", "s": 2.6}],
    })
    toolbar(c)
    c.save_svg(str(OUT / "chat.svg"), title="homerelay")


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
    c.save_svg(str(OUT / "uncensored.svg"), title="homerelay · uncensored")


def doctor():
    c = console()
    c.print("[dim]$[/] homerelay doctor")
    rows = [("ok", "python", "3.13.1"), ("ok", "config", "~/.config/homerelay/config.json"),
            ("ok", "ollama", "http://127.0.0.1:11434"), ("ok", "orchestrator", "qwen3:14b"),
            ("ok", "orchestrator_light", "qwen3:8b"), ("ok", "thinker", "qwen3:30b-a3b"),
            ("ok", "gpu", "13.2 GB VRAM free"), ("ok", "claude", "logged in (claude.ai)"),
            ("ok", "codex", "logged in with ChatGPT"), ("ok", "paid APIs", "no API keys in the environment"),
            ("warn", "gateway", "not running (optional: `homerelay gateway` for Claude Code offload)")]
    marks = {"ok": "[#98c379]✓[/]", "warn": "[#e5c07b]![/]"}
    for status, name, detail in rows:
        c.print(f" {marks[status]} {name:<19} {detail}")
    c.print("\nAll good.")
    c.save_svg(str(OUT / "doctor.svg"), title="homerelay doctor")


if __name__ == "__main__":
    chat()
    uncensored()
    doctor()
    print("wrote", ", ".join(p.name for p in OUT.glob("*.svg")))
