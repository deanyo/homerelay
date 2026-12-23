"""homerig command line.

  homerig                  interactive chat (default)
  homerig ask "task"       one-shot answer to stdout
  homerig gateway          GPU-aware gateway in front of Ollama, speaking its API and OpenAI's (runs where the GPU is)
  homerig share            make the gateway reachable from your other devices over Tailscale
  homerig connect [URL]    use a GPU machine from here: registers Claude Code, prints settings for other apps
  homerig mcp              MCP server for Claude Code (Claude Code starts this itself)
  homerig status           what the GPU is doing, whether it would take work, and totals so far
  homerig pause [--for M]  stop all local work and unload models (optionally for M minutes)
  homerig resume           start taking work again
  homerig demo             find the errors in a sample log on your GPU, and check the answer
  homerig benchmark        five tasks with known answers: accuracy, speed, VRAM; saves a JSON report
  homerig setup            pick models for this hardware and pull them
  homerig doctor           check Ollama, models, logins, GPU and gateway
"""

import argparse
import os
import sys

from . import __version__


def main(argv=None):
    ap = argparse.ArgumentParser(prog="homerig", description="Use the GPU in your gaming PC from your laptop, "
                                 "with Claude Code or any app that talks to Ollama. Off the GPU when you play.")
    ap.add_argument("--version", action="version", version=f"homerig {__version__}")
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("chat", help="interactive chat (default)")
    ask = sub.add_parser("ask", help="one-shot answer to stdout")
    ask.add_argument("task", nargs="?", help="the task (omit to read stdin)")
    ask.add_argument("--review", choices=["auto", "always", "off"])
    ask.add_argument("--reviewer", choices=["claude", "codex", "both"])
    ask.add_argument("--cd", default=os.getcwd(), help="folder workers and reviewers may read")
    ask.add_argument("--local", action="store_true", help="uncensored mode: local models only")
    ask.add_argument("--when-busy", choices=["light", "cloud", "skip", "main"], help="what to do if the GPU is busy")
    sub.add_parser("gateway", help="run the GPU-aware gateway (on the GPU machine)")
    share = sub.add_parser("share", help="make the gateway reachable from your other devices (on the GPU machine)")
    share.add_argument("--host", help="share on this address instead of Tailscale, e.g. a LAN IP")
    share.add_argument("--yes", action="store_true", help="answer yes to questions (adding the firewall rule)")
    connect = sub.add_parser("connect", help="use a GPU machine from here and register homerig with Claude Code")
    connect.add_argument("url", nargs="?", help="the GPU machine, as printed by `homerig share`; omit for this computer")
    connect.add_argument("--token", help="the token printed by `homerig share`")
    connect.add_argument("--yes", action="store_true", help="answer yes to questions (registering with Claude Code)")
    mcp = sub.add_parser("mcp", help="MCP server for Claude Code (Claude Code starts this)")
    mcp.add_argument("--root", help="project folder files are read from (default: current folder)")
    sub.add_parser("status", help="what the GPU is doing and whether it would take work")
    pause = sub.add_parser("pause", help="stop local work and unload models")
    pause.add_argument("--for", dest="minutes", type=float, help="resume by itself after this many minutes")
    sub.add_parser("resume", help="start taking work again")
    sub.add_parser("demo", help="find the errors in a sample log on your GPU and check the answer")
    bench = sub.add_parser("benchmark", help="tasks with known answers: accuracy, speed and VRAM")
    bench.add_argument("--tasks", nargs="+", choices=["log", "bugs", "arch", "tests", "doc"])
    bench.add_argument("--repeat", type=int, default=1)
    bench.add_argument("--scale", type=int, default=1, help="make fixtures N times bigger (to see truncation)")
    bench.add_argument("--out", help="where to save the JSON report")
    setup = sub.add_parser("setup", help="pick models for this hardware and pull them")
    setup.add_argument("--preset", choices=["standard", "uncensored"], default="standard")
    setup.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    setup.add_argument("--no-pull", action="store_true", help="write config only")
    doc = sub.add_parser("doctor", help="check that everything works")
    doc.add_argument("--json", action="store_true", help="machine-readable output, for agents and bug reports")
    a = ap.parse_args(argv)

    if a.cmd == "mcp":  # stdout carries the protocol; nothing else may print to it
        from .mcp_server import main as mcp_main
        return mcp_main(a.root)
    if sys.stdout:  # None under pythonw (hidden autostart)
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles default to cp1252

    if a.cmd in (None, "chat"):
        from .ui import main as chat
        return chat()
    if a.cmd == "gateway":
        from .gateway import main as gateway
        return gateway()
    if a.cmd in ("share", "connect"):
        from . import remote
        remote.ASSUME_YES = a.yes
        return remote.share(a.host) if a.cmd == "share" else remote.connect(a.url, a.token)
    if a.cmd in ("status", "pause", "resume"):
        from . import remote
        return remote.status() if a.cmd == "status" else remote.pause(a.minutes) if a.cmd == "pause" else remote.resume()
    if a.cmd in ("demo", "benchmark"):
        from . import bench
        return bench.demo() if a.cmd == "demo" else bench.benchmark(a.tasks, a.repeat, a.scale, a.out)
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
