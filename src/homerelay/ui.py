"""homerelay interactive UI: a Claude-CLI-style terminal chat over the engine."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import psutil
from prompt_toolkit import PromptSession
from prompt_toolkit.completion import Completer, PathCompleter, WordCompleter
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table

from . import engine
from .config import CONFIG, LOGS
from .engine import Engine, models_used, ollama_up
from .stats import Sampler

console = Console(highlight=False)
ACCENT = "#d97757"
STATE = LOGS / "ui_state.json"
MAX_RECENT = 9

TOOLBAR_STYLE = Style.from_dict({
    "bottom-toolbar": "noreverse bg:#1c1c1c #8a8a8a",
    "bottom-toolbar.text": "",
    "tb.accent": f"{ACCENT} bold",
    "tb.warn": "#e5c07b",
    "tb.bad": "#e06c75 bold",
    "tb.ok": "#98c379",
    "tb.dim": "#5c5c5c",
    "tb.badge": "bg:#e06c75 #1c1c1c bold",
})

COMMANDS = {
    "/cd": "change folder: /cd <path> · /cd (recent list) · /cd 2 · /cd pick",
    "/uncensored": "toggle uncensored mode: local models only, no reviews, nothing leaves the PC",
    "/review": "/review = review last answer now · /review auto|always|off",
    "/reviewer": "who reviews: claude | codex | both",
    "/worker": "preferred worker for delegated jobs: claude | codex",
    "/busy": "when the GPU is busy: light (smaller model) | cloud | skip (don't answer) | main (slow)",
    "/stats": "PC resources, loaded models, disks",
    "/quota": "subscription status · /quota reset",
    "/trace": "step-by-step detail of the last turn",
    "/clear": "forget the conversation",
    "/exit": "quit",
}
ARGS = {"/review": ["auto", "always", "off"], "/reviewer": ["claude", "codex", "both"],
        "/worker": ["claude", "codex"], "/quota": ["reset"], "/cd": ["pick"], "/busy": list(engine.WHEN_BUSY)}


# --- State ------------------------------------------------------------------------

def load_state():
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(eng):
    LOGS.mkdir(parents=True, exist_ok=True)
    recent = [eng.workdir] + [d for d in load_state().get("recent_dirs", []) if d != eng.workdir]
    STATE.write_text(json.dumps({
        "workdir": eng.workdir, "recent_dirs": recent[:MAX_RECENT], "review_mode": eng.review_mode,
        "reviewer": eng.reviewer, "worker": CONFIG["default_worker"], "uncensored": eng.local_only, "when_busy": eng.when_busy,
    }, indent=1), encoding="utf-8")


def short(model):
    return model.split("/")[-1]


def tilde(path):
    home = str(Path.home())
    return "~" + path[len(home):] if path.lower().startswith(home.lower()) else path


# --- Completion -------------------------------------------------------------------

class RelayCompleter(Completer):
    """Commands, their arguments, and folder names after /cd (relative to the current folder)."""

    def __init__(self, eng):
        self.eng = eng
        self.paths = PathCompleter(only_directories=True, expanduser=True, get_paths=lambda: [eng.workdir])

    def get_completions(self, document, complete_event):
        text = document.text_before_cursor
        if not text.startswith("/"):
            return
        if " " not in text:
            yield from WordCompleter(list(COMMANDS), meta_dict=COMMANDS, sentence=True).get_completions(document, complete_event)
            return
        cmd, arg = text.split(" ", 1)
        if cmd == "/cd" and arg not in ARGS["/cd"]:
            yield from self.paths.get_completions(Document(arg, len(arg)), complete_event)
        if cmd in ARGS:
            yield from WordCompleter(ARGS[cmd]).get_completions(Document(arg, len(arg)), complete_event)


# --- Rendering ----------------------------------------------------------------------

def banner(eng):
    o, light = (short(CONFIG[k]["model"]) for k in ("orchestrator", "orchestrator_light"))
    think = f" [dim]· think[/] {short(CONFIG['thinker']['model'])}" if CONFIG["thinker"]["model"] else ""
    console.print()
    console.print(f"  [bold {ACCENT}]✻ homerelay[/]  [dim]{tilde(eng.workdir)}[/]")
    console.print(f"  [dim]local[/] {o} [dim]→[/] {light} [dim]when the GPU is busy[/]{think}")
    console.print(f"  [dim]cloud[/] claude {CONFIG['claude']['worker_model']}/{CONFIG['claude']['review_model']}"
                  f" [dim]·[/] codex {CONFIG['codex']['worker_model'] or engine.codex_default_model()}"
                  f"/{CONFIG['codex']['review_model'] or 'default'} [dim]· subscriptions only[/]")
    if eng.local_only:
        console.print("  [bold #e06c75]UNCENSORED[/] [dim]local models only · no reviews · nothing leaves this PC[/]")
    console.print("  [dim]/help · /cd · /uncensored · /stats · Alt+Enter for a new line[/]")
    console.print()


def route_label(sampler, when_busy="light"):
    """Which model the next turn will use, following the gpu.when_busy setting."""
    g = sampler.gpu_state()
    main = short(CONFIG["orchestrator"]["model"]).split(":")[-1]
    if g is None:
        return "?"
    if engine.fits("orchestrator", g):
        return main
    if when_busy in ("skip", "cloud"):
        return when_busy
    if when_busy == "main":
        return f"{main} (slow)"
    if engine.fits("orchestrator_light", g):
        return short(CONFIG["orchestrator_light"]["model"]).split(":")[-1]
    return "cloud"


def meter(text, value, warn, bad):
    """Toolbar value coloured by how close it is to its limit."""
    tag = "tb.bad" if value >= bad else "tb.warn" if value >= warn else "tb.dim"
    return f"<{tag}>{text}</{tag}>"


def toolbar(eng, sampler):
    def render():
        s = sampler.snap
        parts = []
        if eng.local_only:
            parts.append("<tb.badge> UNCENSORED </tb.badge>")
        else:
            parts.append(f"<tb.accent>review {eng.review_mode}</tb.accent><tb.dim>·{eng.reviewer}</tb.dim>")
            parts.append(" ".join(f"<tb.ok>{p}</tb.ok>" if m is None else f"<tb.bad>{p} {m}m</tb.bad>"
                                  for p, m in eng.quota.status().items()))
        parts.append(Path(eng.workdir).name or eng.workdir)
        if s:
            cpu, used, total = s["cpu"], s["ram_used"], s["ram_total"]
            parts.append("cpu " + meter(f"{cpu:.0f}%", cpu, 70, 90)
                         + "  ram " + meter(f"{used:.0f}/{total:.0f}G", used / total * 100, 80, 92))
            g = s.get("gpu")
            if g:
                vram = f"{g['used'] / 1024:.1f}/{g['total'] / 1024:.0f}G"
                parts.append("gpu " + meter(f"{g['util']}%", g["util"], 70, 95)
                             + "  vram " + meter(vram, g["used"] / g["total"] * 100, 85, 95)
                             + ("  " + meter(f"{g['temp']:.0f}°C", g["temp"], 75, 83) if g.get("temp") is not None else "")
                             + f"  <tb.dim>→</tb.dim> {route_label(sampler, eng.when_busy)}")
        return HTML(" " + "  <tb.dim>│</tb.dim>  ".join(parts) + " ")
    return render


def show_result(r):
    console.print()
    console.print(Markdown(r["answer"]))
    for who, note in r["reviews"].items():
        revise = "VERDICT: REVISE" in note.upper()
        label = f"{'⟲ revised after review' if revise else '✓ passed review'} · {who.split(':')[-1]}"
        console.print(Panel(Markdown(note), title=f"[{'#e5c07b' if revise else '#98c379'}]{label}[/]",
                            title_align="left", border_style="#3a3a3a", padding=(0, 1)))
    steps = " · ".join(s.split(": ", 1)[1] if ": " in s else s for s in models_used(r["trace"]))
    console.print(f"[dim]  {r['seconds']}s · {steps}[/]")
    console.print()


def show_trace(r):
    if not r:
        console.print("[dim]  nothing yet[/]")
        return
    t = Table(box=None, padding=(0, 2), show_header=False)
    for step in r["trace"]:
        if "failed" in step:
            t.add_row("[#e06c75]✗[/]", step["step"], step.get("provider", ""), f"[dim]{step['failed'][:90]}[/]")
        else:
            t.add_row("[#98c379]✓[/]", step["step"], short(step["model"]), f"[dim]{step['s']}s[/]")
    console.print(t)


def show_stats(sampler, when_busy="light"):
    s = sampler.snap
    if not s:
        console.print("[dim]  sampling…[/]")
        return
    t = Table(box=None, padding=(0, 2), show_header=False)
    t.add_row("[dim]cpu[/]", f"{s['cpu']:.0f}%  [dim]({psutil.cpu_count()} threads)[/]")
    t.add_row("[dim]ram[/]", f"{s['ram_used']:.1f} / {s['ram_total']:.1f} GB")
    g = s.get("gpu")
    if g:
        extra = "".join(f"  {v:.0f}{unit}" for v, unit in ((g.get("temp"), "°C"), (g.get("power"), " W")) if v is not None)
        untested = "" if g.get("tested", True) else f"  [#e5c07b]({g['vendor']} backend, untested)[/]"
        t.add_row("[dim]gpu[/]", f"{g['name']}  {g['util']}%{extra}{untested}")
        nxt = route_label(sampler, when_busy)
        t.add_row("[dim]vram[/]", f"{g['used'] / 1024:.1f} / {g['total'] / 1024:.1f} GB  [dim](next turn → {nxt})[/]")
    for m in s.get("models") or []:
        on_gpu = m.get("size_vram", 0) / max(m.get("size", 1), 1) * 100
        t.add_row("[dim]loaded[/]", f"{short(m['name'])}  {m.get('size', 0) / 2**30:.1f} GB  [dim]{on_gpu:.0f}% on GPU[/]")
    if not s.get("models"):
        t.add_row("[dim]loaded[/]", "[dim]no models in memory[/]")
    for drive in ("C:\\", "D:\\"):
        if os.path.exists(drive):
            du = shutil.disk_usage(drive)
            t.add_row(f"[dim]{drive[:2]}[/]", f"{du.free / 2**30:.0f} GB free of {du.total / 2**30:.0f} GB")
    console.print(t)


# --- Commands ---------------------------------------------------------------------

def pick_folder(initial):
    import tkinter as tk
    from tkinter import filedialog
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    folder = filedialog.askdirectory(initialdir=initial, title="homerelay: choose a folder")
    root.destroy()
    return folder


def change_dir(arg, eng):
    recent = load_state().get("recent_dirs", [])
    if not arg:
        if not recent:
            console.print(f"[dim]  {eng.workdir}  ·  /cd <path> or /cd pick[/]")
        for i, d in enumerate(recent, 1):
            here = "  [#98c379]← current[/]" if d == eng.workdir else ""
            console.print(f"  [dim]{i}[/]  {tilde(d)}{here}")
        return
    if arg == "pick":
        arg = pick_folder(eng.workdir)
        if not arg:
            return
    elif arg.isdigit() and 1 <= int(arg) <= len(recent):
        arg = recent[int(arg) - 1]
    p = Path(arg.strip('"')).expanduser()
    p = p if p.is_absolute() else Path(eng.workdir) / p
    if not p.is_dir():
        console.print(f"[#e06c75]  not a folder: {p}[/]")
        return
    eng.workdir = str(p.resolve())
    save_state(eng)
    console.print(f"[dim]  folder →[/] {tilde(eng.workdir)}")


def command(line, eng, last, sampler):
    parts = line.split(maxsplit=1)
    cmd, arg = parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")
    if cmd in ("/exit", "/quit"):
        raise EOFError
    if cmd == "/help":
        t = Table(box=None, padding=(0, 2), show_header=False)
        for c, d in COMMANDS.items():
            t.add_row(f"[{ACCENT}]{c}[/]", f"[dim]{d}[/]")
        console.print(t)
        console.print("[dim]  Enter sends · Alt+Enter new line · Tab completes commands and folders[/]")
    elif cmd == "/cd":
        change_dir(arg, eng)
    elif cmd in ("/uncensored", "/local"):
        eng.local_only = not eng.local_only
        save_state(eng)
        if eng.local_only:
            console.print("  [bold #e06c75]UNCENSORED on[/] [dim]local models only · no reviews or cloud workers · "
                          "if the GPU is busy it runs slowly instead of falling back to the cloud[/]")
        else:
            console.print(f"  [dim]uncensored off · review {eng.review_mode} ({eng.reviewer})[/]")
    elif cmd == "/review" and arg in ARGS["/review"]:
        eng.review_mode = arg
        save_state(eng)
        console.print(f"[dim]  review → {arg}[/]")
    elif cmd == "/review" and not arg:
        if eng.local_only:
            console.print("[#e5c07b]  reviews are off in uncensored mode[/]")
            return last
        with console.status(f"[{ACCENT}]reviewing the last answer…[/]", spinner="dots"):
            r = eng.review_last()
        if r is None:
            console.print("[dim]  nothing to review yet[/]")
            return last
        show_result(r)
        return r
    elif cmd == "/reviewer" and arg in ARGS["/reviewer"]:
        eng.reviewer = arg
        save_state(eng)
        console.print(f"[dim]  reviewer → {arg}[/]")
    elif cmd == "/busy" and arg in ARGS["/busy"]:
        eng.when_busy = arg
        save_state(eng)
        console.print(f"[dim]  when the GPU is busy → {arg}[/]")
    elif cmd == "/busy":
        console.print(f"[dim]  when the GPU is busy: {eng.when_busy} · /busy light | cloud | skip | main[/]")
    elif cmd == "/worker" and arg in ARGS["/worker"]:
        CONFIG["default_worker"] = arg
        save_state(eng)
        console.print(f"[dim]  worker → {arg}[/]")
    elif cmd == "/stats":
        show_stats(sampler, eng.when_busy)
    elif cmd == "/quota":
        if arg == "reset":
            eng.quota.reset()
        for p, m in eng.quota.status().items():
            console.print(f"  {p:<7}" + ("[#98c379]available[/]" if m is None else f"[#e5c07b]benched, retry in ~{m} min[/]"))
    elif cmd == "/trace":
        show_trace(last)
    elif cmd == "/clear":
        eng.history.clear()
        console.clear()
        banner(eng)
    else:
        console.print("[#e06c75]  unknown command[/] [dim]· /help[/]")
    return last


# --- Main -------------------------------------------------------------------------

def start_ollama():
    """Best-effort start of the Ollama server for this platform."""
    try:
        if sys.platform == "win32":
            exe = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama app.exe"
            if exe.exists():
                # Via explorer: launched as a child of another process, the tray app never starts its server.
                subprocess.Popen(["explorer.exe", str(exe)])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", "Ollama"])
        elif shutil.which("ollama"):
            subprocess.Popen(["ollama", "serve"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except OSError:
        pass


def ensure_ollama():
    if ollama_up():
        return True
    with console.status("starting Ollama…", spinner="dots"):
        start_ollama()
        for _ in range(30):
            time.sleep(1)
            if ollama_up():
                return True
    console.print("[#e06c75]  Ollama isn't running and couldn't be started. Start it, then try again.[/]")
    return False


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    os.system("")  # enable ANSI on older Windows consoles
    status = None

    def on_event(kind, msg):
        if kind == "warn":
            console.print(f"  [#e5c07b]⚠ {msg}[/]")
        if status:
            status.update(f"[{ACCENT}]{msg}[/]")

    st = load_state()
    # Last folder wins, then config's default_workdir, then wherever we were launched.
    workdir = next((d for d in (st.get("workdir"), CONFIG.get("default_workdir")) if d and Path(d).is_dir()),
                   os.getcwd())
    eng = Engine(workdir, review=st.get("review_mode"), on_event=on_event)
    eng.reviewer = st.get("reviewer", eng.reviewer)
    eng.local_only = st.get("uncensored", False)
    eng.when_busy = st.get("when_busy", eng.when_busy)
    CONFIG["default_worker"] = st.get("worker", CONFIG["default_worker"])
    sampler = Sampler()

    console.clear()
    banner(eng)
    if not ensure_ollama():
        input("press Enter to close")
        return

    kb = KeyBindings()

    @kb.add("escape", "enter")
    def _(event):
        event.current_buffer.insert_text("\n")

    @kb.add("enter")
    def _(event):
        buf = event.current_buffer
        if buf.complete_state and buf.complete_state.current_completion:
            buf.apply_completion(buf.complete_state.current_completion)  # Enter accepts a highlighted completion
        else:
            buf.validate_and_handle()

    LOGS.mkdir(parents=True, exist_ok=True)
    session = PromptSession(history=FileHistory(str(LOGS / "prompt_history")), key_bindings=kb,
                            multiline=True, completer=RelayCompleter(eng), complete_while_typing=True,
                            bottom_toolbar=toolbar(eng, sampler), refresh_interval=2, style=TOOLBAR_STYLE,
                            prompt_continuation="  ")
    last = None
    while True:
        try:
            colour = "#e06c75" if eng.local_only else ACCENT
            line = session.prompt(HTML(f'<style fg="{colour}"><b>❯</b></style> ')).strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not line:
            continue
        try:
            if line.startswith("/"):
                last = command(line, eng, last, sampler)
                continue
            console.print(Rule(style="#2a2a2a"))
            with console.status(f"[{ACCENT}]thinking…[/]", spinner="dots") as s:
                status = s
                last = eng.ask(line)
            status = None
            show_result(last)
        except EOFError:
            break
        except KeyboardInterrupt:
            status = None
            console.print("[dim]  interrupted[/]")
        except engine.GpuSkipped as e:
            status = None
            console.print(f"  [#e5c07b]⚠ {e}[/]")
            console.print("  [dim]/busy light, cloud or main to answer anyway[/]")
        except engine.GpuStall as e:
            status = None
            console.print(f"  [#e5c07b]⚠ {e}[/]\n  [dim]close the game, or turn /uncensored off so a subscription can take the turn[/]")
        except Exception as e:  # keep the session alive on any single-turn failure
            status = None
            console.print(f"  [#e06c75]error: {e}[/]")
    save_state(eng)
    console.print("[dim]  bye[/]")


if __name__ == "__main__":
    main()
