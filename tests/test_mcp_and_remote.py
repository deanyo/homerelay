import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from homerig import gateway, mcp_server, remote
from homerig.engine import GpuStall


def rpc(method, params=None, mid=1, root="."):
    return mcp_server.handle({"jsonrpc": "2.0", "id": mid, "method": method, "params": params or {}}, root)


def test_initialize_and_list_tools():
    init = rpc("initialize", {"protocolVersion": "2025-06-18"})["result"]
    assert init["serverInfo"]["name"] == "homerig" and "tools" in init["capabilities"]
    names = [t["name"] for t in rpc("tools/list")["result"]["tools"]]
    assert names == ["local_task", "gpu_status"]


def test_notifications_get_no_reply():
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}, ".") is None


def test_unknown_method_is_an_error():
    assert rpc("resources/list")["error"]["code"] == -32601


def fake_gateway(monkeypatch, health, chat=None):
    def request(path, body=None, timeout=10):
        if path == "/health":
            return health
        return chat or (200, {"model": "qwen3:8b", "choices": [{"message": {"content": "summary here"}}]})
    monkeypatch.setattr(mcp_server, "request", request)


HEALTHY = (200, {"ok": True, "route": "qwen3:14b", "context": 12288,
                 "gpu": {"name": "RTX", "free": 8000, "total": 16000, "util": 10}})


def test_local_task_reads_files_here_and_returns_the_answer(monkeypatch, tmp_path):
    (tmp_path / "log.txt").write_text("ERROR disk full\n")
    sent = {}

    def request(path, body=None, timeout=10):
        if path == "/health":
            return HEALTHY
        sent.update(body)
        return 200, {"model": "qwen3:14b", "choices": [{"message": {"content": "Disk is full."}}]}

    monkeypatch.setattr(mcp_server, "request", request)
    res = rpc("tools/call", {"name": "local_task", "arguments": {"task": "summarise", "paths": ["log.txt"]}},
              root=tmp_path)["result"]
    assert not res["isError"] and res["content"][0]["text"].startswith("status: ok\nDisk is full.")
    assert "ERROR disk full" in sent["messages"][1]["content"]
    assert "[homerig: qwen3:14b" in res["content"][0]["text"]


def test_files_outside_the_project_are_skipped(monkeypatch, tmp_path):
    fake_gateway(monkeypatch, HEALTHY)
    res = rpc("tools/call", {"name": "local_task", "arguments": {"task": "x", "paths": ["../secret.txt"]}},
              root=tmp_path)["result"]
    assert "skipped ../secret.txt" in res["content"][0]["text"]


def test_busy_gpu_tells_claude_to_do_it(monkeypatch):
    fake_gateway(monkeypatch, (200, {"ok": True, "route": None, "reason": "local GPU busy (0.5 GB free)"}))
    res = rpc("tools/call", {"name": "local_task", "arguments": {"task": "x"}})["result"]
    assert res["isError"] and res["content"][0]["text"].startswith("status: busy")


def test_unreachable_machine_tells_claude_to_do_it(monkeypatch):
    fake_gateway(monkeypatch, (0, "connection refused"))
    res = rpc("tools/call", {"name": "gpu_status", "arguments": {}})["result"]
    assert res["isError"] and "Can't reach" in res["content"][0]["text"]


def test_wrong_token_says_how_to_fix(monkeypatch):
    fake_gateway(monkeypatch, (401, {"error": {"message": "missing or wrong bearer token"}}))
    res = rpc("tools/call", {"name": "local_task", "arguments": {"task": "x"}})["result"]
    assert "homerig connect" in res["content"][0]["text"]


@pytest.mark.parametrize("given,expected", [
    ("dyopc.tail1616f5.ts.net", "http://dyopc.tail1616f5.ts.net:11435"),
    ("http://100.98.5.11:11435/", "http://100.98.5.11:11435"),
    ("192.168.1.20", "http://192.168.1.20:11435"),
])
def test_connect_normalises_addresses(given, expected):
    assert remote.normalise(given) == expected


# --- the gateway: token only on non-loopback listeners --------------------------------

@pytest.fixture
def listener(monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    monkeypatch.setattr(gateway, "token", lambda: "secret")
    servers = []

    def start(host):
        srv = ThreadingHTTPServer((host, 0), gateway.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]
    yield start
    for s in servers:
        s.shutdown()


def get(port, host="127.0.0.1", tok=None):
    req = urllib.request.Request(f"http://{host}:{port}/health", headers={"Authorization": f"Bearer {tok}"} if tok else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, None


def test_loopback_needs_no_token(listener):
    status, body = get(listener("127.0.0.1"))
    assert status == 200 and body["route"] and "version" in body


def test_non_loopback_needs_the_token(listener, monkeypatch):
    # Pretend this listener is the Tailscale one: anything not in LOOPBACK must present the token.
    monkeypatch.setattr(gateway, "LOOPBACK", {"203.0.113.1"})
    port = listener("127.0.0.1")
    assert get(port)[0] == 401
    assert get(port, tok="wrong")[0] == 401
    assert get(port, tok="secret")[0] == 200


def test_health_has_no_side_effects(monkeypatch):
    unloaded = []
    monkeypatch.setattr(gateway, "unload_except", lambda *a: unloaded.append(a))
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    gateway.plan("homerig", {"free": 9000, "util": 97, "ours": {"qwen3:14b": 9000}})
    assert unloaded == []


def test_stall_type_still_exported():
    assert issubclass(GpuStall, Exception)


@pytest.mark.parametrize("args,expected", [
    (["C:/venv/Scripts/pythonw.exe", "-m", "homerig", "gateway"], True),
    (["/usr/bin/python3", "-m", "homerig", "gateway"], True),
    (["C:/venv/Scripts/homerig.exe", "gateway"], True),
    (["bash", "-c", "curl -H x http://h/health; cat ~/homerig/logs/gateway_token"], False),
    (["code", "C:/dev/homerig/docs/gateway.md"], False),
    (["homerig", "chat"], False),
])
def test_only_real_gateway_processes_match(args, expected):
    assert remote.is_gateway(args) is expected


def test_truncation_says_which_lines_were_seen(tmp_path):
    (tmp_path / "big.log").write_text("\n".join(f"line {i} " + "x" * 80 for i in range(1, 2001)))
    text, notes = mcp_server.read_files(["big.log"], tmp_path, budget_tokens=5_000)
    assert mcp_server.estimate_tokens(text) <= 5_000
    assert notes and "saw lines 1-" in notes[0] and "of 2000" in notes[0]


def test_pause_works_without_a_running_gateway(monkeypatch, capsys):
    from homerig import arbiter
    monkeypatch.setattr(mcp_server, "request", lambda *a, **k: (0, "connection refused"))
    monkeypatch.setitem(remote.config.CONFIG, "remote", {"url": None, "token": None})
    assert remote.pause(30) == 0 and arbiter.paused()
    assert remote.resume() == 0 and arbiter.paused() is None


def test_gpu_status_explains_a_refusal(monkeypatch):
    fake_gateway(monkeypatch, (200, {"ok": True, "route": None, "state": "gaming", "policy": "gaming_first",
                                     "games": ["Wow.exe"], "reason": "a game is running (Wow.exe). Do this task yourself.",
                                     "gpu": {"name": "RTX", "free": 6000, "total": 16000, "util": 90}}))
    text = rpc("tools/call", {"name": "gpu_status", "arguments": {}})["result"]["content"][0]["text"]
    assert "gaming (Wow.exe)" in text and "refused" in text and ".." not in text


def test_answer_cut_by_max_tokens_is_partial(monkeypatch):
    fake_gateway(monkeypatch, HEALTHY, (200, {"model": "qwen3:8b", "usage": {"prompt_tokens": 10},
                                              "choices": [{"finish_reason": "length", "message": {"content": "half"}}]}))
    text = rpc("tools/call", {"name": "local_task", "arguments": {"task": "x"}})["result"]["content"][0]["text"]
    assert text.startswith("status: partial") and "max_tokens" in text


@pytest.mark.parametrize("health,expected", [
    ({"state": "gaming", "games": ["Wow.exe"], "route": None}, "Gaming (Wow.exe): staying off the GPU."),
    ({"state": "gaming", "games": ["Wow.exe"], "route": "qwen3:8b"}, "Gaming (Wow.exe): taking light work on qwen3:8b."),
    ({"state": "idle", "games": [], "route": "huihui_ai/qwen3:14b"}, "Ready: work runs on qwen3:14b."),
    ({"state": "paused", "route": None}, "Paused: not taking work. `homerig resume` to start again."),
])
def test_status_headline(health, expected):
    assert remote.headline(health) == expected


@pytest.mark.parametrize("open_,expect,avoid", [
    (True, "OLLAMA_HOST http", "can't send a token"),
    (False, "can't send a token", "OLLAMA_HOST"),
])
def test_connect_shows_setup_for_other_apps(monkeypatch, capsys, open_, expect, avoid):
    monkeypatch.setattr(remote, "open_to_ollama_apps", lambda base: open_)
    remote.other_apps("http://box:11435", "tok123")
    out = capsys.readouterr().out
    assert expect.replace("OLLAMA_HOST http", "OLLAMA_HOST") in out and avoid not in out
    assert "base URL http://box:11435/v1, model homerig, API key tok123" in out


def test_local_task_thinks_and_falls_back_when_thinking_eats_the_answer(monkeypatch):
    sent = []

    def request(path, body=None, timeout=10):
        if path == "/health":
            return HEALTHY
        sent.append(body["reasoning_effort"])
        if body["reasoning_effort"] == "medium":  # all of max_tokens went on thinking
            return 200, {"model": "qwen3:14b", "choices": [{"finish_reason": "length", "message": {"content": ""}}]}
        return 200, {"model": "qwen3:14b", "choices": [{"finish_reason": "stop", "message": {"content": "Done."}}]}

    monkeypatch.setattr(mcp_server, "request", request)
    text = rpc("tools/call", {"name": "local_task", "arguments": {"task": "x"}})["result"]["content"][0]["text"]
    assert sent == ["medium", "none"] and text.startswith("status: ok\nDone.") and "without thinking" in text
