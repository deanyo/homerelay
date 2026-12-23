import subprocess

import pytest

from homerig import engine, gateway
from homerig.engine import Engine, GpuSkipped
from homerig.engine import run_codex as real_run_codex

BUSY = {"free": 9000, "util": 97, "ours": {}}  # too little room for the main model, enough for the light one
FULL = {"free": 500, "util": 99, "ours": {}}   # no room for either


@pytest.fixture(autouse=True)
def vram_only(monkeypatch):
    """These tests are about gpu.when_busy under VRAM pressure; test_arbiter covers games and load."""
    monkeypatch.setitem(engine.CONFIG["gpu"], "policy", "performance")


# --- paid APIs: off by default, opt-in only ------------------------------------------

def test_paid_keys_stripped_by_default(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert "ANTHROPIC_API_KEY" not in engine.child_env()


def test_paid_keys_passed_through_when_allowed(monkeypatch):
    monkeypatch.setitem(engine.CONFIG, "allow_paid_api", True)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
    assert engine.child_env()["ANTHROPIC_API_KEY"] == "sk-test"


@pytest.mark.parametrize("allowed,forced", [(False, True), (True, False)])
def test_codex_chatgpt_login_forced_unless_allowed(monkeypatch, allowed, forced):
    monkeypatch.setitem(engine.CONFIG, "allow_paid_api", allowed)
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 1, "", "boom")

    monkeypatch.setattr(engine.subprocess, "run", fake_run)
    monkeypatch.setattr(engine.shutil, "which", lambda name: name)
    with pytest.raises(engine.CallFailed):
        real_run_codex("hi", ".")
    assert ('forced_login_method="chatgpt"' in seen["cmd"]) is forced


# --- gpu.when_busy in the chat --------------------------------------------------------

def engine_with(monkeypatch, gpu, when_busy, local_only=False):
    monkeypatch.setattr(engine, "gpu_state", lambda: gpu)
    eng = Engine(".", on_event=lambda *a: None)
    eng.when_busy, eng.local_only = when_busy, local_only
    return eng


def test_light_uses_the_smaller_model(monkeypatch):
    assert engine_with(monkeypatch, BUSY, "light").pick_tier()[0] == "orchestrator_light"


def test_cloud_skips_local(monkeypatch):
    assert engine_with(monkeypatch, BUSY, "cloud").pick_tier()[0] is None


def test_cloud_in_uncensored_mode_stays_local(monkeypatch):
    assert engine_with(monkeypatch, BUSY, "cloud", local_only=True).pick_tier()[0] == "orchestrator_light"


def test_skip_refuses_the_turn(monkeypatch):
    with pytest.raises(GpuSkipped):
        engine_with(monkeypatch, BUSY, "skip").pick_tier()


def test_main_uses_the_main_model_anyway(monkeypatch):
    tier, why = engine_with(monkeypatch, FULL, "main").pick_tier()
    assert tier == "orchestrator" and "slow" in why


def test_idle_gpu_ignores_the_setting(monkeypatch):
    for policy in engine.WHEN_BUSY:
        idle = {"free": 14000, "util": 3, "ours": {}}
        assert engine_with(monkeypatch, idle, policy).pick_tier() == ("orchestrator", None)


# --- gpu.when_busy in the gateway -----------------------------------------------------

@pytest.mark.parametrize("policy,expected", [
    ("light", "orchestrator_light"), ("skip", None), ("cloud", None), ("main", "orchestrator")])
def test_gateway_follows_when_busy(monkeypatch, policy, expected):
    monkeypatch.setattr(gateway, "gpu_state", lambda: BUSY)
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    monkeypatch.setitem(gateway.CONFIG["gpu"], "when_busy", policy)
    model, _ = gateway.route("homerig")
    assert model == (gateway.CONFIG[expected]["model"] if expected else None)
