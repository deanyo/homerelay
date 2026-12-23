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


def test_ollama_and_lmstudio_probes_404(server):
    for path in ("/api/tags", "/api/v0/models"):
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(server + path)
        assert e.value.code == 404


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
