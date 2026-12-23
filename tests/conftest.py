import os
import sys
import tempfile

# Config is read at import time, so point homerelay at a throwaway home before anything imports it.
os.environ["HOMERELAY_HOME"] = tempfile.mkdtemp(prefix="homerelay-test-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest  # noqa: E402

from homerelay import engine  # noqa: E402


@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No real Ollama, GPU or CLIs; a fresh quota bench per test."""
    monkeypatch.setattr(engine, "QUOTA_FILE", tmp_path / "quota.json")
    monkeypatch.setattr(engine, "LOGS", tmp_path)
    monkeypatch.setattr(engine, "gpu_state", lambda: None)
    monkeypatch.setattr(engine, "installed", lambda model: True)
    monkeypatch.setattr(engine, "unload_except", lambda *a: None)

    def no_cli(*a, **k):
        raise AssertionError("a test reached a real subscription CLI")

    monkeypatch.setattr(engine, "run_claude", no_cli)
    monkeypatch.setattr(engine, "run_codex", no_cli)
