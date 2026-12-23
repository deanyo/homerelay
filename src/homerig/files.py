"""File access for the local model, confined to one folder.

Reading is always allowed inside the folder. Writing is only possible on a Folder created with writable=True,
which edit mode uses for its git worktree, never for the user's own checkout.
"""

import fnmatch
import os
import re
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "env", "__pycache__", ".mypy_cache", ".pytest_cache",
             ".ruff_cache", ".tox", "dist", "build", ".idea", ".vscode", ".next", "target"}
MAX_READ_CHARS = 60_000
MAX_LIST = 400
MAX_HITS = 80
MAX_SEARCH_FILE = 1_000_000


def estimate_tokens(text):
    """Tokens a Qwen-style tokenizer will use, erring high. Measured on homerig's fixtures: digits cost a token each
    (logs run at 1.6 characters per token), prose about 4.8, code about 3.4. A fixed characters-per-token ratio
    underestimated logs by half, and Ollama silently drops whatever doesn't fit."""
    digits = sum(c.isdigit() for c in text)
    letters = sum(c.isalpha() for c in text)
    other = sum(not c.isalnum() and not c.isspace() for c in text)
    return int((digits + letters / 4.0 + other * 0.75) * 1.25)


class FileError(Exception):
    """Shown to the model as the tool result, so it can correct itself."""


def is_binary(path):
    try:
        with open(path, "rb") as f:
            return b"\0" in f.read(8192)
    except OSError:
        return True


class Folder:
    def __init__(self, root, writable=False):
        self.root = Path(root).resolve()
        self.writable = writable

    def resolve(self, rel):
        p = (self.root / (rel or ".")).resolve()
        if p != self.root and self.root not in p.parents:
            raise FileError(f"{rel} is outside the working folder ({self.root}).")
        return p

    def rel(self, p):
        return p.relative_to(self.root).as_posix() or "."

    def _walk(self, start):
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not d.startswith(".git"))
            for name in sorted(filenames):
                yield Path(dirpath) / name

    def list(self, path=".", depth=2):
        start = self.resolve(path)
        if not start.is_dir():
            raise FileError(f"{path} is not a folder.")
        out = []
        base_depth = len(start.parts)
        for dirpath, dirnames, filenames in os.walk(start):
            here = Path(dirpath)
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            if len(here.parts) - base_depth >= depth:
                dirnames[:] = []
            for d in dirnames:
                out.append(self.rel(here / d) + "/")
            for f in sorted(filenames):
                out.append(f"{self.rel(here / f)}  ({(here / f).stat().st_size} bytes)")
            if len(out) >= MAX_LIST:
                out = out[:MAX_LIST] + [f"... more entries not shown (limit {MAX_LIST})"]
                break
        return "\n".join(out) or "(empty folder)"

    def read(self, path, start=1, end=None, max_chars=MAX_READ_CHARS):
        p = self.resolve(path)
        if not p.is_file():
            raise FileError(f"{path} is not a file.")
        if is_binary(p):
            raise FileError(f"{path} looks like a binary file.")
        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
        start = max(1, int(start or 1))
        end = min(len(lines), int(end)) if end else len(lines)
        body, used = [], 0
        for n in range(start, end + 1):
            line = f"{n:>5}  {lines[n - 1]}"
            used += len(line) + 1
            if used > max_chars:
                body.append(f"... truncated at line {n - 1} of {len(lines)}; read again with start={n}")
                break
            body.append(line)
        return f"{self.rel(p)} ({len(lines)} lines)\n" + "\n".join(body)

    def search(self, pattern, path=".", glob=None):
        start = self.resolve(path)
        try:
            rx = re.compile(pattern)
        except re.error:
            rx = re.compile(re.escape(pattern))
        hits = []
        files = [start] if start.is_file() else self._walk(start)
        for f in files:
            if glob and not fnmatch.fnmatch(f.name, glob):
                continue
            if f.stat().st_size > MAX_SEARCH_FILE or is_binary(f):
                continue
            for n, line in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{self.rel(f)}:{n}: {line.strip()[:200]}")
                    if len(hits) >= MAX_HITS:
                        return "\n".join(hits) + f"\n... stopped at {MAX_HITS} matches; narrow the search"
        return "\n".join(hits) or "no matches"

    def write(self, path, content):
        if not self.writable:
            raise FileError("Writing is not allowed here.")
        p = self.resolve(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {self.rel(p)} ({len(content)} characters)"

    def replace(self, path, old, new):
        if not self.writable:
            raise FileError("Writing is not allowed here.")
        p = self.resolve(path)
        if not p.is_file():
            raise FileError(f"{path} is not a file. Use write_file to create it.")
        text = p.read_text(encoding="utf-8")
        count = text.count(old)
        if count != 1:
            raise FileError(f"old text found {count} times in {path}; it must match exactly once. Read the file again.")
        p.write_text(text.replace(old, new), encoding="utf-8")
        return f"edited {self.rel(p)}"


def _fn(name, desc, props, required):
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "required": required, "properties": props}}}


S = {"type": "string"}
READ_TOOLS = [
    _fn("list_files", "List files and folders in the working folder (two levels deep by default).",
        {"path": {**S, "description": "Folder relative to the working folder; default '.'"},
         "depth": {"type": "integer", "description": "How many levels to show; default 2"}}, []),
    _fn("read_file", "Read a text file with line numbers. Use start/end for long files.",
        {"path": S, "start": {"type": "integer"}, "end": {"type": "integer"}}, ["path"]),
    _fn("search_files", "Search file contents with a regular expression. Returns file:line: text.",
        {"pattern": S, "path": {**S, "description": "Folder or file to search; default '.'"},
         "glob": {**S, "description": "Only files whose name matches, e.g. '*.py'"}}, ["pattern"]),
]
WRITE_TOOLS = [
    _fn("write_file", "Create or overwrite a file with the full content given.", {"path": S, "content": S}, ["path", "content"]),
    _fn("replace_in_file", "Replace one exact piece of text in a file. old must appear exactly once.",
        {"path": S, "old": S, "new": S}, ["path", "old", "new"]),
]
READ_NAMES = {t["function"]["name"] for t in READ_TOOLS}
WRITE_NAMES = {t["function"]["name"] for t in WRITE_TOOLS}


def call(folder, name, args):
    """Run a file tool and return its result as text; errors come back as text too."""
    try:
        if name == "list_files":
            return folder.list(args.get("path", "."), args.get("depth", 2))
        if name == "read_file":
            return folder.read(args["path"], args.get("start", 1), args.get("end"))
        if name == "search_files":
            return folder.search(args["pattern"], args.get("path", "."), args.get("glob"))
        if name == "write_file":
            return folder.write(args["path"], args["content"])
        if name == "replace_in_file":
            return folder.replace(args["path"], args["old"], args["new"])
    except FileError as e:
        return f"error: {e}"
    except (KeyError, TypeError, ValueError) as e:
        return f"error: bad arguments for {name}: {e}"
    except OSError as e:
        return f"error: {e}"
    return f"error: unknown tool {name}"
