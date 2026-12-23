"""homerelay command line.

  homerelay                  interactive chat (default)
  homerelay ask "task"       one-shot answer to stdout
  homerelay gateway          GPU-aware OpenAI-compatible gateway for Claude Code offload
  homerelay setup            pick models for this hardware and pull them
  homerelay doctor           check Ollama, models, logins, GPU and gateway
"""

import argparse
import os
import sys

from . import __version__


def main(argv=None):
    ap = argparse.ArgumentParser(prog="homerelay", description="Local-first orchestration over Ollama, "
                                 "with your Claude/ChatGPT subscriptions as workers and reviewers.")
    ap.add_argument("--version", action="version", version=f"homerelay {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("chat", help="interactive chat (default)")
    ask = sub.add_parser("ask", help="one-shot answer to stdout")
    ask.add_argument("task", nargs="?", help="the task (omit to read stdin)")
    ask.add_argument("--review", choices=["auto", "always", "off"])
    ask.add_argument("--reviewer", choices=["claude", "codex", "both"])
    ask.add_argument("--cd", default=os.getcwd(), help="folder workers and reviewers may read")
    ask.add_argument("--local", action="store_true", help="uncensored mode: local models only")
    ask.add_argument("--when-busy", choices=["light", "cloud", "skip", "main"], help="what to do if the GPU is busy")
    sub.add_parser("gateway", help="run the GPU-aware gateway")
    setup = sub.add_parser("setup", help="pick models for this hardware and pull them")
    setup.add_argument("--preset", choices=["standard", "uncensored"], default="standard")
    setup.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    setup.add_argument("--no-pull", action="store_true", help="write config only")
    doc = sub.add_parser("doctor", help="check that everything works")
    doc.add_argument("--json", action="store_true", help="machine-readable output, for agents and bug reports")
    a = ap.parse_args(argv)
    if sys.stdout:  # None under pythonw (hidden autostart)
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252

    if a.cmd in (None, "chat"):
        from .ui import main as chat
        return chat()
    if a.cmd == "gateway":
        from .gateway import main as gateway
        return gateway()
    if a.cmd == "setup":
        from .setup_wizard import setup as run_setup
        return run_setup(a.preset, yes=a.yes, pull_models=not a.no_pull)
    if a.cmd == "doctor":
        from .setup_wizard import doctor
        return doctor(as_json=a.json)

    from .engine import Engine, models_used
    eng = Engine(a.cd, a.review)
    eng.local_only = a.local
    if a.when_busy:
        eng.when_busy = a.when_busy
    if a.reviewer:
        eng.reviewer = a.reviewer
    r = eng.ask(a.task or sys.stdin.read())
    print(r["answer"])
    for who, note in r["reviews"].items():
        print(f"\n--- review: {who} ---\n{note}")
    print(f"\n[{r['seconds']}s] " + " | ".join(models_used(r["trace"])), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
