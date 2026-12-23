"""Who gets the GPU right now: your game or homerig.

assess() combines three signals into one verdict:
  pause     `homerig pause` writes a file; while it's there, nothing local runs.
  games     a running process named in gpu.games, or one installed under a folder in gpu.game_folders.
  load      GPU utilisation, counted only while homerig itself isn't generating.

gpu.policy decides what a busy GPU means:
  performance   only free VRAM matters; games and load are ignored
  balanced      a game or heavy load counts as busy, and gpu.when_busy decides (light model, cloud, skip or main)
  gaming_first  a game or heavy load means stay off: refuse new work, stop work in progress and unload models

A game counts as gone only after gpu.recover_s without one, so a loading screen or a relaunch doesn't flap.
Free VRAM is checked separately, per model, by engine.fits().
"""

import json
import statistics
import threading
import time
from collections import deque

import psutil

from .config import CONFIG, HOME

POLICIES = ("performance", "balanced", "gaming_first")
PAUSE_FILE = HOME / "paused"
SCAN_EVERY_S = 5

generating = threading.Event()  # set while this process runs a local generation, so its load isn't "someone else"
_lock = threading.Lock()
_scan = {"at": 0.0, "games": [], "last_seen": 0.0}
_load = deque(maxlen=3)  # utilisation samples taken while we weren't generating


def policy():
    p = CONFIG["gpu"].get("policy", "gaming_first")
    return p if p in POLICIES else "gaming_first"


# --- pause ------------------------------------------------------------------------

def paused():
    """Why local work is paused, or None. A pause with an end time lifts by itself."""
    try:
        data = json.loads(PAUSE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if data.get("until") and time.time() > data["until"]:
        PAUSE_FILE.unlink(missing_ok=True)
        return None
    return data.get("reason") or "paused"


def pause(minutes=None):
    until = time.time() + min(float(minutes), 7 * 24 * 60) * 60 if minutes and float(minutes) > 0 else None
    reason = "paused with `homerig pause`" + (time.strftime(" until %H:%M", time.localtime(until)) if until else "")
    HOME.mkdir(parents=True, exist_ok=True)
    PAUSE_FILE.write_text(json.dumps({"since": time.time(), "until": until, "reason": reason}), encoding="utf-8")
    return reason


def resume():
    PAUSE_FILE.unlink(missing_ok=True)


# --- games ------------------------------------------------------------------------

def _norm(path):
    return path.replace("\\", "/").lower()


def is_game(name, path):
    gcfg = CONFIG["gpu"]
    name = (name or "").lower()
    if name in {n.lower() for n in gcfg.get("ignore", [])}:
        return False
    if name in {n.lower() for n in gcfg.get("games", [])}:
        return True
    path = _norm(path or "")
    return bool(path) and any(_norm(f) in path for f in gcfg.get("game_folders", []))


def scan_games():
    found = set()
    for p in psutil.process_iter(["name", "exe"]):
        try:
            if is_game(p.info.get("name"), p.info.get("exe")):
                found.add(p.info["name"])
        except (psutil.Error, TypeError):
            continue
    return sorted(found)


def games(now=None):
    """(games running now, still counts as gaming). The process list is scanned at most every few seconds."""
    now = now or time.time()
    with _lock:
        if now - _scan["at"] >= SCAN_EVERY_S:
            _scan["at"], _scan["games"] = now, scan_games()
            if _scan["games"]:
                _scan["last_seen"] = now
        recent = bool(_scan["last_seen"]) and now - _scan["last_seen"] < CONFIG["gpu"].get("recover_s", 30)
        return list(_scan["games"]), bool(_scan["games"]) or recent


# --- verdict ----------------------------------------------------------------------

def assess(g):
    """What the GPU is doing and what homerig may do about it.

    g is engine.gpu_state() (None when there are no readings). Returns a dict:
      state       paused | gaming | busy | unknown | loaded | idle
      yield       True: run nothing locally (and stop what's running)
      busy        True: treat the GPU as busy, so gpu.when_busy applies even if the main model would fit
      reason      one sentence for people and agents, or None
    """
    pol, games_now, gaming = policy(), *games()
    out = {"policy": pol, "games": games_now, "yield": False, "busy": False, "reason": None}
    why = paused()
    if why:
        return {**out, "state": "paused", "yield": True, "reason": f"homerig is {why}"}
    # Load counts as someone else's only when no Ollama model is loaded: otherwise it's most likely Ollama itself,
    # serving the chat UI or another client, and treating that as busy would unload the model mid-answer.
    # Games are caught by process instead.
    if g is not None and not generating.is_set():
        _load.append(0 if g["ours"] else g["util"])
    busy = bool(_load) and statistics.median(_load) >= CONFIG["gpu"]["busy_util_pct"]
    if gaming:
        state = "gaming"
        detail = f"a game is running ({', '.join(games_now)})" if games_now else "a game closed moments ago"
    elif busy:
        state = "busy"
        detail = f"the GPU is busy with something else ({g['util'] if g else '?'}% load)"
    else:
        state = "unknown" if g is None else ("loaded" if g["ours"] else "idle")
        return {**out, "state": state, "reason": "no GPU readings; going by running games only" if g is None else None}
    out["state"] = state
    if pol == "gaming_first":
        return {**out, "yield": True, "reason": f"{detail}, so homerig is staying off the GPU"}
    if pol == "balanced":
        return {**out, "busy": True, "reason": f"{detail}, so homerig is going easy on the GPU"}
    return {**out, "reason": detail}


def should_stop():
    """Checked during generation: stop now so a game that just started gets the GPU."""
    if paused():
        return "homerig was paused"
    if policy() == "gaming_first":
        games_now, gaming = games()
        if gaming:
            return f"a game started ({', '.join(games_now) or 'just now'}), so homerig stopped to give it the GPU"
    return None
