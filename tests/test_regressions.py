"""Bugs found in the December 2026 audit. Each test failed before its fix."""

import io
import json
import subprocess
import urllib.request

import pytest

from homerig import arbiter, engine, gateway
from homerig.engine import CallFailed, Engine, StreamIncomplete
from homerig.engine import run_claude as real_run_claude

from .test_gateway import fake_stream, post, server  # noqa: F401  (server is a fixture)

# --- engine ------------------------------------------------------------------------

def test_local_only_never_reaches_the_cloud_even_if_the_model_asks(monkeypatch):
    """Hiding the delegate tool isn't enough: a model can call a tool it wasn't offered."""
    calls = iter([
        {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "delegate", "arguments": {"task": "x"}}}]},
        {"role": "assistant", "content": "done"},
    ])
    monkeypatch.setattr(engine, "ollama_chat", lambda *a, **k: next(calls))
    eng = Engine(".")
    eng.local_only = True
    assert eng.ask("hi")["answer"] == "done"  # conftest makes any real CLI call fail the test
    assert eng.cloud("x", "claude", "worker", []) == (None, None)


def test_missing_cli_falls_back_instead_of_crashing(monkeypatch):
    monkeypatch.setattr(engine.shutil, "which", lambda name: None)
    with pytest.raises(CallFailed):
        engine.cli("claude")
    monkeypatch.setattr(engine, "run_claude", lambda *a: (_ for _ in ()).throw(CallFailed("claude CLI isn't installed")))
    monkeypatch.setattr(engine, "run_codex", lambda *a: ("from codex", "gpt"))
    assert Engine(".").cloud("x", "claude", "worker", [])[0] == "from codex"


def test_claude_worker_is_limited_to_read_tools(monkeypatch):
    """--allowedTools only pre-approves; --tools restricts, and --strict-mcp-config drops MCP servers."""
    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"result": "ok", "modelUsage": {}}), "")

    monkeypatch.setattr(engine.subprocess, "run", fake_run)
    monkeypatch.setattr(engine.shutil, "which", lambda name: name)
    real_run_claude("hi", ".", "sonnet")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--tools") + 1] == "Read,Grep,Glob"
    assert "--strict-mcp-config" in cmd and cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert "--bare" not in cmd


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_stream_without_done_is_not_a_success(monkeypatch):
    lines = b'{"message": {"content": "half an ans"}, "done": false}\n'
    monkeypatch.setattr(engine.urllib.request, "urlopen", lambda *a, **k: FakeResponse(lines))
    with pytest.raises(StreamIncomplete):
        engine.ollama_chat("orchestrator", [{"role": "user", "content": "hi"}])


def test_prompts_and_answers_stay_out_of_the_run_log(monkeypatch, tmp_path):
    monkeypatch.setattr(engine, "ollama_chat", lambda *a, **k: {"role": "assistant", "content": "the secret answer"})
    Engine(".", review="off").ask("my private question")
    log = (tmp_path / "runs.jsonl").read_text()
    assert "private question" not in log and "secret answer" not in log
    monkeypatch.setitem(engine.CONFIG, "log_content", True)
    Engine(".", review="off").ask("my private question")
    assert "private question" in (tmp_path / "runs.jsonl").read_text()


# --- gateway -----------------------------------------------------------------------

def chat(url, **body):
    return post(url + "/v1/chat/completions", {"model": "homerig", "messages": [{"role": "user", "content": "hi"}], **body})


def test_gateway_stream_cut_short_is_an_error(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)

    def cut(body, model, keep):
        yield {"message": {"content": "half"}, "done": False}
        raise StreamIncomplete("Ollama ended the answer early")
    monkeypatch.setattr(gateway, "ollama_stream", cut)
    status, body = chat(server)
    assert status == 503 and "early" in body


def test_hitting_max_tokens_says_length(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)

    def capped(body, model, keep):
        yield {"message": {"content": "abc"}, "done": True, "done_reason": "length", "eval_count": 3}
    monkeypatch.setattr(gateway, "ollama_stream", capped)
    status, body = chat(server, max_tokens=3)
    assert status == 200 and json.loads(body)["choices"][0]["finish_reason"] == "length"


def test_oversized_request_is_refused_not_truncated(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream("never"))
    status, body = post(server + "/v1/chat/completions",
                        {"model": "homerig", "messages": [{"role": "user", "content": "x" * 200_000}]})
    assert status == 413 and json.loads(body)["error"]["type"] == "context_length_exceeded"


def test_bad_json_is_a_400(server):  # noqa: F811
    req = urllib.request.Request(server + "/v1/chat/completions", b"{not json", {"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 400


def test_huge_body_is_refused_before_reading(server, monkeypatch):  # noqa: F811
    monkeypatch.setitem(gateway.GW, "max_request_mb", 0)
    status, _ = chat(server)
    assert status == 413


def test_explicit_model_name_still_checks_vram(monkeypatch):
    monkeypatch.setattr(gateway, "model_mib", lambda m: 20000)
    model, why = gateway.plan("llama3:70b", {"free": 9000, "util": 5, "ours": {}})
    assert model is None and "needs about" in why


def test_explicit_model_refused_while_gaming(monkeypatch):
    monkeypatch.setattr(arbiter, "scan_games", lambda: ["Wow.exe"])
    assert gateway.plan("llama3:8b", {"free": 15000, "util": 5, "ours": {}})[0] is None


def test_embeddings_respect_the_gpu_policy(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(arbiter, "scan_games", lambda: ["Wow.exe"])
    status, _ = post(server + "/v1/embeddings", {"model": "nomic-embed-text", "input": "hi"})
    assert status == 503


def test_game_starting_mid_answer_stops_it(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)

    def interrupted(body, model, keep):
        yield {"message": {"content": "partial"}, "done": False}
        raise gateway.Yielded("a game started (Wow.exe), so homerig stopped to give it the GPU")
    monkeypatch.setattr(gateway, "ollama_stream", interrupted)
    status, body = chat(server, stream=True)
    assert status == 200 and "Wow.exe" in body and body.rstrip().endswith("data: [DONE]")


def test_pause_and_resume_endpoints(server, monkeypatch):  # noqa: F811
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    assert post(server + "/pause", {})[0] == 200
    with urllib.request.urlopen(server + "/health") as r:
        h = json.load(r)
    assert h["state"] == "paused" and h["route"] is None
    post(server + "/resume", {})
    with urllib.request.urlopen(server + "/health") as r:
        assert json.load(r)["route"]


def test_summary_counts_outcomes_without_content(tmp_path):
    log = tmp_path / "gateway.jsonl"
    log.write_text("\n".join(json.dumps(e) for e in [
        {"ts": "2026-12-23T10:00:00", "outcome": "ok", "model": "qwen3:14b", "s": 4.0, "prompt_tokens": 900, "completion_tokens": 100},
        {"ts": "2026-12-23T10:01:00", "outcome": "busy", "reason": "game"},
        {"ts": "2026-12-23T10:02:00", "outcome": "yielded", "model": "qwen3:14b"},
        {"ts": "2026-12-23T10:03:00", "outcome": "paused"},
    ]))
    s = gateway.summary(log)
    assert (s["requests"], s["ok"], s["refused_busy"], s["stopped"], s["prompt_tokens"]) == (3, 1, 1, 1, 900)


# --- token estimates (found by the context benchmark) ------------------------------------

def test_log_estimate_is_not_half_the_real_count():
    """Ollama counted this log at 15,447 tokens; the old chars/3.5 estimate said 7,190, so a 12k context
    silently kept half of it."""
    from homerig import bench
    from homerig.files import estimate_tokens
    text = bench.log_fixture()[0]["app.log"]
    assert estimate_tokens(text) >= 14_000


def test_ollama_truncation_signature_is_flagged():
    assert gateway.looks_truncated(6146, 12288, estimate=15000)
    assert not gateway.looks_truncated(6146, 12288, estimate=6000)  # genuinely that size
    assert not gateway.looks_truncated(9000, 12288, estimate=9000)


def test_whole_files_are_read_not_cut_at_60k_chars(tmp_path):
    from homerig import mcp_server
    (tmp_path / "items.txt").write_text("\n".join(f"item_{i} | a sword | lore line here" for i in range(3000)))
    text, notes = mcp_server.read_files(["items.txt"], tmp_path, budget_tokens=60_000)
    assert "item_2999" in text and not notes


def test_log_too_big_for_12k_is_refused_by_the_gateway(server, monkeypatch):  # noqa: F811
    from homerig import bench
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream("never"))
    monkeypatch.setitem(gateway.CONFIG["orchestrator"], "num_ctx", 12288)
    status, _ = post(server + "/v1/chat/completions", {"model": "homerig", "messages": [
        {"role": "user", "content": bench.log_fixture()[0]["app.log"]}]})
    assert status == 413


def test_embeddings_use_the_routed_model_and_our_keep_alive(server, monkeypatch):  # noqa: F811
    # Found by Claude's review of the gateway: embeddings forwarded the raw body, so keep_alive was ignored.
    import io
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})
    sent = {}

    class Reply(io.BytesIO):
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    real = urllib.request.urlopen

    def fake_urlopen(req, timeout=None):
        url = req if isinstance(req, str) else req.full_url
        if not url.startswith(gateway.CONFIG["ollama_url"]):
            return real(req, timeout=timeout)  # the test's own request to the gateway
        if url.endswith("/api/tags"):  # the model size check
            return Reply(json.dumps({"models": [{"name": "nomic-embed-text", "size": 2**28}]}).encode())
        sent.update(url=url, body=json.loads(req.data))
        return Reply(json.dumps({"embeddings": [[0.1, 0.2], [0.3, 0.4]], "prompt_eval_count": 4}).encode())
    monkeypatch.setattr(gateway.urllib.request, "urlopen", fake_urlopen)
    status, body = post(server + "/v1/embeddings", {"model": "nomic-embed-text", "input": ["a", "b"], "keep_alive": -1})
    data = json.loads(body)
    assert status == 200 and sent["url"].endswith("/api/embed") and sent["body"]["keep_alive"] != -1
    assert [d["embedding"] for d in data["data"]] == [[0.1, 0.2], [0.3, 0.4]] and data["usage"]["prompt_tokens"] == 4
    assert post(server + "/v1/embeddings", {"model": "homerig", "input": "a"})[0] == 400
    assert post(server + "/v1/embeddings", {"model": "nomic-embed-text", "input": [1]})[0] == 400
