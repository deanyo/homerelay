"""`homerig mcp`: an MCP server (stdio) that lets Claude Code use your GPU.

It's a thin client of the homerig gateway. The gateway runs where the GPU is; this runs wherever Claude Code runs:

  same machine     remote.url unset, so it talks to the local gateway on 127.0.0.1
  laptop + PC      `homerig connect` stores the PC's address and token in remote.url / remote.token

Files are read here, on the machine Claude Code is working on, and only their text is sent to the GPU.
"""

import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import __version__
from .config import CONFIG
from .files import FileError, Folder, estimate_tokens

PROTOCOL = "2025-06-18"
MAX_FILE_CHARS = 2_000_000  # whole files are read, then cut to the model's context by estimated tokens

TOOLS = [
    {"name": "local_task",
     "description": ("Run a self-contained task on the user's own GPU with a smaller local model, free and without "
                     "using your context. Good for bounded, low-judgement work: finding errors in logs, labelling "
                     "items by category, pulling fields out of text, reading test output, answering from a long "
                     "document, small self-contained functions. Poor at code or security review and at finding a "
                     "few needles in a very large file; do those yourself. It thinks before answering, so a call "
                     "can take a minute or two. Pass file paths rather than pasting contents; they're read from disk "
                     "and only the result comes back. Verify anything you act on. The first line of the result is a "
                     "status: ok, "
                     "partial (input or answer was cut), busy (the user is gaming or the GPU is full), "
                     "unreachable or error. On anything but ok or partial, do the task yourself."),
     "inputSchema": {"type": "object", "required": ["task"], "properties": {
         "task": {"type": "string", "description": "What to do, with any constraints. The local model sees nothing else."},
         "paths": {"type": "array", "items": {"type": "string"},
                   "description": "Files to include, absolute or relative to the project folder."},
         "max_tokens": {"type": "integer", "description": "Longest answer to allow (default 1500)."}}}},
    {"name": "gpu_status",
     "description": "Whether the user's GPU is free right now and which local model a local_task would use.",
     "inputSchema": {"type": "object", "properties": {}}},
]


def gateway():
    remote = CONFIG.get("remote") or {}
    if remote.get("url"):
        return remote["url"].rstrip("/"), remote.get("token")
    gw = CONFIG["gateway"]
    return f"http://127.0.0.1:{gw['port']}", None


def request(path, body=None, timeout=10):
    """(status, parsed JSON or text) from the gateway; status 0 means it couldn't be reached."""
    url, tok = gateway()
    headers = {"Content-Type": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url + path, data, headers, method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        text = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(text)
        except ValueError:
            return e.code, text
    except (OSError, ValueError) as e:
        return 0, str(e)


def unreachable(detail):
    url, _ = gateway()
    where = "your GPU machine" if (CONFIG.get("remote") or {}).get("url") else "the local homerig gateway"
    return (f"status: unreachable\nCan't reach {where} at {url} ({detail}). It may be off, asleep or not running "
            "`homerig gateway`. Do this task yourself.")


def error_text(status, body):
    msg = body.get("error", {}).get("message") if isinstance(body, dict) else str(body)
    if status == 401:
        return ("status: error\nhomerig rejected the access token. Run `homerig connect` again with the token from "
                "`homerig share`.")
    if status == 503:
        return f"status: busy\n{msg}"
    if status == 413:
        return f"status: error\n{msg} Send fewer or smaller files, or split the task."
    return f"status: error\nhomerig gateway error {status}: {msg}"


def read_files(paths, root, budget_tokens):
    """Text of the requested files, within a token budget. Returns (text, notes); every cut is in the notes."""
    folder = Folder(root)
    parts, notes, used = [], [], 0
    for raw in paths:
        try:
            p = Path(raw)
            rel = p.relative_to(folder.root) if p.is_absolute() else p
            text = folder.read(str(rel), max_chars=MAX_FILE_CHARS)
        except (FileError, ValueError) as e:
            notes.append(f"skipped {raw}: {e if isinstance(e, FileError) else 'outside the project folder'}")
            continue
        header = re.search(r"\((\d+) lines\)", text.split("\n", 1)[0])
        total = header.group(1) if header else "?"
        room = budget_tokens - used
        if estimate_tokens(text) > room:
            if room < 500:
                notes.append(f"skipped {raw}: no room left in the local model's context; send it in a separate call")
                continue
            lines = text.split("\n")
            lo, hi = 1, len(lines)  # the most lines (header included) whose estimate fits
            while lo < hi:
                mid = (lo + hi + 1) // 2
                lo, hi = (mid, hi) if estimate_tokens("\n".join(lines[:mid])) <= room else (lo, mid - 1)
            text = "\n".join(lines[:lo])
            kept = lo - 1  # line 0 is the header, so this is the last line number included
            text += "\n... truncated to fit the local model's context"
            notes.append(f"truncated {raw}: the local model saw lines 1-{kept} of {total}. For the rest, call again "
                         f"with a task covering lines {kept + 1} onwards, or split the file.")
        parts.append(text)
        used += estimate_tokens(text)
    return "\n\n".join(parts), notes


def failed(text):
    """A status-line message from unreachable()/error_text() as a run_local_task result."""
    head, _, rest = text.partition("\n")
    return {"status": head.removeprefix("status: "), "answer": rest, "notes": []}


def run_local_task(args, root):
    """Do one local_task. Returns a dict: status (ok, partial, busy, unreachable, error), answer, notes, and on
    success model, seconds, ttft, prompt_tokens, completion_tokens, files."""
    status, health = request("/health", timeout=5)
    if status == 0:
        return failed(unreachable(health))
    if status != 200:
        return failed(error_text(status, health))
    if not health.get("route"):
        return {"status": "busy", "answer": health.get("reason"), "notes": []}
    max_tokens = int(args.get("max_tokens") or 1500)
    context = health.get("context") or 12288
    think = min(8000, context // 4)  # room for the model to think first; the gateway reserves the same
    budget = context - estimate_tokens(args["task"]) - max_tokens - think - 400  # 400: prompt wrapper
    files, notes = read_files(args.get("paths") or [], root, max(budget, 1000))
    # The task goes after the files: small models follow the last thing they read, and lose an instruction
    # that sits above thousands of lines (measured with `homerig benchmark`).
    prompt = (f"Files:\n\n{files}\n\n---\nTask (answer exactly this, in the format asked for):\n{args['task']}"
              if files else args["task"])
    start = time.time()
    messages = [{"role": "system", "content": "You are a careful assistant doing one bounded task. Be accurate and "
                 "concise. If the files don't contain the answer, say so instead of guessing."},
                {"role": "user", "content": prompt}]
    # Thinking first roughly doubles accuracy on tasks that need reasoning (duplicates, bugs, extraction) at a few
    # times the time (bench/REPORT.md). If the thinking runs out of room before any answer, try once without.
    for effort in ("medium", "none"):
        # Low temperature: these are accuracy jobs. Extraction scored 0.98 at 0.2 against 0.87 at Qwen3's default.
        status, body = request("/v1/chat/completions", {"model": "homerig", "max_tokens": max_tokens, "temperature": 0.2,
                                                        "reasoning_effort": effort, "messages": messages},
                               timeout=CONFIG["watchdog"]["first_token_s"] + 600)
        if status == 0:
            return failed(unreachable(body))
        if status != 200:
            return failed(error_text(status, body))
        choice = body["choices"][0]
        answer = choice["message"]["content"].strip()
        if answer or choice.get("finish_reason") != "length":
            break
        notes.append("the local model ran out of room while thinking, so it answered again without thinking")
    if "input_truncated" in ((body.get("homerig") or {}).get("warnings") or []):
        notes.append("truncated input: Ollama dropped part of the input to fit the model's context, so the answer "
                     "is based on part of the files; send less per call")
    if choice.get("finish_reason") == "length":
        notes.append(f"the answer hit max_tokens ({max_tokens}) and stops mid-way; call again with a higher "
                     "max_tokens or a narrower task")
    partial = any(n.startswith(("truncated", "skipped", "the answer")) for n in notes)
    usage = body.get("usage") or {}
    return {"status": "partial" if partial else "ok", "answer": answer, "notes": notes,
            "model": body.get("model", "?"), "seconds": round(time.time() - start, 1),
            "ttft": (body.get("homerig") or {}).get("ttft"), "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "files": len(args.get("paths") or []) - len([n for n in notes if n.startswith("skipped")])}


def local_task(args, root):
    r = run_local_task(args, root)
    if r["status"] not in ("ok", "partial"):
        return f"status: {r['status']}\n{r['answer']}", True
    footer = (f"[homerig: {r['model'].split('/')[-1]} on your GPU, {r['seconds']:.1f}s, {r['files']} file(s), "
              f"{r['prompt_tokens'] or '?'} tokens read locally]")
    return (f"status: {r['status']}\n{r['answer']}\n\n{footer}"
            + ("\n" + "\n".join(r["notes"]) if r["notes"] else "")), False


def gpu_status():
    status, health = request("/health", timeout=5)
    if status == 0:
        return unreachable(health), True
    if status != 200:
        return error_text(status, health), True
    return describe(health), False


def describe(health):
    """One paragraph on what the GPU machine is doing, shared with `homerig status`."""
    g = health.get("gpu")
    gpu_line = (f"{g['name']}: {g['free'] / 1024:.1f} of {g['total'] / 1024:.0f} GB free, {g['util']}% load" if g
                else "GPU readings unavailable")
    route = (f"local_task would use {health['route'].split('/')[-1]}" if health.get("route")
             else f"local_task would be refused: {(health.get('reason') or '').rstrip('.')}")
    state = health.get("state", "?") + (f" ({', '.join(health['games'])})" if health.get("games") else "")
    return f"{gpu_line}. State: {state}, policy {health.get('policy', '?')}. {route}."


def handle(msg, root):
    """One JSON-RPC message in, one response out (None for notifications)."""
    method, mid = msg.get("method"), msg.get("id")
    if mid is None:
        return None
    if method == "initialize":
        result = {"protocolVersion": (msg.get("params") or {}).get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "homerig", "version": __version__}}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": TOOLS}
    elif method == "tools/call":
        params = msg.get("params") or {}
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "local_task" and args.get("task"):
            text, is_error = local_task(args, root)
        elif name == "gpu_status":
            text, is_error = gpu_status()
        else:
            text, is_error = f"unknown tool or missing arguments: {name}", True
        result = {"content": [{"type": "text", "text": text}], "isError": is_error}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main(root=None):
    root = Path(root or Path.cwd()).resolve()
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            response = handle(json.loads(line), root)
        except Exception as e:  # never let one bad message kill the server
            response = {"jsonrpc": "2.0", "id": None, "error": {"code": -32603, "message": str(e)}}
        if response is not None:
            sys.stdout.write(json.dumps(response) + "\n")
            sys.stdout.flush()
