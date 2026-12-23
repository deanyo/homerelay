"""Games, pauses and policies: who gets the GPU."""

import json
import time

import pytest

from homerig import arbiter, engine, gateway
from homerig.engine import Engine, GpuSkipped

ROOMY = {"free": 13000, "util": 5, "ours": {}}  # enough VRAM for the main model


def playing(monkeypatch, *names):
    monkeypatch.setattr(arbiter, "scan_games", lambda: list(names))
    monkeypatch.setitem(arbiter._scan, "at", 0.0)


def policy(monkeypatch, name):
    monkeypatch.setitem(arbiter.CONFIG["gpu"], "policy", name)


@pytest.fixture(autouse=True)
def quiet_gateway(monkeypatch):
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)


def test_idle_gpu_runs_the_main_model():
    model, _ = gateway.plan("homerig", ROOMY)
    assert model == gateway.CONFIG["orchestrator"]["model"]
    assert arbiter.assess(ROOMY)["state"] == "idle"


def test_gaming_first_refuses_even_with_free_vram(monkeypatch):
    playing(monkeypatch, "Wow.exe")
    model, why = gateway.plan("homerig", ROOMY)
    assert model is None and "Wow.exe" in why and "do this task yourself" in why.lower()


def test_balanced_treats_a_game_as_busy(monkeypatch):
    policy(monkeypatch, "balanced")
    playing(monkeypatch, "Wow.exe")
    model, keep = gateway.plan("homerig", ROOMY)
    assert model == gateway.CONFIG["orchestrator_light"]["model"]
    assert keep == gateway.CONFIG["gpu"]["keep_alive_busy"]


def test_performance_ignores_games(monkeypatch):
    policy(monkeypatch, "performance")
    playing(monkeypatch, "Wow.exe")
    assert gateway.plan("homerig", ROOMY)[0] == gateway.CONFIG["orchestrator"]["model"]


def test_sustained_load_from_something_else_counts_as_busy():
    for _ in range(3):
        verdict = arbiter.assess({"free": 13000, "util": 95, "ours": {}})
    assert verdict["state"] == "busy" and verdict["yield"]


def test_our_own_load_is_not_someone_else():
    arbiter.generating.set()
    try:
        for _ in range(3):
            verdict = arbiter.assess({"free": 13000, "util": 95, "ours": {}})
    finally:
        arbiter.generating.clear()
    assert not verdict["yield"]


def test_a_game_counts_until_recover_s_has_passed(monkeypatch):
    playing(monkeypatch, "game.exe")
    now = time.time()
    assert arbiter.games(now)[1]
    monkeypatch.setattr(arbiter, "scan_games", lambda: [])
    assert arbiter.games(now + 10) == ([], True)   # closed 10s ago: still yielding
    assert arbiter.games(now + 31) == ([], False)  # past recover_s (30s): back to work


def test_pause_refuses_and_expires(monkeypatch):
    arbiter.pause()
    assert gateway.plan("homerig", ROOMY)[0] is None
    arbiter.resume()
    assert gateway.plan("homerig", ROOMY)[0]
    arbiter.pause(minutes=1)
    data = json.loads(arbiter.PAUSE_FILE.read_text())
    data["until"] = time.time() - 1
    arbiter.PAUSE_FILE.write_text(json.dumps(data))
    assert arbiter.paused() is None


@pytest.mark.parametrize("name,path,expected", [
    ("Wow.exe", r"C:\Program Files (x86)\World of Warcraft\_forever_\Wow.exe", True),
    ("eldenring.exe", r"D:\SteamLibrary\steamapps\common\ELDEN RING\Game\eldenring.exe", True),
    ("wallpaper64.exe", r"C:\Steam\steamapps\common\wallpaper_engine\wallpaper64.exe", False),
    ("RiotClientServices.exe", r"C:\Riot Games\Riot Client\RiotClientServices.exe", False),
    ("steam.exe", r"C:\Program Files (x86)\Steam\steam.exe", False),
    ("code.exe", None, False),
])
def test_game_detection(name, path, expected):
    assert arbiter.is_game(name, path) is expected


def test_chat_skips_or_goes_to_cloud_while_gaming(monkeypatch):
    playing(monkeypatch, "Wow.exe")
    monkeypatch.setattr(engine, "gpu_state", lambda: ROOMY)
    eng = Engine(".")
    tier, why = eng.pick_tier()
    assert tier is None and "Wow.exe" in why  # a subscription is available
    eng.local_only = True
    with pytest.raises(GpuSkipped):
        eng.pick_tier()


def test_should_stop_only_under_gaming_first(monkeypatch):
    playing(monkeypatch, "Wow.exe")
    assert "Wow.exe" in arbiter.should_stop()
    policy(monkeypatch, "balanced")
    assert arbiter.should_stop() is None


def test_load_while_an_ollama_model_is_loaded_is_not_someone_else():
    """Found while benchmarking: another Ollama client's load made the gateway unload that client's model."""
    for _ in range(3):
        verdict = arbiter.assess({"free": 6000, "util": 98, "ours": {"qwen3:14b": 10000}})
    assert not verdict["yield"] and verdict["state"] == "loaded"
