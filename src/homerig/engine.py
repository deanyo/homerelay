"""homerig engine: a local model orchestrates, subscription models do long work and review.

Tiers (see config):
  orchestrator        local Ollama model (fast, tool-calling). Plans, drafts, routes.
  orchestrator_light  smaller local model used when the GPU is busy (e.g. a game is running).
  thinker             optional bigger local model for hard reasoning. Free and private.
  workers             Codex CLI (ChatGPT login) and Claude Code headless (claude.ai login). Read-only.
  reviewers           frontier models that argue against a draft, called as a tool when it matters.

Never paid APIs: API-key env vars are stripped from every child process, Codex is forced to
ChatGPT login and Claude runs on the claude.ai login. When a subscription runs out, that
provider is benched for a cooldown and work falls back: other subscription, then local.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import arbiter, files, gpu
from .config import CONFIG, LOGS

QUOTA_FILE = LOGS / "quota.json"

# Anything that could route a subscription CLI onto metered billing.
PAID_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY", "CODEX_API_KEY",
            "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX")
QUOTA_HINT = re.compile(r"usage limit|rate limit|limit reached|hit your limit|quota|try again (at|in)|"
                        r"too many requests|\b429\b|exceeded", re.I)


def paid_api_allowed():
    return bool(CONFIG.get("allow_paid_api"))


def child_env():
    """Environment for the claude/codex CLIs: API keys removed unless the user opted in to paid API use."""
    if paid_api_allowed():
        return dict(os.environ)
    return {k: v for k, v in os.environ.items() if k not in PAID_ENV}


def codex_default_model():
    cfg = Path.home() / ".codex" / "config.toml"
    if cfg.exists():
        m = re.search(r'^model\s*=\s*"([^"]+)"', cfg.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1)
    return "codex-default"


# --- Quota bench ----------------------------------------------------------------

class Quota:
    """Providers that hit their subscription cap sit out for a cooldown, persisted across runs."""

    def __init__(self):
        try:
            self.until = json.loads(QUOTA_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.until = {}

    def ok(self, provider):
        return time.time() >= self.until.get(provider, 0)

    def bench(self, provider):
        self.until[provider] = time.time() + CONFIG["quota_cooldown_min"] * 60
        self._save()

    def reset(self, provider=None):
        if provider:
            self.until.pop(provider, None)
        else:
            self.until.clear()
        self._save()

    def status(self):
        return {p: (None if self.ok(p) else int((self.until[p] - time.time()) / 60) + 1)
                for p in ("claude", "codex")}

    def _save(self):
        LOGS.mkdir(parents=True, exist_ok=True)
        QUOTA_FILE.write_text(json.dumps(self.until), encoding="utf-8")


# --- Model calls ------------------------------------------------------------------
# Each returns (text, model) or raises CallFailed; quota=True means the subscription is out.

class CallFailed(Exception):
    def __init__(self, msg, quota=False):
        super().__init__(msg)
        self.quota = quota


class GpuStall(Exception):
    """Local generation stalled or crawled, usually because a game took the VRAM."""


class GpuSkipped(GpuStall):
    """The GPU was busy and gpu.when_busy is "skip", so the turn wasn't attempted."""


class StreamIncomplete(GpuStall):
    """Ollama's stream ended without its final "done" chunk, so the answer may be cut short."""


WHEN_BUSY = ("light", "cloud", "skip", "main")


def ollama_chat(tier, messages, tools=None, progress=None, keep_alive=None, crawl_abort=True):
    """Streamed chat with a watchdog: no first token in time, or (crawl_abort) too slow once warm, raises GpuStall."""
    cfg, wd = CONFIG[tier], CONFIG["watchdog"]
    body = {"model": cfg["model"], "messages": messages, "stream": True,
            "think": cfg.get("think", False), "options": {"num_ctx": cfg["num_ctx"]},
            "keep_alive": keep_alive or CONFIG["gpu"]["keep_alive"]}
    if tools:
        body["tools"] = tools
    req = urllib.request.Request(CONFIG["ollama_url"] + "/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    content, thinking, calls, tokens = [], [], [], 0
    start = time.time()
    first, done, checked = None, False, start
    arbiter.generating.set()
    try:
        # The socket timeout bounds the wait for the first chunk (which includes loading the model).
        with urllib.request.urlopen(req, timeout=wd["first_token_s"]) as r:
            for line in r:
                chunk = json.loads(line)
                if "error" in chunk:
                    raise GpuStall(f"ollama: {chunk['error']}")
                msg = chunk.get("message", {})
                content.append(msg.get("content", ""))
                thinking.append(msg.get("thinking", ""))
                calls += msg.get("tool_calls") or []
                tokens += 1
                now = time.time()
                if first is None:
                    first = now
                tps = (tokens - 1) / (now - first) if now > first else 0
                if progress and tokens % 8 == 0:
                    progress(tokens, tps)
                if crawl_abort and tokens > wd["warmup_tokens"] and tps < wd["min_tps"]:
                    raise GpuStall(f"{short_name(cfg['model'])} crawling at {tps:.1f} tok/s")
                if now - start > CONFIG["timeout_s"]:
                    raise GpuStall(f"{short_name(cfg['model'])} still going after {CONFIG['timeout_s']}s")
                if now - checked > 2:
                    checked = now
                    why = arbiter.should_stop()
                    if why:
                        raise GpuStall(why)
                if chunk.get("done"):
                    done = True
                    break
    except TimeoutError:
        raise GpuStall(f"{short_name(cfg['model'])} gave no output in {int(time.time() - start)}s")
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise GpuStall(f"{short_name(cfg['model'])} gave no output in {int(time.time() - start)}s")
        raise
    finally:
        arbiter.generating.clear()
    if not done:
        raise StreamIncomplete(f"{short_name(cfg['model'])} stopped mid-answer (Ollama closed the stream)")
    out = {"role": "assistant", "content": "".join(content)}
    if calls:
        out["tool_calls"] = calls
    return out


def short_name(model):
    return model.split("/")[-1]


def ollama_up():
    try:
        urllib.request.urlopen(CONFIG["ollama_url"] + "/api/version", timeout=2)
        return True
    except OSError:
        return False


# --- GPU check --------------------------------------------------------------------

def gpu_state():
    """Free GPU memory (MiB), GPU load (%) and what our own loaded models hold, or None with no supported GPU."""
    g = gpu.probe()
    if g is None:
        return None
    free, util = g["free"], g["util"]
    try:
        with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/ps", timeout=2) as r:
            ours = {m["name"]: m.get("size_vram", 0) // 2**20 for m in json.load(r).get("models", [])}
    except OSError:
        ours = {}
    return {"free": free, "util": util, "ours": ours}


def fits(tier, gpu, model=None):
    """Can this tier (or model, in its place) run fully on the GPU right now? Unknown GPU state counts as yes; no
    model counts as no."""
    model = model or CONFIG[tier]["model"]
    if not model:
        return False
    if gpu is None:
        return True
    resident = gpu["ours"].get(model) or gpu["ours"].get(model + ":latest") or 0
    headroom = CONFIG["gpu"]["headroom_mib"]
    # Swapping models frees whatever the other loaded models hold.
    available = gpu["free"] + sum(gpu["ours"].values())
    # A resident model only counts while the card has headroom: once a game squeezes VRAM, Windows
    # silently pages "resident" weights to system RAM and Ollama still reports them as on the GPU.
    if resident >= CONFIG[tier]["vram_mib"] * 0.8 and gpu["free"] >= headroom:
        return True
    return available >= CONFIG[tier]["vram_mib"] + headroom


def unload_except(keep, gpu):
    """Free VRAM held by our other models (e.g. the 14B while a game runs and we've dropped to light)."""
    for model in (gpu or {}).get("ours", {}):
        if model != keep:
            body = json.dumps({"model": model, "keep_alive": 0}).encode()
            try:
                urllib.request.urlopen(urllib.request.Request(CONFIG["ollama_url"] + "/api/generate", body,
                                                              {"Content-Type": "application/json"}), timeout=10)
            except OSError:
                pass


def installed(model):
    try:
        with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/tags", timeout=3) as r:
            return any(m["name"] in (model, model + ":latest") for m in json.load(r)["models"])
    except OSError:
        return False


def cli(name):
    """Path to a subscription CLI, or CallFailed if it isn't installed (so fallback moves on)."""
    path = shutil.which(name)
    if not path:
        raise CallFailed(f"{name} CLI isn't installed")
    return path


def run_codex(prompt, workdir, model=None):
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "last.txt"
        cmd = [cli("codex"), "exec", "--skip-git-repo-check", "--ephemeral", "-s", "read-only",
               "-C", str(workdir), "-o", str(out)]
        if not paid_api_allowed():
            # Fails cleanly at the ChatGPT plan's limit instead of falling back to API billing.
            cmd += ["-c", 'forced_login_method="chatgpt"']
        if model:
            cmd += ["-m", model]
        p = subprocess.run(cmd + [prompt], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=CONFIG["timeout_s"], stdin=subprocess.DEVNULL,
                           env=child_env())
        text = out.read_text(encoding="utf-8").strip() if out.exists() else ""
        if p.returncode == 0 and text:
            return text, model or codex_default_model()
        err = (p.stderr or "") + (p.stdout or "")
        raise CallFailed(f"codex exit {p.returncode}: {err[-600:]}", bool(QUOTA_HINT.search(err)))


def run_claude(prompt, workdir, model):
    # --setting-sources user skips the project's hooks (e.g. a session-start report). Not --bare:
    # that switches auth to ANTHROPIC_API_KEY, i.e. metered billing.
    # --allowedTools only pre-approves; --tools is what limits the worker to these tools, dontAsk denies
    # anything else instead of prompting, and --strict-mcp-config with no --mcp-config loads no MCP servers.
    allowed = CONFIG["claude"]["allowed_tools"]
    cmd = [cli("claude"), "-p", "--model", model, "--output-format", "json", "--setting-sources", "user",
           "--tools", ",".join(allowed), "--allowedTools", *allowed, "--permission-mode", "dontAsk",
           "--strict-mcp-config"]
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", cwd=workdir, timeout=CONFIG["timeout_s"], env=child_env())
    try:
        d = json.loads(p.stdout)
    except json.JSONDecodeError:
        err = (p.stderr or "") + (p.stdout or "")
        raise CallFailed(f"claude exit {p.returncode}: {err[-600:]}", bool(QUOTA_HINT.search(err)))
    text = (d.get("result") or "").strip()
    if d.get("is_error") or not text:
        raise CallFailed(f"claude error: {text[-600:]}", bool(QUOTA_HINT.search(text)))
    used = list((d.get("modelUsage") or {}).keys())
    return text, (used[0] if used else model)


# --- Engine -----------------------------------------------------------------------

TOOLS = [
    {"type": "function", "function": {
        "name": "think_harder",
        "description": "Ask the bigger local model a hard reasoning question. Free and private, "
                       "but slow (~10 tokens/s). Use for tricky logic, maths or design trade-offs.",
        "parameters": {"type": "object", "required": ["question"], "properties": {
            "question": {"type": "string", "description": "Self-contained question with all needed context."}}}}},
    {"type": "function", "function": {
        "name": "delegate",
        "description": "Hand a long or codebase-reading job to a strong cloud worker. It can read files in "
                       "the working directory (read-only) but has NOT seen this conversation. Say what to "
                       "find and the constraints; do not paste file contents. Uses subscription quota.",
        "parameters": {"type": "object", "required": ["task"], "properties": {
            "task": {"type": "string", "description": "Self-contained brief: goal, constraints, where to look."},
            "worker": {"type": "string", "enum": ["codex", "claude"],
                       "description": "Optional preference. codex = OpenAI; claude = Claude Code."}}}}},
    {"type": "function", "function": {
        "name": "request_review",
        "description": "Have a frontier model check your draft before you answer. ONLY for substantial answers "
                       "where mistakes matter: code changes, claims about the codebase, plans, or facts you are "
                       "unsure of. NEVER for greetings, tests, chit-chat or short simple answers. Once per turn.",
        "parameters": {"type": "object", "required": ["draft"], "properties": {
            "draft": {"type": "string", "description": "Your complete draft answer."}}}}},
]

ORCH_SYSTEM = """You are the orchestrator in a multi-model system, running locally.
Do simple work yourself. You can read the working folder with list_files, read_file and search_files: look
before answering questions about the code, and cite file:line. Use think_harder for hard reasoning.
{delegate_line}
If request_review is available, use it only when a wrong answer would cost something (code, codebase
claims, plans, uncertain facts). Never for greetings, pings like "test", or quick simple answers.
When done, reply with the final answer only (no tool call), in Markdown. Be direct and complete.
Working directory: {workdir}"""

REVIEW_PROMPT = """You are the final reviewer. Argue against this answer: find what is wrong, missing,
unsupported or risky. You may read files in the working directory to check claims.
Judge it against the TASK only: ignore project instructions, conventions or session state unless the task
is about them. A trivial task with a reasonable short answer is a PASS.
Do not rewrite it. Reply with:
VERDICT: PASS | REVISE
then a short list of concrete problems (most important first), or "none".

TASK:
{task}

ANSWER UNDER REVIEW:
{answer}"""

REVIEW_RESULT = """Reviewer feedback on your draft:

{feedback}

Fix the real problems and ignore feedback that is wrong or off-topic. Then reply with the final answer
for the user only, in Markdown. Do not mention the review, the reviewer or this feedback."""

REVISE_PROMPT = """Rewrite your answer to the task, fixing the real problems the reviewer found. Ignore feedback
that is wrong or off-topic. Output only the final answer for the user, in Markdown. Do not mention
the review, the reviewer or the feedback.

TASK:
{task}

YOUR ANSWER:
{answer}

REVIEWER FEEDBACK:
{feedback}"""


class Engine:
    def __init__(self, workdir=None, review=None, on_event=None):
        self.workdir = str(Path(workdir or os.getcwd()).resolve())
        self.review_mode = review or CONFIG["review_mode"]  # auto (tool call) | always | off
        self.reviewer = CONFIG["reviewer"]                   # claude | codex | both
        self.notes = {}
        self.local_only = False
        self.on_event = on_event or (lambda kind, msg: print(f"  {msg}", file=sys.stderr, flush=True))
        self.quota = Quota()
        self.history = []  # user / final-assistant turns only; tool chatter is dropped between turns
        self.tier = "orchestrator"
        self.keep_alive = CONFIG["gpu"]["keep_alive"]
        self.when_busy = CONFIG["gpu"].get("when_busy", "light")  # light | cloud | skip | main

    def event(self, kind, msg):
        self.on_event(kind, msg)

    # Cloud call with subscription fallback: preferred provider, then the other one.
    def cloud(self, prompt, prefer, role, trace):
        if self.local_only:  # enforced here, not just by hiding tools: nothing leaves the machine
            trace.append({"step": role, "failed": "local-only mode", "quota": False})
            return None, None
        order = [prefer, "codex" if prefer == "claude" else "claude"]
        for p in order:
            if not self.quota.ok(p):
                continue
            model = CONFIG[p][f"{role}_model"]
            self.event("step", f"{role}: {p} ({model or codex_default_model()})")
            t = time.time()
            try:
                text, used = (run_claude(prompt, self.workdir, model) if p == "claude"
                              else run_codex(prompt, self.workdir, model))
                trace.append({"step": role, "provider": p, "model": used, "s": round(time.time() - t, 1)})
                return text, f"{p}:{used}"
            except (CallFailed, subprocess.TimeoutExpired, OSError) as e:
                quota = getattr(e, "quota", False)
                trace.append({"step": role, "provider": p, "failed": str(e)[:300], "quota": quota})
                if quota:
                    self.quota.bench(p)
                    self.event("warn", f"{p} subscription limit hit; benched {CONFIG['quota_cooldown_min']} min")
                else:
                    self.event("warn", f"{p} failed ({str(e)[:120]}); trying next")
        return None, None

    def local(self, tier, messages, label, trace, tools=None):
        """Run a local tier with live progress; records the step. GpuStall propagates."""
        name = short_name(CONFIG[tier]["model"])
        self.event("step", f"{label}: local ({name}) loading…")
        t = time.time()
        # With no cloud to fall back to (uncensored mode), slow beats aborted.
        msg = ollama_chat(tier, messages, tools, keep_alive=self.keep_alive, crawl_abort=not self.local_only,
                          progress=lambda n, tps: self.event("step", f"{label}: local ({name}) {tps:.0f} tok/s"))
        trace.append({"step": label, "model": CONFIG[tier]["model"], "s": round(time.time() - t, 1)})
        return msg

    def local_think(self, prompt, trace, label="thinker"):
        """Hard reasoning: the thinker if configured and the GPU has room, else a cloud worker, else the orchestrator."""
        if fits("thinker", gpu_state()):
            try:
                return self.local("thinker", [{"role": "user", "content": prompt}], label, trace)["content"]
            except GpuStall as e:
                self.event("warn", f"{e}; thinking elsewhere")
        elif CONFIG["thinker"]["model"]:
            self.event("warn", "GPU too busy for the thinker model; thinking elsewhere")
        if not self.local_only:
            text, _ = self.cloud(prompt, CONFIG["default_worker"], "worker", trace)
            if text:
                return text
        return self.local(self.tier, [{"role": "user", "content": prompt}], label + "-fallback", trace)["content"]

    def pick_tier(self):
        """Choose the orchestrator for this turn from current VRAM, or None to go straight to the cloud."""
        gpu = gpu_state()
        verdict = arbiter.assess(gpu)
        # Called between turns, so heavy utilisation belongs to something else (usually a game).
        busy = verdict["busy"] or (gpu is not None and gpu["util"] >= CONFIG["gpu"]["busy_util_pct"])
        self.keep_alive = CONFIG["gpu"]["keep_alive_busy"] if busy else CONFIG["gpu"]["keep_alive"]
        cloud_ok = not self.local_only and any(m is None for m in self.quota.status().values())
        if verdict["yield"]:  # gaming_first with a game running, or paused: nothing local this turn
            unload_except(None, gpu)
            if cloud_ok:
                return None, f"{verdict['reason']}; sending this turn to a subscription model"
            raise GpuSkipped(f"{verdict['reason']}, so this turn was skipped. Try again later.")
        if not verdict["busy"] and fits("orchestrator", gpu):
            return "orchestrator", None
        free = verdict["reason"] if gpu is None else f"{gpu['free'] / 1024:.1f} GB VRAM free"
        if self.when_busy == "skip":
            unload_except(None, gpu)
            raise GpuSkipped(f"GPU busy ({free}), so this turn was skipped (gpu.when_busy is 'skip'). Try again later.")
        if self.when_busy == "main":
            return "orchestrator", f"GPU busy ({free}); using the main model anyway, it may be slow"
        if self.when_busy == "cloud" and cloud_ok:
            unload_except(None, gpu)  # give the game its VRAM back while we're not using it
            return None, f"GPU busy ({free}); sending this turn to a subscription model"
        light = CONFIG["orchestrator_light"]["model"]
        if installed(light) and fits("orchestrator_light", gpu):
            unload_except(light, gpu)
            return "orchestrator_light", f"GPU busy ({free}); using the light model"
        unload_except(None, gpu)
        if cloud_ok:
            return None, f"GPU busy ({free}); sending straight to a subscription model"
        why = "uncensored mode" if self.local_only else "no subscription available"
        return "orchestrator_light", f"GPU busy ({free}) and {why}; the light model may be slow"

    def cloud_direct(self, task, trace):
        """No usable local model: hand the whole turn to a subscription worker."""
        recent = "\n".join(f"{m['role']}: {m['content'][:1500]}" for m in self.history[-4:])
        prompt = (f"Earlier conversation (for context):\n{recent}\n\nTask:\n{task}" if recent else task)
        text, _ = self.cloud(prompt + "\n\nAnswer in Markdown.", CONFIG["default_worker"], "worker", trace)
        if text is None:
            raise GpuStall("GPU busy and both subscriptions unavailable. Close the game or try later.")
        return text

    def orchestrate(self, task, trace):
        can_delegate = not self.local_only
        delegate_line = (f"Use delegate for big jobs across many files, or when reading yourself isn't enough. At most "
                         f"{CONFIG['max_delegations']} delegations; briefs must be self-contained."
                         if can_delegate else "Cloud workers are off: everything stays on this machine.")
        msgs = [{"role": "system", "content": ORCH_SYSTEM.format(delegate_line=delegate_line, workdir=self.workdir)},
                *self.history[-CONFIG["history_turns"] * 2:], {"role": "user", "content": task}]
        allowed = {"think_harder"} if (CONFIG["thinker"]["model"] or can_delegate) else set()
        if can_delegate:
            allowed.add("delegate")
            if self.review_mode == "auto":
                allowed.add("request_review")
        tools = [t for t in TOOLS if t["function"]["name"] in allowed] + files.READ_TOOLS
        folder = files.Folder(self.workdir)
        delegations = 0
        for _ in range(CONFIG["max_steps"]):
            msg = self.local(self.tier, msgs, "orchestrator", trace, tools)
            msgs.append(msg)
            calls = msg.get("tool_calls") or []
            if not calls:
                return msg.get("content", "").strip()
            for call in calls:
                name, args = call["function"]["name"], call["function"]["arguments"]
                if name in files.READ_NAMES:
                    self.event("step", f"reading: {name} {args.get('path') or args.get('pattern') or ''}".strip())
                    result = files.call(folder, name, args)
                    trace.append({"step": name, "model": "local files", "s": 0, "args": args})
                elif name == "think_harder":
                    result = self.local_think(args.get("question", ""), trace)
                elif name in ("delegate", "request_review") and name not in allowed:
                    result = f"{name} isn't available in this mode. Answer with what you have."
                elif name == "delegate" and delegations >= CONFIG["max_delegations"]:
                    result = "Delegation limit reached. Finish with what you have."
                elif name == "delegate":
                    delegations += 1
                    brief = args.get("task", "")
                    result, _ = self.cloud(brief, args.get("worker") or CONFIG["default_worker"], "worker", trace)
                    if result is None:
                        result = ("[Both subscriptions unavailable, so this was answered by the local model "
                                  "WITHOUT reading any files. Tell the user.]\n"
                                  + self.local_think(brief, trace, "worker-fallback"))
                elif name == "request_review" and self.notes:
                    result = "Already reviewed this turn. Give the final answer now."
                elif name == "request_review":
                    self.notes = self.review(task, args.get("draft", ""), trace)
                    result = REVIEW_RESULT.format(feedback="\n\n".join(self.notes.values()) or "none")
                else:
                    result = f"Unknown tool {name}."
                msgs.append({"role": "tool", "tool_name": name, "content": result})
        msgs.append({"role": "user", "content": "Step limit reached. Give your final answer now, no tools."})
        return self.local(self.tier, msgs, "orchestrator", trace)["content"].strip()

    def review(self, task, answer, trace):
        if self.local_only:
            return {}
        prompt = REVIEW_PROMPT.format(task=task, answer=answer)
        wanted = ["claude", "codex"] if self.reviewer == "both" else [self.reviewer]
        notes, used = {}, set()
        for r in wanted:
            text, who = self.cloud(prompt, r, "review", trace)
            if text and who.split(":")[0] not in used:  # fallback may land on a provider already used
                notes[who] = text
                used.add(who.split(":")[0])
        if not notes:
            self.event("warn", "no subscription reviewer available; reviewing locally")
            local = CONFIG["thinker"]["model"] or CONFIG[self.tier or "orchestrator_light"]["model"]
            notes["local:" + short_name(local)] = self.local_think(prompt, trace, "review-fallback")
        return notes

    def ask(self, task):
        """One turn. Returns dict(answer, reviews, revised, trace, seconds)."""
        trace, start = [], time.time()
        self.notes = {}
        self.tier, why = self.pick_tier()
        if why:
            self.event("warn", why)
        answer = None
        if self.tier:
            try:
                answer = self.orchestrate(task, trace)
            except GpuStall as e:
                trace.append({"step": "orchestrator", "failed": str(e), "quota": False})
                if self.local_only:
                    raise
                self.event("warn", f"{e}; handing this turn to a subscription model")
                self.tier = None
        if answer is None:
            answer = self.cloud_direct(task, trace)
        if self.review_mode == "always" and not self.notes:
            self.notes = self.review(task, answer, trace)
            answer = self.revise(task, answer, self.notes, trace)
        self.history += [{"role": "user", "content": task}, {"role": "assistant", "content": answer}]
        return self._finish(task, answer, trace, start)

    def revise(self, task, answer, notes, trace):
        if not any("VERDICT: REVISE" in n.upper() for n in notes.values()):
            return answer
        feedback = "\n\n".join(f"[{k}]\n{v}" for k, v in notes.items())
        prompt = REVISE_PROMPT.format(task=task, answer=answer, feedback=feedback)
        try:
            if not self.tier:
                raise GpuStall("no local model this turn")
            return self.local(self.tier, [{"role": "user", "content": prompt}], "revise", trace)["content"].strip()
        except GpuStall:
            text, _ = self.cloud(prompt, CONFIG["default_worker"], "worker", trace)
            return text or answer

    def review_last(self):
        """Manual /review: frontier review of the previous answer, revised in place."""
        if len(self.history) < 2:
            return None
        trace, start = [], time.time()
        task, answer = self.history[-2]["content"], self.history[-1]["content"]
        self.tier, _ = self.pick_tier()
        self.notes = self.review(task, answer, trace)
        answer = self.revise(task, answer, self.notes, trace)
        self.history[-1] = {"role": "assistant", "content": answer}
        return self._finish(task, answer, trace, start)

    def _finish(self, task, answer, trace, start):
        revised = any("VERDICT: REVISE" in n.upper() for n in self.notes.values())
        result = {"answer": answer, "reviews": self.notes, "revised": revised, "trace": trace,
                  "seconds": round(time.time() - start, 1)}
        LOGS.mkdir(parents=True, exist_ok=True)
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "review": f"{self.review_mode}:{self.reviewer}",
                 "local_only": self.local_only, "seconds": result["seconds"], "revised": revised,
                 "trace": [{k: v for k, v in t.items() if k != "args"} for t in trace]}
        if CONFIG.get("log_content"):  # prompts and answers stay out of the log unless asked for
            entry.update(task=task[:2000], workdir=self.workdir, answer=answer, reviews=self.notes)
        with (LOGS / "runs.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
        return result


def models_used(trace):
    """Compact 'who did what' summary for a turn."""
    seen = []
    for t in trace:
        if "failed" in t or t.get("model") == "local files":
            continue
        label = f"{t['step']}: {t['model'].split('/')[-1]}"
        if label not in seen:
            seen.append(label)
    return seen

