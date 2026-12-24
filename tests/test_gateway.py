import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from homerig import gateway
from homerig.engine import GpuStall


@pytest.fixture
def server(monkeypatch):
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    monkeypatch.setattr(gateway, "log", lambda entry: None)
    srv = ThreadingHTTPServer(("127.0.0.1", 0), gateway.Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def fake_stream(*chunks, stall=False):
    def gen(body, model, keep):
        for text in chunks:
            yield {"message": {"content": text}, "done": False}
        if stall:
            raise GpuStall("crawling")
        yield {"message": {"content": ""}, "done": True, "prompt_eval_count": 5, "eval_count": len(chunks)}
    return gen


@pytest.mark.parametrize("gpu,expected", [
    ({"free": 13000, "util": 5, "ours": {}}, "orchestrator"),
    ({"free": 9000, "util": 5, "ours": {}}, "orchestrator_light"),
    ({"free": 900, "util": 99, "ours": {}}, None),
])
def test_route(monkeypatch, gpu, expected):
    monkeypatch.setattr(gateway, "gpu_state", lambda: gpu)
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    model, keep = gateway.route("homerig")
    assert model == (gateway.CONFIG[expected]["model"] if expected else None)
    if expected is None:
        assert "do this task yourself" in keep.lower()


def test_relay_alias_still_routes(monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})
    monkeypatch.setattr(gateway, "unload_except", lambda *a: None)
    for old in ("relay", "homerelay"):
        assert gateway.route(old)[0] == gateway.CONFIG["orchestrator"]["model"]


def test_models_advertise_real_context(server):
    with urllib.request.urlopen(server + "/v1/models") as r:
        data = json.load(r)["data"]
    assert data[0]["id"] == "homerig"
    assert data[0]["context_length"] == gateway.CONFIG["gateway"]["num_ctx"]
    main = next(m for m in data if m["id"] == gateway.CONFIG["orchestrator"]["model"])
    assert main["context_length"] == gateway.CONFIG["orchestrator"]["num_ctx"]


def test_lmstudio_probe_404s(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(server + "/api/v0/models")
    assert e.value.code == 404


def test_ollama_clients_see_an_ollama(server):
    with urllib.request.urlopen(server + "/") as r:
        assert r.read() == b"Ollama is running"


def test_model_management_is_refused(server):
    status, body = post(server + "/api/pull", {"model": "llama3"})
    assert status == 403 and "`ollama pull llama3` on that PC" in body
    status, body = post(server + "/api/create", {"model": "x"})
    assert status == 403 and "on the PC" in body


def test_homerig_is_a_model_ollama_apps_can_pick(monkeypatch):
    main = gateway.CONFIG["orchestrator"]["model"]
    tags = gateway.with_virtual_model({"models": [{"name": "other:1b"}, {"name": main, "size": 5}]})
    assert [m["name"] for m in tags["models"]] == ["homerig", "other:1b", main]
    assert tags["models"][0]["size"] == 5
    assert gateway.with_virtual_model({"models": [{"name": "other:1b"}]})["models"] == [{"name": "other:1b"}]


def test_ollama_api_chat_refused_while_gaming(server, monkeypatch):
    from homerig import arbiter
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(arbiter, "scan_games", lambda: ["Wow.exe"])
    status, body = post(server + "/api/chat", {"model": "homerig", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 503 and "Wow.exe" in json.loads(body)["error"] and "yourself" not in body


def test_ollama_api_chat_streams_ndjson(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    sent = {}

    def fake_watched(path, payload):
        sent.update(payload, path=path)
        yield {"message": {"content": "hi"}, "done": False}
        yield {"message": {"content": ""}, "done": True, "eval_count": 1}
    monkeypatch.setattr(gateway, "watched", fake_watched)
    status, body = post(server + "/api/chat", {"model": "homerig", "keep_alive": -1,
                                               "messages": [{"role": "user", "content": "hi"}]})
    lines = [json.loads(x) for x in body.splitlines()]
    assert status == 200 and lines[-1]["done"] and sent["path"] == "/api/chat"
    assert sent["model"] == gateway.CONFIG["orchestrator"]["model"] and sent["keep_alive"] != -1


def test_own_tailnet_devices_get_in_without_a_token(monkeypatch):
    def fake_run(cmd, **kw):
        # Like the real CLI: flags must come before the positional IP.
        assert cmd[2] == "--json" and all(not a.startswith("-") for a in cmd[3:]), cmd
        out = {"status": {"Self": {"UserID": 7}},
               "whois": {"Node": {"User": 7 if cmd[-1] == "100.1.1.1" else 9, "Tags": None}}}[cmd[1]]
        return type("P", (), {"stdout": json.dumps(out)})()
    monkeypatch.setattr(gateway.subprocess, "run", fake_run)
    gateway._owners.clear()
    assert gateway.my_device("100.1.1.1")
    assert not gateway.my_device("100.2.2.2")      # someone else's device shared into the tailnet
    assert not gateway.my_device("192.168.1.20")   # LAN: token only


def test_chat_non_stream(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream("po", "ng"))
    status, body = post(server + "/v1/chat/completions", {"model": "homerig", "messages": [{"role": "user", "content": "hi"}]})
    assert status == 200
    d = json.loads(body)
    assert d["choices"][0]["message"]["content"] == "pong"
    assert d["usage"]["total_tokens"] == 7


def test_chat_stream_with_usage(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream("a", "b"))
    status, body = post(server + "/v1/chat/completions", {
        "model": "homerig", "stream": True, "stream_options": {"include_usage": True},
        "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]})
    events = [json.loads(line[6:]) for line in body.splitlines() if line.startswith("data: {")]
    assert status == 200 and body.rstrip().endswith("data: [DONE]")
    assert "".join(e["choices"][0]["delta"].get("content", "") for e in events if e["choices"]) == "ab"
    assert events[-1]["usage"]["completion_tokens"] == 2


def test_busy_gpu_is_instant_503(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 500, "util": 99, "ours": {}})
    status, body = post(server + "/v1/chat/completions", {"model": "homerig", "messages": []})
    assert status == 503 and "do this task yourself" in body.lower()


def test_stall_mid_stream_sends_error_chunk(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream("partial", stall=True))
    status, body = post(server + "/v1/chat/completions", {"model": "homerig", "stream": True, "messages": []})
    assert status == 200
    assert '"error"' in body and body.rstrip().endswith("data: [DONE]")


def test_stall_before_output_is_503(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: None)
    monkeypatch.setattr(gateway, "ollama_stream", fake_stream(stall=True))
    status, _ = post(server + "/v1/chat/completions", {"model": "homerig", "stream": True, "messages": []})
    assert status == 503


def raw(url, method="GET", headers=None, body=None):
    req = urllib.request.Request(url, body, headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def test_web_pages_cannot_use_the_loopback_listener(server):
    # A page on another site, rebound to 127.0.0.1 (foreign Host) or posting cross-site (foreign Origin).
    assert raw(server + "/api/version", headers={"Host": "attacker.example:11435"})[0] == 403
    status, _ = raw(server + "/pause", "POST", {"Origin": "https://attacker.example", "Content-Type": "text/plain"},
                    b'{"minutes": 600}')
    assert status == 403 and not gateway.arbiter.paused()
    assert raw(server + "/", headers={"Origin": "null"})[0] == 403
    # This machine's own pages and apps, and plain clients with no Origin, still get in.
    assert raw(server + "/", headers={"Origin": "http://localhost:3000"})[0] == 200
    assert raw(server + "/", headers={"Origin": "vscode-webview://abc"})[0] == 200
    assert raw(server + "/", headers={"Host": "dyopc.tail1616f5.ts.net:11435"})[0] == 200


@pytest.mark.parametrize("header,ok", [
    ("127.0.0.1:11435", True), ("[::1]:11435", True), ("100.98.5.11", True), ("localhost", True),
    ("box.tail1616f5.ts.net", True), ("nas.local:11435", True), ("evil.example", False),
    ("127.0.0.1.nip.io", False), ("", False),
])
def test_allowed_host(header, ok):
    assert gateway.allowed_host(header) is ok


def test_ollama_cli_heartbeat_and_rm(server):
    assert raw(server + "/", "HEAD")[0] == 200
    assert raw(server + "/api/delete", "DELETE", {"Content-Type": "application/json"}, b'{"model": "x"}')[0] == 403


def test_ollama_client_cannot_raise_the_context(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})
    sent = {}

    def fake_watched(path, payload):
        sent.update(payload)
        yield {"message": {"content": ""}, "done": True}
    monkeypatch.setattr(gateway, "watched", fake_watched)
    tier = gateway.CONFIG["orchestrator"]
    post(server + "/api/chat", {"model": tier["model"], "options": {"num_ctx": 262144}, "messages": []})
    assert sent["options"]["num_ctx"] == tier["num_ctx"]
    post(server + "/api/chat", {"model": tier["model"], "options": {"num_ctx": 2048}, "messages": []})
    assert sent["options"]["num_ctx"] == 2048


@pytest.mark.parametrize("path,body", [
    ("/api/chat", {"model": 5, "messages": []}),
    ("/api/generate", {"model": ["a"], "prompt": "x"}),
    ("/v1/chat/completions", {"messages": [1, "x"]}),
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": {"a": 1}}]}),
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": "hi"}], "max_tokens": "lots"}),
    ("/v1/chat/completions", {"messages": [{"role": "user", "content": "hi"}], "temperature": "hot"}),
    ("/api/chat", {"model": "homerig", "options": [1], "messages": []}),
    ("/pause", {"minutes": 1e308}),
    ("/pause", {"minutes": "x"}),
    ("/pause", {"minutes": -5}),
])
def test_malformed_requests_get_a_400(server, path, body):
    # Found by fuzzing the live gateway: each of these used to crash the handler and drop the connection.
    status, text = post(server + path, body)
    assert status == 400 and "error" in json.loads(text)
    assert not gateway.arbiter.paused()


def test_chunked_body_is_read(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})
    # urllib sends the body chunk-encoded when this header is set, as streaming HTTP clients do.
    status, text = raw(server + "/pause", "POST", {"Transfer-Encoding": "chunked"}, json.dumps({"minutes": 1}).encode())
    assert status == 200 and json.loads(text)["paused"]
    gateway.arbiter.resume()


def test_unexpected_error_still_answers(server, monkeypatch):
    def boom():
        raise RuntimeError("boom")
    monkeypatch.setattr(gateway, "summary", boom)
    status, text = raw(server + "/stats")
    assert status == 500 and "RuntimeError" in text
    assert raw(server + "/")[0] == 200  # and the gateway keeps serving


def test_thinking_is_asked_for_and_given_room(server, monkeypatch):
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})
    sent = {}

    def fake_watched(path, payload):
        sent.update(payload)
        yield {"message": {"content": "ok", "thinking": "hmm"}, "done": False}
        yield {"message": {"content": ""}, "done": True}
    monkeypatch.setattr(gateway, "watched", fake_watched)
    msg = [{"role": "user", "content": "hi"}]
    status, body = post(server + "/v1/chat/completions", {"messages": msg, "max_tokens": 100, "reasoning_effort": "medium"})
    assert status == 200 and json.loads(body)["choices"][0]["message"]["content"] == "ok"  # no thinking in the answer
    assert sent["think"] is True and sent["options"]["num_predict"] > 100
    post(server + "/v1/chat/completions", {"messages": msg, "max_tokens": 100})
    assert sent["think"] is False and sent["options"]["num_predict"] == 100
    assert gateway.thinking("gpt-oss:20b", "high") == "high"
    assert post(server + "/v1/chat/completions", {"messages": msg, "reasoning_effort": "max"})[0] == 400


def test_ollama_stream_false_is_watched_and_joined(server, monkeypatch):
    # Found by Claude's review: stream:false went through a plain relay, so a game starting couldn't stop it.
    monkeypatch.setattr(gateway, "gpu_state", lambda: {"free": 13000, "util": 5, "ours": {}})

    def fake_watched(path, payload):
        assert payload["stream"] is True
        yield {"message": {"role": "assistant", "content": "po", "thinking": "hm"}, "done": False}
        yield {"message": {"role": "assistant", "content": "ng"}, "done": False}
        yield {"message": {"role": "assistant", "content": ""}, "done": True, "eval_count": 2}
    monkeypatch.setattr(gateway, "watched", fake_watched)
    status, body = post(server + "/api/chat", {"model": "homerig", "stream": False, "messages": []})
    reply = json.loads(body)
    assert status == 200 and reply["message"]["content"] == "pong" and reply["message"]["thinking"] == "hm"
    assert reply["done"] and reply["eval_count"] == 2

    def interrupted(path, payload):
        yield {"response": "par", "done": False}
        raise gateway.Yielded("a game started (Wow.exe), so homerig stopped to give it the GPU")
    monkeypatch.setattr(gateway, "watched", interrupted)
    status, body = post(server + "/api/generate", {"model": "homerig", "stream": False, "prompt": "x"})
    assert status == 503 and "Wow.exe" in json.loads(body)["error"]


def test_gateway_models_override_the_chat_models(monkeypatch):
    monkeypatch.setattr(gateway, "installed", lambda m: True)
    monkeypatch.setitem(gateway.GW, "models", {"orchestrator": "qwen3:14b-work"})
    g = {"free": 15000, "util": 5, "ours": {}}
    assert gateway.plan("homerig", g)[0] == "qwen3:14b-work"
    assert gateway.plan("qwen3:14b-work", g)[0] == "qwen3:14b-work"
    assert gateway.context_for("qwen3:14b-work") == gateway.CONFIG["orchestrator"]["num_ctx"]
    monkeypatch.setattr(gateway, "installed", lambda m: m != "qwen3:14b-work")  # not pulled yet: the light tier
    assert gateway.plan("homerig", g)[0] == gateway.CONFIG["orchestrator_light"]["model"]
