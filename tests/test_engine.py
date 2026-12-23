import os

import pytest

from homerelay import engine
from homerelay.engine import CallFailed, Engine, GpuStall


def make_engine(**kw):
    events = []
    eng = Engine(".", on_event=lambda kind, msg: events.append((kind, msg)), **kw)
    eng.pick_tier = lambda: ("orchestrator", None)
    return eng, events


def reply(content="", calls=None):
    msg = {"role": "assistant", "content": content}
    if calls:
        msg["tool_calls"] = calls
    return msg


# --- never paid APIs ---------------------------------------------------------------

def test_child_env_strips_paid_api_keys_by_default(monkeypatch):
    for key in engine.PAID_ENV:
        monkeypatch.setenv(key, "secret")
    monkeypatch.setenv("PATH_LIKE_THING", "kept")
    env = engine.child_env()
    assert not any(k in env for k in engine.PAID_ENV)
    assert env["PATH_LIKE_THING"] == "kept"


# --- subscription fallback --------------------------------------------------------

def test_quota_hit_benches_provider_and_falls_back(monkeypatch):
    calls = []

    def claude_out(prompt, workdir, model):
        calls.append("claude")
        raise CallFailed("Claude usage limit reached", quota=True)

    def codex_ok(prompt, workdir, model=None):
        calls.append("codex")
        return "VERDICT: PASS\nnone", "gpt-x"

    monkeypatch.setattr(engine, "run_claude", claude_out)
    monkeypatch.setattr(engine, "run_codex", codex_ok)
    eng, events = make_engine()
    notes = eng.review("task", "answer", [])
    assert list(notes) == ["codex:gpt-x"]
    assert eng.quota.status()["claude"] is not None
    assert any("limit hit" in m for k, m in events if k == "warn")

    calls.clear()
    eng.review("task", "answer", [])
    assert calls == ["codex"], "a benched provider is skipped without being called"


def test_bench_persists_and_resets():
    q = engine.Quota()
    q.bench("codex")
    assert engine.Quota().status()["codex"] is not None
    engine.Quota().reset()
    assert engine.Quota().status() == {"claude": None, "codex": None}


def test_both_subscriptions_out_reviews_locally(monkeypatch):
    def out(*a, **k):
        raise CallFailed("hit your limit", quota=True)

    monkeypatch.setattr(engine, "run_claude", out)
    monkeypatch.setattr(engine, "run_codex", out)
    monkeypatch.setattr(engine, "ollama_chat", lambda *a, **k: reply("VERDICT: PASS"))
    eng, events = make_engine()
    notes = eng.review("task", "answer", [])
    assert len(notes) == 1 and next(iter(notes)).startswith("local:")


def test_non_quota_failure_does_not_bench(monkeypatch):
    monkeypatch.setattr(engine, "run_claude", lambda *a: (_ for _ in ()).throw(CallFailed("crash")))
    monkeypatch.setattr(engine, "run_codex", lambda *a, **k: ("ok", "gpt-x"))
    eng, _ = make_engine()
    text, who = eng.cloud("p", "claude", "worker", [])
    assert text == "ok" and who == "codex:gpt-x"
    assert eng.quota.status()["claude"] is None


# --- orchestration ------------------------------------------------------------------

def test_review_is_a_tool_call_in_auto_mode(monkeypatch):
    offered = []

    def chat(tier, msgs, tools=None, **k):
        offered.append({t["function"]["name"] for t in tools or []})
        if msgs[-1]["role"] == "tool":
            return reply("final")
        return reply(calls=[{"function": {"name": "request_review", "arguments": {"draft": "v1"}}}])

    monkeypatch.setattr(engine, "ollama_chat", chat)
    monkeypatch.setattr(engine, "run_claude", lambda *a: ("VERDICT: REVISE\n1. missing x", "claude-test"))
    eng, _ = make_engine()
    r = eng.ask("write a migration")
    assert r["answer"] == "final" and r["revised"]
    assert "request_review" in offered[0]


def test_trivial_turn_makes_no_cloud_calls(monkeypatch):
    monkeypatch.setattr(engine, "ollama_chat", lambda *a, **k: reply("pong"))
    eng, _ = make_engine()
    r = eng.ask("test")  # run_claude/run_codex would raise via the conftest guard
    assert r["answer"] == "pong" and r["reviews"] == {}


def test_review_off_hides_the_tool(monkeypatch):
    seen = []
    monkeypatch.setattr(engine, "ollama_chat",
                        lambda tier, msgs, tools=None, **k: seen.append({t["function"]["name"] for t in tools or []})
                        or reply("plain"))
    eng, _ = make_engine(review="off")
    eng.ask("hi")
    assert "request_review" not in seen[0]


def test_uncensored_mode_offers_no_cloud_tools(monkeypatch):
    seen = []
    monkeypatch.setattr(engine, "ollama_chat",
                        lambda tier, msgs, tools=None, **k: seen.append({t["function"]["name"] for t in tools or []})
                        or reply("local"))
    eng, _ = make_engine()
    eng.local_only = True
    r = eng.ask("anything")
    assert r["answer"] == "local"
    assert not seen[0] & {"delegate", "request_review"}


def test_gpu_stall_hands_turn_to_subscription(monkeypatch):
    def stall(*a, **k):
        raise GpuStall("crawling at 0.3 tok/s")

    monkeypatch.setattr(engine, "ollama_chat", stall)
    monkeypatch.setattr(engine, "run_claude", lambda *a: ("cloud answer", "claude-test"))
    eng, events = make_engine(review="off")
    r = eng.ask("test")
    assert r["answer"] == "cloud answer"
    assert any("handing this turn" in m for _, m in events)


def test_gpu_stall_in_uncensored_mode_surfaces(monkeypatch):
    monkeypatch.setattr(engine, "ollama_chat", lambda *a, **k: (_ for _ in ()).throw(GpuStall("stalled")))
    eng, _ = make_engine()
    eng.local_only = True
    with pytest.raises(GpuStall):
        eng.ask("test")


# --- GPU fit ------------------------------------------------------------------------

@pytest.mark.parametrize("free,ours,tier,expected", [
    (13000, {}, "orchestrator", True),
    (9000, {}, "orchestrator", False),
    (9000, {}, "orchestrator_light", True),
    (400, {"qwen3:14b": 11000}, "orchestrator", False),  # "resident" but squeezed: Windows is paging it out
    (4000, {"qwen3:14b": 11000}, "orchestrator", True),  # resident with headroom
])
def test_fits(free, ours, tier, expected):
    assert engine.fits(tier, {"free": free, "util": 50, "ours": ours}) is expected


def test_fits_without_a_model_is_false():
    assert engine.CONFIG["thinker"]["model"] is None
    assert engine.fits("thinker", None) is False


def test_runs_log_to_home(tmp_path):
    eng, _ = make_engine()
    eng._finish("t", "a", [], 0)
    assert os.path.exists(tmp_path / "runs.jsonl")
