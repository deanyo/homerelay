import os
import socket
import sys
import tempfile

# Config is read at import time, so point homerig at a throwaway home before anything imports it.
os.environ["HOMERIG_HOME"] = tempfile.mkdtemp(prefix="homerig-test-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

from homerig import arbiter, engine, gateway, gpu  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No real Ollama, GPU or CLIs; a fresh quota bench per test."""
    monkeypatch.setattr(engine, "QUOTA_FILE", tmp_path / "quota.json")
    monkeypatch.setattr(engine, "LOGS", tmp_path)
    monkeypatch.setattr(engine, "gpu_state", lambda: None)
    monkeypatch.setattr(engine, "installed", lambda model: True)
    monkeypatch.setattr(engine, "unload_except", lambda *a: None)
    # The gateway imported these by name, so they need patching there too, or a test reaches the real Ollama
    # (and gives a different answer while it's busy loading a model).
    monkeypatch.setattr(gateway, "installed", lambda model: True)
    monkeypatch.setattr(gateway, "model_mib", lambda model: None)
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_up", lambda: True)
    monkeypatch.setattr(gpu, "_run", lambda *a, **k: None)  # no real nvidia-smi or rocm-smi
    # No real process scan (a game running on the dev machine would change results) and no stale state.
    monkeypatch.setattr(arbiter, "scan_games", lambda: [])
    monkeypatch.setattr(arbiter, "PAUSE_FILE", tmp_path / "paused")
    monkeypatch.setitem(arbiter._scan, "at", 0.0)
    monkeypatch.setitem(arbiter._scan, "last_seen", 0.0)
    arbiter._load.clear()
    # A test must never reach the real Ollama or a real gateway on this machine: its answers change with whatever
    # the machine is doing, which made tests fail only while a benchmark was running.
    real_connect = socket.create_connection

    def guarded(address, *a, **k):
        if address[1] in (11434, 11435):
            raise AssertionError(f"a test reached a real service at {address}")
        return real_connect(address, *a, **k)
    monkeypatch.setattr(socket, "create_connection", guarded)

    def no_cli(*a, **k):
        raise AssertionError("a test reached a real subscription CLI")

    monkeypatch.setattr(engine, "run_claude", no_cli)
    monkeypatch.setattr(engine, "run_codex", no_cli)
