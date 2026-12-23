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
from .files import FileError, Folder

PROTOCOL = "2025-06-18"
MAX_FILE_CHARS = 200_000
CHARS_PER_TOKEN = 3.5

TOOLS = [
    {"name": "local_task",
     "description": ("Run a self-contained task on the user's own GPU with a local model, free and without using "
                     "your context. Best for bulky, low-judgement work: summarising logs or long files, extracting "
                     "facts, first drafts, boilerplate. Pass file paths rather than pasting contents; they're read "
                     "from disk and only the result comes back. Check important output yourself. If the GPU is busy "
                     "or unreachable the tool says so straight away: do the task yourself then."),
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
    return (f"Can't reach {where} at {url} ({detail}). It may be off, asleep or not running `homerig gateway`. "
            "Do this task yourself.")


def error_text(status, body):
    msg = body.get("error", {}).get("message") if isinstance(body, dict) else str(body)
    if status == 401:
        return "homerig rejected the access token. Run `homerig connect` again with the token from `homerig share`."
    if status == 503:
        return f"Your GPU is busy right now ({msg}). Do this task yourself."
    return f"homerig gateway error {status}: {msg}"


def read_files(paths, root, budget_chars):
    """Text of the requested files, within the size budget. Returns (text, notes)."""
    folder = Folder(root)
    parts, notes, used = [], [], 0
    for raw in paths:
        try:
            p = Path(raw)
            rel = p.relative_to(folder.root) if p.is_absolute() else p
            text = folder.read(str(rel))
        except (FileError, ValueError) as e:
            notes.append(f"skipped {raw}: {e if isinstance(e, FileError) else 'outside the project folder'}")
            continue
        header = re.search(r"\((\d+) lines\)", text.split("\n", 1)[0])
        total = header.group(1) if header else "?"
        room = min(MAX_FILE_CHARS, budget_chars - used)
        if len(text) > room:
            if room < 2000:
                notes.append(f"skipped {raw}: no room left in the local model's context; send it in a separate call")
                continue
            text = text[:room].rsplit("\n", 1)[0]
            kept = text.count("\n")  # line 0 is the header, so this is the last line number included
            text += "\n... truncated to fit the local model's context"
            notes.append(f"truncated {raw}: the local model saw lines 1-{kept} of {total}. For the rest, call again "
                         f"with a task covering lines {kept + 1} onwards, or split the file.")
        parts.append(text)
        used += len(text)
    return "\n\n".join(parts), notes


def local_task(args, root):
    status, health = request("/health", timeout=5)
    if status == 0:
        return unreachable(health), True
    if status != 200:
        return error_text(status, health), True
    if not health.get("route"):
        return f"Your GPU is busy right now ({health.get('reason')}). Do this task yourself.", True
    max_tokens = int(args.get("max_tokens") or 1500)
    budget = int((health.get("context") or 12288) * CHARS_PER_TOKEN) - len(args["task"]) - int(max_tokens * CHARS_PER_TOKEN) - 2000
    files, notes = read_files(args.get("paths") or [], root, max(budget, 4000))
    prompt = args["task"] + (f"\n\nFiles:\n\n{files}" if files else "")
    start = time.time()
    status, body = request("/v1/chat/completions", {
        "model": "homerig", "max_tokens": max_tokens,
        "messages": [{"role": "system", "content": "You are a careful assistant doing one bounded task. Be accurate "
                      "and concise. If the files don't contain the answer, say so instead of guessing."},
                     {"role": "user", "content": prompt}]}, timeout=CONFIG["watchdog"]["first_token_s"] + 600)
    if status == 0:
        return unreachable(body), True
    if status != 200:
        return error_text(status, body), True
    answer = body["choices"][0]["message"]["content"].strip()
    footer = f"[homerig: {body.get('model', '?').split('/')[-1]}, {time.time() - start:.1f}s"
    footer += f", {len(args.get('paths') or []) - len([n for n in notes if n.startswith('skipped')])} file(s)]"
    return answer + "\n\n" + footer + ("\n" + "\n".join(notes) if notes else ""), False


def gpu_status():
    status, health = request("/health", timeout=5)
    if status == 0:
        return unreachable(health), True
    if status != 200:
        return error_text(status, health), True
    g = health.get("gpu")
    gpu_line = (f"{g['name']}: {g['free'] / 1024:.1f} of {g['total'] / 1024:.0f} GB free, {g['util']}% busy" if g
                else "GPU readings unavailable")
    route = f"local_task would use {health['route'].split('/')[-1]}" if health.get("route") else f"busy: {health.get('reason')}"
    return f"{gpu_line}. {route}.", False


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
