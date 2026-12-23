"""homerig gateway: a GPU-aware, OpenAI-compatible front for Ollama.

MCP clients such as houtini-lm (or anything OpenAI-compatible) talk to this instead of Ollama:

  - model "homerig" routes per request: 14B if it fits in free VRAM, else 8B, else an instant
    503 "GPU busy" so the caller (e.g. Claude) does the job itself instead of waiting.
  - streams under relay's watchdog: a model that never starts or crawls is cut off, before
    the response starts (503) or mid-stream (an SSE error chunk, which clients treat as truncated).
  - one generation at a time (there is one GPU); bearer-token auth when bound beyond localhost.

Run:  homerig gateway            (listens on config gateway.host:port, default 127.0.0.1:11435)
"""

import json
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, gpu
from .config import CONFIG, LOGS
from .engine import GpuStall, fits, gpu_state, installed, ollama_up, unload_except

GW = CONFIG["gateway"]
VIRTUAL = "homerig"
ALIASES = {VIRTUAL, "homerelay", "relay"}  # older names, kept so existing configs keep working
GPU_LOCK = threading.Lock()
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
LOG = LOGS / "gateway.jsonl"


def token():
    """Bearer token, created once. Only enforced when listening beyond localhost."""
    path = LOGS / "gateway_token"
    if not path.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(24), encoding="utf-8")
    return path.read_text(encoding="utf-8").strip()


def log(entry):
    LOGS.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}) + "\n")


def plan(requested, g):
    """Where a request would go, without side effects: (ollama model, keep_alive) or (None, reason)."""
    busy = g is not None and g["util"] >= CONFIG["gpu"]["busy_util_pct"]
    keep = CONFIG["gpu"]["keep_alive_busy"] if busy else CONFIG["gpu"]["keep_alive"]
    tiers = [t for t in ("orchestrator", "orchestrator_light") if requested in ALIASES or requested == CONFIG[t]["model"]]
    if not tiers:  # a model outside homerig's tiers: pass through unchecked
        return requested, keep
    when_busy = CONFIG["gpu"].get("when_busy", "light")
    if when_busy == "main" and requested in ALIASES:
        return CONFIG["orchestrator"]["model"], keep
    if when_busy in ("skip", "cloud") and not fits("orchestrator", g):
        tiers = []  # the gateway can't reach the cloud itself; the caller does the job instead
    for t in tiers:
        model = CONFIG[t]["model"]
        if fits(t, g) and (t == "orchestrator" or installed(model)):
            return model, keep
    free = f"{g['free'] / 1024:.1f} GB" if g else "unknown"
    return None, f"local GPU busy ({free} VRAM free, likely a game). Do this task yourself."


def route(requested):
    """plan(), then free the VRAM our other models hold so the chosen one has room."""
    g = gpu_state()
    model, keep = plan(requested, g)
    if model and requested in ALIASES:
        unload_except(model, g)
    return model, keep


def flatten(content):
    """OpenAI content may be a list of parts; Ollama wants a string."""
    if isinstance(content, list):
        return "".join(p.get("text", "") for p in content if isinstance(p, dict))
    return content or ""


def ollama_stream(body, model, keep):
    """Yield Ollama /api/chat chunks for an OpenAI request; raises GpuStall on stall or crawl."""
    # Same num_ctx as the relay UI uses for this model, so switching between them doesn't force a reload.
    ctx = next((CONFIG[t]["num_ctx"] for t in ("orchestrator", "orchestrator_light") if CONFIG[t]["model"] == model),
               GW["num_ctx"])
    opts = {"num_ctx": ctx}
    if body.get("temperature") is not None:
        opts["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        opts["top_p"] = body["top_p"]
    limit = body.get("max_completion_tokens") or body.get("max_tokens")
    if limit:
        opts["num_predict"] = limit
    payload = {"model": model, "stream": True, "think": False, "keep_alive": keep, "options": opts,
               "messages": [{"role": m.get("role", "user"), "content": flatten(m.get("content"))}
                            for m in body.get("messages", [])]}
    req = urllib.request.Request(CONFIG["ollama_url"] + "/api/chat", json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    wd = CONFIG["watchdog"]
    tokens, first = 0, None
    try:
        with urllib.request.urlopen(req, timeout=wd["first_token_s"]) as r:
            for line in r:
                chunk = json.loads(line)
                if "error" in chunk:
                    raise GpuStall(f"ollama: {chunk['error']}")
                tokens += 1
                now = time.time()
                first = first or now
                tps = (tokens - 1) / (now - first) if now > first else 0
                if tokens > wd["warmup_tokens"] and tps < wd["min_tps"]:
                    raise GpuStall(f"local model crawling at {tps:.1f} tok/s (GPU contended). Do this task yourself.")
                yield chunk
                if chunk.get("done"):
                    return
    except (TimeoutError, urllib.error.URLError) as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            raise GpuStall("local model gave no output in time (GPU contended). Do this task yourself.")
        raise


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # quiet; requests go to gateway.jsonl
        pass

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, message, kind="gpu_busy"):
        self.send_json(status, {"error": {"message": message, "type": kind}})

    def authorised(self):
        # Requests on the loopback listener come from this machine; anything else needs the token.
        if self.server.server_address[0] in LOOPBACK:
            return True
        if self.headers.get("Authorization", "") == f"Bearer {token()}":
            return True
        self.error(401, "missing or wrong bearer token", "auth")
        return False

    def do_GET(self):
        if not self.authorised():
            return
        if self.path.rstrip("/") == "/v1/models":
            ctx = GW["num_ctx"]
            models = [{"id": VIRTUAL, "object": "model", "owned_by": "homerig", "type": "llm",
                       "context_length": ctx, "max_context_length": ctx}]
            models += [{"id": CONFIG[t]["model"], "object": "model", "owned_by": "ollama", "type": "llm",
                        "context_length": ctx, "max_context_length": ctx}
                       for t in ("orchestrator", "orchestrator_light")]
            self.send_json(200, {"object": "list", "data": models})
        elif self.path.rstrip("/") == "/health":
            g = gpu_state()
            model, why = plan(VIRTUAL, g)
            self.send_json(200, {"ok": ollama_up(), "version": __version__, "gpu": gpu.probe(),
                                 "route": model, "reason": None if model else why, "context": GW["num_ctx"]})
        else:
            # Includes LM Studio's /api/v0/models and Ollama's /api/tags: answering 404 makes
            # houtini-lm fall through to /v1/models, where we advertise the real context size.
            self.error(404, "not found", "not_found")

    def do_POST(self):
        if not self.authorised():
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0)) or 0) or b"{}")
        path = self.path.rstrip("/")
        if path == "/v1/embeddings":
            return self.passthrough(path, body)
        if path != "/v1/chat/completions":
            return self.error(404, "not found", "not_found")
        start = time.time()
        if not GPU_LOCK.acquire(timeout=GW["queue_wait_s"]):
            log({"outcome": "queue_full"})
            return self.error(503, "local model busy with another request. Do this task yourself.")
        try:
            self.chat(body, start)
        finally:
            GPU_LOCK.release()

    def chat(self, body, start):
        model, keep = route(body.get("model", VIRTUAL))
        if model is None:
            log({"outcome": "busy", "reason": keep})
            return self.error(503, keep)
        stream = bool(body.get("stream"))
        cid, created = f"chatcmpl-{secrets.token_hex(6)}", int(time.time())
        chunks = ollama_stream(body, model, keep)
        content, usage, started = [], {}, False
        try:
            for c in chunks:
                text = c.get("message", {}).get("content", "")
                if c.get("done"):
                    usage = {"prompt_tokens": c.get("prompt_eval_count", 0),
                             "completion_tokens": c.get("eval_count", 0)}
                    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
                if not stream:
                    content.append(text)
                    continue
                if not started:  # headers wait for the first chunk, so an early stall can still be a 503
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    started = True
                if text:
                    self.sse({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                              "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]})
        except GpuStall as e:
            log({"outcome": "stall", "model": model, "reason": str(e), "s": round(time.time() - start, 1)})
            if not started:
                return self.error(503, str(e))
            self.sse({"error": {"message": str(e), "type": "gpu_busy"}})  # clients mark the result truncated
            self.wfile.write(b"data: [DONE]\n\n")
            return
        except (urllib.error.HTTPError, OSError, ValueError) as e:  # Ollama down, unknown model, bad JSON
            msg = e.read().decode(errors="replace")[:300] if isinstance(e, urllib.error.HTTPError) else str(e)
            log({"outcome": "upstream_error", "model": model, "reason": msg})
            if not started:
                return self.error(502, f"ollama error: {msg}", "upstream")
            self.sse({"error": {"message": f"ollama error: {msg}", "type": "upstream"}})
            self.wfile.write(b"data: [DONE]\n\n")
            return
        log({"outcome": "ok", "model": model, "s": round(time.time() - start, 1), **usage})
        if not stream:
            return self.send_json(200, {
                "id": cid, "object": "chat.completion", "created": created, "model": model, "usage": usage,
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "".join(content)}}]})
        self.sse({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                  "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
        if (body.get("stream_options") or {}).get("include_usage"):
            self.sse({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                      "choices": [], "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")

    def sse(self, obj):
        self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
        self.wfile.flush()

    def passthrough(self, path, body):
        req = urllib.request.Request(CONFIG["ollama_url"] + path, json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                self.send_json(r.status, json.load(r))
        except urllib.error.HTTPError as e:
            self.error(e.code, e.read().decode(errors="replace")[:500], "upstream")
        except OSError as e:
            self.error(503, f"ollama unreachable: {e}", "upstream")


def serve(host, port, retry_s=30):
    """Listen on one address. A non-loopback address (e.g. Tailscale) may not exist yet at login, so keep retrying."""
    while True:
        try:
            server = ThreadingHTTPServer((host, port), Handler)
        except OSError as e:
            if host in LOOPBACK:
                raise
            print(f"can't listen on {host}:{port} yet ({e}); retrying in {retry_s}s", file=sys.stderr)
            time.sleep(retry_s)
            continue
        print(f"homerig gateway on http://{host}:{port}" + ("" if host in LOOPBACK else " (token required)"),
              file=sys.stderr)
        server.serve_forever()


def main():
    hosts = [GW["host"]]
    if GW.get("share_host") and GW["share_host"] != GW["host"]:
        hosts.append(GW["share_host"])
    if any(h not in LOOPBACK for h in hosts):
        token()  # make sure it exists before the first remote request
    threads = [threading.Thread(target=serve, args=(h, GW["port"]), daemon=True) for h in hosts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()


if __name__ == "__main__":
    main()
