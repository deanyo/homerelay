"""homerig gateway: a GPU-aware, OpenAI-compatible front for Ollama.

`homerig mcp`, houtini-lm, anything OpenAI-compatible, and anything that speaks Ollama's own API (point
OLLAMA_HOST at it) talks to this instead of Ollama:

  - model "homerig" routes per request: the main model if it fits in free VRAM, else the light one, else an
    instant 503 so the caller (e.g. Claude) does the job itself instead of waiting.
  - arbiter.py decides whether a game or a manual pause comes first (gpu.policy). With gaming_first, a game
    starting mid-answer stops the answer and unloads the models.
  - streams under a watchdog: a model that never starts, crawls or runs past the deadline is cut off, before
    the response starts (503) or mid-stream (an SSE error chunk, which clients treat as truncated).
  - OpenAI requests run one at a time (there is one GPU); Ollama-API requests queue in Ollama as usual.
  - beyond localhost, a request needs the bearer token, or must come from a device on your own tailnet
    (`tailscale whois`), since Ollama clients have no way to send a token.
  - logs outcomes, timings and token counts to gateway.jsonl, never prompts or answers.

Run:  homerig gateway            (listens on config gateway.host:port, default 127.0.0.1:11435)
"""

import ipaddress
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, arbiter, gpu
from .config import CONFIG, LOGS
from .engine import GpuStall, StreamIncomplete, fits, gpu_state, installed, ollama_up, unload_except
from .files import estimate_tokens as estimate_text

GW = CONFIG["gateway"]
VIRTUAL = "homerig"
ALIASES = {VIRTUAL, "homerelay", "relay"}  # older names, kept so existing configs keep working
TIERS = ("orchestrator", "orchestrator_light")
GPU_LOCK = threading.Lock()
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
# Browser-based apps that may call a local Ollama, as Ollama itself allows (plus localhost on any port).
APP_ORIGINS = ("app://", "file://", "tauri://", "vscode-webview://", "vscode-file://", "chrome-extension://",
               "moz-extension://", "safari-web-extension://")
LOG = LOGS / "gateway.jsonl"
OLLAMA_READ = {"/api/tags", "/api/ps", "/api/version"}           # GET, passed straight through
OLLAMA_RUN = {"/api/chat", "/api/generate", "/api/embed", "/api/embeddings"}  # go through the GPU checks
OLLAMA_MANAGE = {"/api/pull", "/api/push", "/api/create", "/api/copy", "/api/delete"}  # only on the PC itself
_owners = {}  # tailnet IP -> (is one of my devices, when checked)


class Yielded(GpuStall):
    """Stopped mid-answer because a game started or homerig was paused."""


class Busy(Exception):
    """Refused before starting; .reason says why."""


def token():
    """Bearer token, created once. Only enforced on listeners beyond localhost."""
    path = LOGS / "gateway_token"
    if not path.exists():
        LOGS.mkdir(parents=True, exist_ok=True)
        path.write_text(secrets.token_urlsafe(24), encoding="utf-8")
        if os.name == "posix":
            path.chmod(0o600)
    return path.read_text(encoding="utf-8").strip()


def log(entry):
    LOGS.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), **entry}) + "\n")


def context_for(model):
    """The num_ctx a model runs with here: its tier's, so the chat UI and gateway share a loaded copy."""
    return next((CONFIG[t]["num_ctx"] for t in TIERS if tier_model(t) == model), GW["num_ctx"])


def tier_model(tier):
    """The model the gateway runs for a tier: gateway.models can name different ones from the chat's, such as
    standard models for work while the chat uses abliterated ones (which score lower on work; bench/REPORT.md)."""
    return (GW.get("models") or {}).get(tier) or CONFIG[tier]["model"]


def model_mib(model):
    """Size on disk of an installed model in MiB (a floor for the VRAM it needs), or None."""
    try:
        with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/tags", timeout=3) as r:
            for m in json.load(r)["models"]:
                if m["name"] in (model, model + ":latest"):
                    return m.get("size", 0) // 2**20
    except (OSError, ValueError, KeyError):
        pass
    return None


def plan(requested, g, verdict=None):
    """Where a request would go, without side effects: (ollama model, keep_alive) or (None, reason)."""
    verdict = verdict or arbiter.assess(g)
    if verdict["yield"]:
        return None, f"{verdict['reason']}. Do this task yourself."
    busy = verdict["busy"] or (g is not None and g["util"] >= CONFIG["gpu"]["busy_util_pct"])
    keep = CONFIG["gpu"]["keep_alive_busy"] if busy else CONFIG["gpu"]["keep_alive"]
    free = f"{g['free'] / 1024:.1f} GB VRAM free" if g else "no GPU readings"
    tiers = [t for t in TIERS if requested in ALIASES or requested == tier_model(t)]
    if not tiers:  # a model outside homerig's tiers: check its size, since we don't know its settings
        if verdict["busy"]:
            return None, f"{verdict['reason']}. Ask for model \"homerig\", or do this task yourself."
        need = model_mib(requested)
        room = g["free"] + sum(g["ours"].values()) if g else None
        if room is not None and need and not g["ours"].get(requested) and room < need + CONFIG["gpu"]["headroom_mib"]:
            return None, f"{requested} needs about {need / 1024:.1f} GB and the GPU has {free}. Do this task yourself."
        return requested, keep
    when_busy = CONFIG["gpu"].get("when_busy", "light")
    squeezed = verdict["busy"] or not fits("orchestrator", g, tier_model("orchestrator"))
    if when_busy == "main" and requested in ALIASES:
        return tier_model("orchestrator"), keep
    if squeezed and when_busy in ("skip", "cloud"):
        tiers = []  # the gateway can't reach the cloud itself; the caller does the job instead
    elif verdict["busy"]:
        tiers = [t for t in tiers if t == "orchestrator_light"]
    for t in tiers:
        model = tier_model(t)
        if fits(t, g, model) and (model == CONFIG["orchestrator"]["model"] or installed(model)):
            return model, keep
    why = verdict["reason"] or "likely a game"
    return None, f"local GPU busy ({free}; {why}). Do this task yourself."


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
        return "".join(p["text"] for p in content if isinstance(p, dict) and isinstance(p.get("text"), str))
    return content if isinstance(content, str) else ""


def ollama_stream(body, model, keep):
    """Yield Ollama /api/chat chunks for an OpenAI request; raises GpuStall on stall, crawl, deadline or yield."""
    opts = {"num_ctx": context_for(model)}
    if body.get("temperature") is not None:
        opts["temperature"] = body["temperature"]
    if body.get("top_p") is not None:
        opts["top_p"] = body["top_p"]
    limit = body.get("max_completion_tokens") or body.get("max_tokens")
    think = thinking(model, body.get("reasoning_effort"))
    if limit:
        # Thinking tokens count against num_predict, so give them room or they eat the answer.
        opts["num_predict"] = limit + (think_budget(model) if think else 0)
    payload = {"model": model, "stream": True, "think": think, "keep_alive": keep, "options": opts,
               "messages": [{"role": m.get("role", "user"), "content": flatten(m.get("content"))}
                            for m in body.get("messages", [])]}
    yield from watched("/api/chat", payload)


def thinking(model, effort):
    """Ollama's think value for an OpenAI reasoning_effort. Off unless asked for (or gateway.think is on): thinking
    makes answers several times slower, but measurably more accurate on reasoning tasks (bench/REPORT.md)."""
    if effort is None:
        effort = "medium" if GW.get("think") else "none"
    if effort in ("none", "minimal"):
        return False
    return effort if "gpt-oss" in model else True  # gpt-oss takes a level and can't turn thinking off


def think_budget(model):
    """Tokens set aside for thinking: a quarter of the context, at most 8000."""
    return min(8000, context_for(model) // 4)


def watched(path, payload):
    """Stream an Ollama endpoint, raising GpuStall if it never starts, crawls, overruns or must yield to a game."""
    req = urllib.request.Request(CONFIG["ollama_url"] + path, json.dumps(payload).encode(),
                                 {"Content-Type": "application/json"})
    wd = CONFIG["watchdog"]
    tokens, first, start, checked = 0, None, time.time(), time.time()
    try:
        # Closing the connection (leaving this block early) makes Ollama stop generating.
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
                if now - start > GW["deadline_s"]:
                    raise GpuStall(f"local model still going after {GW['deadline_s']}s. Do this task yourself.")
                if now - checked > 2:
                    checked = now
                    why = arbiter.should_stop()
                    if why:
                        raise Yielded(f"{why}. Do this task yourself.")
                chunk["_ttft"] = round(first - start, 2)
                yield chunk
                if chunk.get("done"):
                    return
    except (TimeoutError, urllib.error.URLError) as e:
        if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError):
            raise GpuStall("local model gave no output in time (GPU contended). Do this task yourself.")
        raise
    raise StreamIncomplete("Ollama ended the answer early (it may have crashed or been restarted). Do this task yourself.")


def estimate_tokens(body):
    return estimate_text("\n".join(flatten(m.get("content")) for m in body.get("messages", [])))


def looks_truncated(prompt_tokens, ctx, estimate):
    """Ollama cuts an over-long prompt to half the window, so a prompt count of exactly ctx/2 on a request we
    expected to be bigger means it was cut. A backstop: the estimate check before sending should prevent it."""
    return bool(prompt_tokens) and abs(prompt_tokens - ctx // 2) <= 16 and estimate > ctx * 0.75


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 120  # an idle or stalled connection is dropped instead of holding a thread forever

    def log_message(self, *args):  # quiet; requests go to gateway.jsonl
        pass

    def send_json(self, status, obj):
        data = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if status >= 400:
            self.send_header("Connection", "close")  # any unread request body can't confuse the next request
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, message, kind="gpu_busy", **extra):
        self.send_json(status, {"error": {"message": message, "type": kind, **extra}})

    def authorised(self):
        # A web page in a browser on this machine can reach the loopback listener too, so first turn away
        # requests addressed to a name we don't answer to (DNS rebinding) or sent by a web page (cross-site).
        if not allowed_host(self.headers.get("Host", "")):
            self.send_json(403, {"error": "homerig doesn't answer to that Host name; add it to gateway.allowed_hosts"})
            return False
        origin = self.headers.get("Origin")
        if origin and not allowed_origin(origin):
            self.send_json(403, {"error": "requests from web pages are refused; add the origin to gateway.allowed_origins"})
            return False
        # Requests on the loopback listener come from this machine; anything else needs the token or must come
        # from one of the owner's own devices on the tailnet.
        if self.server.server_address[0] in LOOPBACK:
            return True
        sent = self.headers.get("Authorization", "")
        if secrets.compare_digest(sent.encode(), f"Bearer {token()}".encode()):
            return True
        if self.connection.getsockname()[0].startswith("100.") and my_device(self.client_address[0]):
            return True
        self.error(401, "missing or wrong bearer token (or connect from one of your own devices on Tailscale)", "auth")
        return False

    def read_body(self):
        """The JSON request body as a dict, or None after sending a 4xx."""
        cap = GW["max_request_mb"] * 2**20
        if "chunked" in self.headers.get("Transfer-Encoding", "").lower():
            raw = self.read_chunked(cap)
        else:
            try:
                size = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                size = -1
            raw = self.rfile.read(size) if 0 <= size <= cap else None
        if raw is None:
            self.error(413, f"request body must be under {GW['max_request_mb']} MB", "invalid_request")
            return None
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            self.error(400, "request body isn't valid JSON", "invalid_request")
            return None
        problem = bad_request(body)
        if problem:
            self.error(400, problem, "invalid_request")
            return None
        return body

    def read_chunked(self, cap):
        """A Transfer-Encoding: chunked body, or None if it's malformed or bigger than cap."""
        out = b""
        while True:
            try:
                size = int(self.rfile.readline(64).split(b";")[0].strip(), 16)
            except ValueError:
                return None
            if size < 0 or len(out) + size > cap:
                return None
            if size == 0:
                while self.rfile.readline(1024).strip():  # trailer headers, up to the blank line
                    pass
                return out
            out += self.rfile.read(size)
            self.rfile.readline(8)

    def handle_one_request(self):
        # One malformed request must not drop the connection without an answer or kill anything else.
        self.replied = False
        try:
            super().handle_one_request()
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as e:  # noqa: BLE001
            log({"outcome": "error", "reason": f"{type(e).__name__}: {e}"[:300], "path": getattr(self, "path", "")})
            self.close_connection = True
            if not self.replied:
                try:
                    self.send_json(500, {"error": f"homerig hit an internal error: {type(e).__name__}"})
                except OSError:
                    pass

    def send_response(self, *args, **kwargs):
        self.replied = True
        super().send_response(*args, **kwargs)

    def do_GET(self):
        if not self.authorised():
            return
        path = self.path.split("?")[0].rstrip("/")
        if path == "/v1/models":
            entries = [(VIRTUAL, "homerig", GW["num_ctx"])]
            entries += [(tier_model(t), "ollama", context_for(tier_model(t))) for t in TIERS]
            self.send_json(200, {"object": "list", "data": [
                {"id": m, "object": "model", "owned_by": owner, "type": "llm", "context_length": ctx,
                 "max_context_length": ctx} for m, owner, ctx in entries]})
        elif path == "/health":
            self.send_json(200, health())
        elif path == "/stats":
            self.send_json(200, summary())
        elif path == "/api/tags":
            self.relay("GET", path, change=with_virtual_model)
        elif path in OLLAMA_READ:
            self.relay("GET", path)
        elif path == "" or path == "/":
            self.send_text("Ollama is running")  # what Ollama answers, and what Ollama clients probe for
        else:
            self.error(404, "not found", "not_found")

    def do_HEAD(self):
        # The ollama CLI sends HEAD / as a heartbeat before every command.
        if not self.authorised():
            return
        self.send_response(200 if self.path.split("?")[0].rstrip("/") == "" else 404)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_DELETE(self):
        # ollama rm sends DELETE /api/delete.
        if self.authorised():
            self.send_json(403, {"error": "manage models on the PC itself (ollama pull/rm there), not through homerig"})

    def do_POST(self):
        if not self.authorised():
            return
        path = self.path.split("?")[0].rstrip("/")
        if path in ("/pause", "/resume"):
            return self.pause_resume(path)
        if path in OLLAMA_MANAGE:
            body = self.read_body()
            if body is None:
                return None
            name = body.get("model") or body.get("name")
            if path == "/api/pull" and isinstance(name, str):  # `ollama run` pulls a model it can't find
                return self.send_json(403, {"error": f"{name} isn't installed on the GPU machine. To add it, run "
                                                     f"`ollama pull {name}` on that PC."})
            return self.send_json(403, {"error": "manage models on the PC itself (ollama pull/rm there), not through homerig"})
        if path in OLLAMA_RUN or path == "/api/show":
            body = self.read_body()
            return None if body is None else self.ollama(path, body)
        if path not in ("/v1/chat/completions", "/v1/embeddings"):
            return self.error(404, "not found", "not_found")
        body = self.read_body()
        if body is None:
            return
        if path == "/v1/embeddings":
            return self.embeddings(body)
        start = time.time()
        if not GPU_LOCK.acquire(timeout=GW["queue_wait_s"]):
            log({"outcome": "queue_full"})
            return self.error(503, "local model busy with another request. Do this task yourself.")
        try:
            arbiter.generating.set()
            self.chat(body, start)
        finally:
            arbiter.generating.clear()
            GPU_LOCK.release()

    def send_text(self, text):
        data = text.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def relay(self, method, path, body=None, timeout=30, change=None):
        """Pass a request to Ollama and send back its answer, optionally changed by change(answer)."""
        req = urllib.request.Request(CONFIG["ollama_url"] + path, json.dumps(body).encode() if body is not None else None,
                                     {"Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                answer = json.load(r)
            self.send_json(r.status, change(answer) if change else answer)
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")[:500]
            try:
                self.send_json(e.code, json.loads(text))
            except ValueError:
                self.send_json(e.code, {"error": text})
        except (OSError, ValueError) as e:
            self.send_json(502, {"error": f"ollama unreachable: {e}"})

    def ollama(self, path, body):
        """Ollama's own API, for clients pointed here with OLLAMA_HOST. Running a model goes through the same GPU
        checks as everything else; errors use Ollama's {"error": "..."} shape."""
        if path == "/api/show":
            if body.get("model") in ALIASES or body.get("name") in ALIASES:  # describe what "homerig" runs on
                body["model"] = tier_model("orchestrator")
                body.pop("name", None)
            return self.relay("POST", path, body)
        model, keep = route(body.get("model") or "")
        if model is None:
            log({"outcome": "busy", "api": "ollama", "reason": keep})
            return self.send_json(503, {"error": keep.replace(" Do this task yourself.", "")})
        body["model"], body["keep_alive"] = model, keep  # our keep_alive, so a client can't pin VRAM a game needs
        # Same num_ctx as homerig's own use, so there's one loaded copy. A client may ask for less, not more: a huge
        # window can push the model out of VRAM. Raise it in homerig's config instead.
        opts = body["options"] = body.get("options") if isinstance(body.get("options"), dict) else {}
        try:
            opts["num_ctx"] = min(int(opts.get("num_ctx") or context_for(model)), context_for(model))
        except (TypeError, ValueError):
            opts["num_ctx"] = context_for(model)
        start = time.time()
        if path in ("/api/embed", "/api/embeddings"):
            log({"outcome": "ok", "api": "ollama", "path": path, "model": model})
            return self.relay("POST", path, body, timeout=GW["deadline_s"])
        # Always stream from Ollama, so the watchdog can stop it for a game; a stream:false client gets one reply
        # put together here.
        whole = body.get("stream") is False
        body["stream"] = True
        arbiter.generating.set()
        started, final, parts = False, {}, []
        try:
            for chunk in watched(path, body):
                chunk.pop("_ttft", None)
                if whole:
                    parts.append(chunk)
                    final = chunk if chunk.get("done") else final
                    continue
                if not started:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    started = True
                self.wfile.write((json.dumps(chunk) + "\n").encode())
                self.wfile.flush()
                if chunk.get("done"):
                    final = chunk
        except GpuStall as e:
            msg = str(e).replace(" Do this task yourself.", "")
            log({"outcome": "yielded" if isinstance(e, Yielded) else "stall", "api": "ollama", "model": model, "reason": msg})
            if isinstance(e, Yielded):
                unload_except(None, gpu_state())
            if not started:
                return self.send_json(503, {"error": msg})
            self.wfile.write((json.dumps({"error": msg}) + "\n").encode())
            return
        except (urllib.error.HTTPError, OSError, ValueError) as e:
            msg = e.read().decode(errors="replace")[:300] if isinstance(e, urllib.error.HTTPError) else str(e)
            log({"outcome": "upstream_error", "api": "ollama", "model": model, "reason": msg})
            if not started and isinstance(e, urllib.error.HTTPError):  # Ollama's own answer, e.g. 404 model not found
                try:
                    return self.send_json(e.code, json.loads(msg))
                except ValueError:
                    return self.send_json(e.code, {"error": msg})
            if not started:
                return self.send_json(502, {"error": f"ollama: {msg}"})
            self.wfile.write((json.dumps({"error": f"ollama: {msg}"}) + "\n").encode())
            return
        finally:
            arbiter.generating.clear()
        log({"outcome": "ok", "api": "ollama", "path": path, "model": model, "s": round(time.time() - start, 1),
             "prompt_tokens": final.get("prompt_eval_count", 0), "completion_tokens": final.get("eval_count", 0)})
        if whole:
            self.send_json(200, joined(parts, final))

    def pause_resume(self, path):
        body = self.read_body()
        if body is None:
            return
        if path == "/pause":
            reason = arbiter.pause(body.get("minutes"))
            unload_except(None, gpu_state())
            log({"outcome": "paused"})
            return self.send_json(200, {"paused": True, "reason": reason})
        arbiter.resume()
        log({"outcome": "resumed"})
        self.send_json(200, {"paused": False})

    def embeddings(self, body):
        if body.get("model") in ALIASES or not body.get("model"):  # a chat model makes poor embeddings
            return self.error(400, "name an embedding model, such as qwen3-embedding:0.6b or nomic-embed-text",
                              "invalid_request")
        texts = body.get("input")
        texts = [texts] if isinstance(texts, str) else texts
        if not isinstance(texts, list) or not all(isinstance(t, str) for t in texts):
            return self.error(400, "input must be a string or a list of strings", "invalid_request")
        model, keep = route(body["model"])
        if model is None:
            log({"outcome": "busy", "kind": "embeddings", "reason": keep})
            return self.error(503, keep)
        # Ollama's own /api/embed, so homerig's keep_alive applies to the model that was actually checked.
        req = urllib.request.Request(CONFIG["ollama_url"] + "/api/embed",
                                     json.dumps({"model": model, "input": texts, "keep_alive": keep}).encode(),
                                     {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=GW["deadline_s"]) as r:
                out = json.load(r)
        except urllib.error.HTTPError as e:
            return self.error(e.code, e.read().decode(errors="replace")[:500], "upstream")
        except (OSError, ValueError) as e:
            return self.error(503, f"ollama unreachable: {e}", "upstream")
        log({"outcome": "ok", "kind": "embeddings", "model": model, "inputs": len(texts)})
        n = out.get("prompt_eval_count", 0)
        self.send_json(200, {"object": "list", "model": model, "usage": {"prompt_tokens": n, "total_tokens": n},
                             "data": [{"object": "embedding", "index": i, "embedding": v}
                                      for i, v in enumerate(out.get("embeddings", []))]})

    def chat(self, body, start):
        model, keep = route(body.get("model", VIRTUAL))
        if model is None:
            log({"outcome": "busy", "reason": keep})
            return self.error(503, keep)
        ctx = context_for(model)
        limit = body.get("max_completion_tokens") or body.get("max_tokens") or 1024
        reserve = min(int(limit), ctx // 4)
        if thinking(model, body.get("reasoning_effort")):
            reserve += think_budget(model)  # thinking takes room in the context too
        estimate = estimate_tokens(body)
        if estimate + reserve > ctx:  # Ollama would silently drop the start of the prompt
            log({"outcome": "too_large", "model": model, "estimate": estimate, "context": ctx})
            return self.error(413, f"request is about {estimate} tokens but {model.split('/')[-1]} has a {ctx}-token "
                              f"context here (with {reserve} kept for the answer). Split the input or send less.",
                              "context_length_exceeded", context=ctx, estimate=estimate)
        stream = bool(body.get("stream"))
        cid, created = f"chatcmpl-{secrets.token_hex(6)}", int(time.time())
        content, usage, started, finish, ttft = [], {}, False, "stop", None
        try:
            for c in ollama_stream(body, model, keep):
                text = c.get("message", {}).get("content", "")
                ttft = c.get("_ttft", ttft)
                if c.get("done"):
                    usage = {"prompt_tokens": c.get("prompt_eval_count", 0),
                             "completion_tokens": c.get("eval_count", 0)}
                    usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
                    finish = "length" if c.get("done_reason") == "length" else "stop"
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
            outcome = "yielded" if isinstance(e, Yielded) else "incomplete" if isinstance(e, StreamIncomplete) else "stall"
            log({"outcome": outcome, "model": model, "reason": str(e), "s": round(time.time() - start, 1)})
            if outcome == "yielded":
                unload_except(None, gpu_state())
            if not started:
                return self.error(503, str(e), "gpu_busy" if outcome != "incomplete" else "upstream")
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
        seconds = round(time.time() - start, 1)
        log({"outcome": "ok", "model": model, "s": seconds, "ttft": ttft, "finish": finish, **usage})
        meta = {"model": model, "seconds": seconds, "ttft": ttft, "finish": finish, "context": ctx, "warnings": []}
        if looks_truncated(usage.get("prompt_tokens"), ctx, estimate):
            meta["warnings"].append("input_truncated")
        if not stream:
            return self.send_json(200, {
                "id": cid, "object": "chat.completion", "created": created, "model": model, "usage": usage,
                "homerig": meta,
                "choices": [{"index": 0, "finish_reason": finish,
                             "message": {"role": "assistant", "content": "".join(content)}}]})
        self.sse({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                  "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        if (body.get("stream_options") or {}).get("include_usage"):
            self.sse({"id": cid, "object": "chat.completion.chunk", "created": created, "model": model,
                      "choices": [], "usage": usage})
        self.wfile.write(b"data: [DONE]\n\n")

    def sse(self, obj):
        self.wfile.write(f"data: {json.dumps(obj)}\n\n".encode())
        self.wfile.flush()


def joined(parts, final):
    """Streamed Ollama chunks as the single reply Ollama gives with stream:false."""
    out = dict(final)
    if any("message" in p for p in parts):  # /api/chat
        msgs = [p.get("message") or {} for p in parts]
        message = {"role": "assistant", "content": "".join(m.get("content", "") for m in msgs)}
        thinking = "".join(m.get("thinking", "") for m in msgs)
        calls = [c for m in msgs for c in m.get("tool_calls") or []]
        message.update({"thinking": thinking} if thinking else {}, **({"tool_calls": calls} if calls else {}))
        out["message"] = message
    else:  # /api/generate
        out["response"] = "".join(p.get("response", "") for p in parts)
        thinking = "".join(p.get("thinking", "") for p in parts)
        if thinking:
            out["thinking"] = thinking
    return out


def with_virtual_model(tags):
    """Ollama's model list plus "homerig", which runs on whichever of your models fits on the GPU at the time."""
    models = tags.get("models") or []
    main = next((m for m in models if m.get("name") == tier_model("orchestrator")), None)
    if main:
        models.insert(0, {**main, "name": VIRTUAL, "model": VIRTUAL})
    return {**tags, "models": models}


def bad_request(body):
    """Why a request body can't be used, or None. Catches wrong types before they turn into a crash further in."""
    if not isinstance(body, dict):
        return "expected a JSON object"
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v == v and abs(v) != float("inf")  # noqa: E731
    if "model" in body and body["model"] is not None and not isinstance(body["model"], str):
        return "model must be a string"
    messages = body.get("messages", [])
    if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
        return "messages must be a list of objects"
    if any(not isinstance(m.get("content"), (str, list, type(None))) for m in messages):
        return "message content must be a string or a list of parts"
    for key in ("max_tokens", "max_completion_tokens"):
        if body.get(key) is not None and not (isinstance(body[key], int) and not isinstance(body[key], bool)
                                              and body[key] > 0):
            return f"{key} must be a positive whole number"
    for key in ("temperature", "top_p"):
        if body.get(key) is not None and not number(body[key]):
            return f"{key} must be a number"
    if "minutes" in body and body["minutes"] is not None and not (number(body["minutes"])
                                                                   and 0 < body["minutes"] <= 7 * 24 * 60):
        return "minutes must be a number between 0 and 10080 (a week)"
    if body.get("reasoning_effort") not in (None, "none", "minimal", "low", "medium", "high"):
        return "reasoning_effort must be none, minimal, low, medium or high"
    if "options" in body and not isinstance(body["options"], (dict, type(None))):
        return "options must be an object"
    return None


def host_part(value):
    """'Example.com:11435' -> 'example.com', '[::1]:11435' -> '::1'."""
    value = value.strip().lower()
    if value.startswith("["):
        return value[1:].split("]")[0]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def allowed_host(header):
    """True for a Host header naming this machine: an IP address, localhost, its own name, a Tailscale name, or one
    listed in gateway.allowed_hosts. Any other name is a DNS-rebinding page posing as a different site."""
    host = host_part(header)
    if not host:
        return False
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    me = socket.gethostname().lower()
    return (host == "localhost" or host.endswith((".localhost", ".ts.net", ".local", ".lan", ".home.arpa", ".internal"))
            or host in (me, me.split(".")[0]) or host in [h.lower() for h in GW.get("allowed_hosts", [])])


def allowed_origin(origin):
    """True for an Origin header from this machine (localhost on any port) or an app, as Ollama allows."""
    origin = origin.strip().lower()
    if origin.startswith(APP_ORIGINS) or origin in [o.lower() for o in GW.get("allowed_origins", [])]:
        return True
    rest = origin.split("://", 1)[1] if "://" in origin else ""
    return host_part(rest) in LOOPBACK | {"0.0.0.0"}


def tailscale():
    """The tailscale CLI. The gateway often starts at login with a short PATH, so also try the usual install spots."""
    for c in (shutil.which("tailscale"), r"C:\Program Files\Tailscale\tailscale.exe",
              "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if c and Path(c).exists():
            return c
    return "tailscale"


def my_device(ip):
    """True if ip is one of the gateway owner's own devices on their tailnet (same Tailscale user, not a tagged or
    shared node). Lets Ollama clients, which can't send a token, in from your own laptop and nobody else's."""
    if not GW.get("trust_own_devices", True) or not ip.startswith("100."):
        return False
    known = _owners.get(ip)
    if known and time.time() - known[1] < 300:
        return known[0]
    ok = False
    try:
        # Flags go before the IP: `tailscale whois <ip> --json` is rejected as "too many arguments".
        # CREATE_NO_WINDOW: the gateway runs under pythonw, and a console program would flash a window mid-game.
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        run = lambda cmd, *a: json.loads(subprocess.run([tailscale(), cmd, "--json", *a], capture_output=True,  # noqa: E731
                                                        text=True, timeout=5, creationflags=flags).stdout)
        me, peer = run("status")["Self"]["UserID"], run("whois", ip)["Node"]
        ok = peer.get("User") == me and not peer.get("Tags")
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        ok = False
    _owners[ip] = (ok, time.time())
    return ok


def health():
    g = gpu_state()
    verdict = arbiter.assess(g)
    model, why = plan(VIRTUAL, g, verdict)
    return {"ok": ollama_up(), "version": __version__, "gpu": gpu.probe(), "state": verdict["state"],
            "policy": verdict["policy"], "games": verdict["games"], "route": model,
            "reason": None if model else why, "context": context_for(model) if model else GW["num_ctx"]}


def summary(path=None, days=None):
    """Totals from gateway.jsonl (outcomes, timings, token counts; there's no content in it to leak)."""
    path = path or LOG
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - days * 86400)) if days else ""
    out = {"requests": 0, "ok": 0, "refused_busy": 0, "stopped": 0, "too_large": 0, "errors": 0,
           "prompt_tokens": 0, "completion_tokens": 0, "local_seconds": 0.0, "models": {}}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("ts", "") < since or e.get("outcome") in ("paused", "resumed", "released", "recovered"):
            continue
        out["requests"] += 1
        kind = e.get("outcome")
        if kind == "ok":
            out["ok"] += 1
            out["prompt_tokens"] += e.get("prompt_tokens", 0)
            out["completion_tokens"] += e.get("completion_tokens", 0)
            out["local_seconds"] += e.get("s", 0)
            name = (e.get("model") or "?").split("/")[-1]
            out["models"][name] = out["models"].get(name, 0) + 1
        elif kind in ("busy", "queue_full"):
            out["refused_busy"] += 1
        elif kind in ("stall", "yielded", "incomplete"):
            out["stopped"] += 1
        elif kind == "too_large":
            out["too_large"] += 1
        else:
            out["errors"] += 1
    out["local_seconds"] = round(out["local_seconds"], 1)
    return out


def monitor(every=5):
    """Watch for a game or a pause while idle too, and give the VRAM back as soon as one appears."""
    yielding = False
    while True:
        try:
            g = gpu_state()
            verdict = arbiter.assess(g)
            if verdict["yield"] and not yielding:
                unload_except(None, g)
                log({"outcome": "released", "state": verdict["state"], "reason": verdict["reason"]})
            elif yielding and not verdict["yield"]:
                log({"outcome": "recovered", "state": verdict["state"]})
            yielding = verdict["yield"]
        except Exception as e:  # the monitor must never take the gateway down
            print(f"monitor: {e}", file=sys.stderr)
        time.sleep(every)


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
    threads.append(threading.Thread(target=monitor, daemon=True))
    for t in threads:
        t.start()
    for t in threads[:-1]:
        t.join()


if __name__ == "__main__":
    main()
