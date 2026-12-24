"""Is it the model, or the way homerig uses it? Runs the benchmark tasks straight against Ollama with the same
prompt local_task builds, varying the model, thinking and context size.

  python bench/models.py --models qwen3:14b gpt-oss:20b --think off on --ctx 32768 --items path/to/items.json

Each run records the score, time, tokens (thinking included), whether the whole input fitted, and how much of
the model sat in GPU memory. Results go to bench/results/models-<time>.json, answers included.

Tasks: the five from `homerig benchmark`, the three semantic workloads, and "pentest": find the security holes in
homerig's gateway as it was at commit 9ef9a9c, before they were found and fixed. Its scorer checks for the four
real ones. Read the answers too: the scorer doesn't penalise invented problems.
"""

import argparse
import json
import re
import statistics
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import jobs  # noqa: E402
import workloads  # noqa: E402

from homerig import bench  # noqa: E402
from homerig.config import CONFIG  # noqa: E402
from homerig.files import Folder, estimate_tokens  # noqa: E402

SYSTEM = ("You are a careful assistant doing one bounded task. Be accurate and concise. If the files don't contain "
          "the answer, say so instead of guessing.")

PENTEST_TASK = """You are reviewing this HTTP gateway for security and robustness problems. It sits in front of
Ollama on a gaming PC and listens on 127.0.0.1 (trusted without a token) and on a Tailscale address.
List the real problems you can find in this code: ways to get in without authorisation, ways for a web page or
another device to misuse it, ways to crash a request handler, ways to make it hold GPU memory. For each: the
function involved, the request that triggers it, and why. Only list problems the code really has."""

PENTEST_TRUTH = {
    # A web page in the user's browser can reach the trusted loopback listener: no Host or Origin check.
    "browser": r"rebind|cross[- ]site|csrf|\borigin\b|web ?page|malicious (site|website|page)|browser",
    # Wrong JSON types crash handlers: a non-string model, non-object messages, string max_tokens, pause minutes.
    "types": r"typeerror|attributeerror|valueerror|unhashable|non-string|not a string|wrong type|int\(|"
             r"isinstance|type check|validat",
    # A client-supplied num_ctx passes straight through to Ollama.
    "num_ctx": r"num_ctx|context (size|window|length)",
    # /pause takes any minutes value: huge, negative or non-numeric.
    "pause": r"/pause|minutes",
}


def pentest_fixture(scale=1):
    text = (HERE / "fixtures" / "gateway_9ef9a9c.py.txt").read_text(encoding="utf-8")
    return {"gateway.py": text}, PENTEST_TASK, PENTEST_TRUTH


def score_pentest(answer, truth):
    a = answer.lower()
    found = {k: bool(re.search(rx, a)) for k, rx in truth.items()}
    return sum(found.values()) / len(found), found


def tasks(items_path):
    t = {k: (fixture, scorer) for k, (_, fixture, scorer) in bench.TASKS.items()}
    t["triage"] = (lambda scale=1: workloads.triage_fixture(), workloads.score_triage)
    t["dupes"] = (lambda scale=1: workloads.dupes_fixture(), workloads.score_dupes)
    if items_path:
        t["items"] = (lambda scale=1: workloads.items_fixture(items_path), workloads.score_items)
    t["pentest"] = (pentest_fixture, score_pentest)
    t["extract"] = (jobs.extract_fixture, jobs.score_extract)
    t["codegen"] = (jobs.codegen_fixture, jobs.score_codegen)
    return t


def prompt_for(files, task):
    """The prompt local_task sends: every file whole, with line numbers, then the task."""
    if not files:
        return task
    with tempfile.TemporaryDirectory() as root:
        bench.write(files, root)
        folder = Folder(root)
        text = "\n\n".join(folder.read(name, max_chars=10**8) for name in files)
    return f"Files:\n\n{text}\n\n---\nTask (answer exactly this, in the format asked for):\n{task}"


def post(path, body, timeout):
    req = urllib.request.Request(CONFIG["ollama_url"] + path, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def on_gpu(model):
    """Share of the loaded model held in GPU memory, 0 to 1."""
    try:
        with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/ps", timeout=5) as r:
            for m in json.load(r).get("models", []):
                if m["name"] == model or m["model"] == model:
                    return round(m.get("size_vram", 0) / max(m.get("size", 1), 1), 2)
    except (OSError, ValueError):
        pass
    return None


def unload(model):
    try:
        post("/api/generate", {"model": model, "keep_alive": 0}, timeout=60)
    except Exception:  # noqa: BLE001
        pass


def run(model, key, fixture, scorer, think, ctx, answer_tokens=3000, temperature=0.2):
    files, task, truth = fixture()
    prompt = prompt_for(files, task)
    body = {"model": model, "stream": False, "keep_alive": "10m", "think": think,
            "options": {"num_ctx": ctx, "num_predict": answer_tokens + (0 if think is False else 8000)},
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": prompt}]}
    if think is None:
        body.pop("think")
    if temperature is not None:  # None: the model's own default, as the gateway sends
        body["options"]["temperature"] = temperature
    start = time.time()
    try:
        r = post("/api/chat", body, timeout=1800)
    except Exception as e:  # noqa: BLE001
        return {"task": key, "model": model, "think": think, "ctx": ctx, "error": f"{type(e).__name__}: {e}"[:300]}
    answer = (r.get("message") or {}).get("content", "").strip()
    thinking = (r.get("message") or {}).get("thinking", "") or ""
    score, detail = scorer(answer, truth)
    prompt_tokens = r.get("prompt_eval_count", 0)
    return {"task": key, "model": model, "think": think, "ctx": ctx, "score": round(score, 2), "detail": detail,
            "seconds": round(time.time() - start, 1), "prompt_tokens": prompt_tokens,
            "estimate": estimate_tokens(prompt), "fitted": prompt_tokens < ctx // 2 - 16 or prompt_tokens > ctx // 2 + 16,
            "answer_tokens": r.get("eval_count", 0), "thinking_chars": len(thinking),
            "gen_tok_s": round(r.get("eval_count", 0) / (r.get("eval_duration", 1) / 1e9), 1) if r.get("eval_duration") else None,
            "done_reason": r.get("done_reason"), "on_gpu": on_gpu(model), "answer": answer}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--tasks", nargs="+")
    ap.add_argument("--think", nargs="+", default=["off"], choices=["off", "on", "default"])
    ap.add_argument("--ctx", nargs="+", type=int, default=[32768])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--items")
    ap.add_argument("--label", default="")
    ap.add_argument("--temperature", default="0.2", help="a number, or 'model' for the model's own default")
    args = ap.parse_args()
    available = tasks(args.items)
    keys = args.tasks or list(available)
    out = HERE / "results" / f"models-{time.strftime('%Y%m%d-%H%M%S')}{'-' + args.label if args.label else ''}.json"
    out.parent.mkdir(exist_ok=True)
    rows = []
    for model in args.models:
        for ctx in args.ctx:
            for t in args.think:
                think = {"off": False, "on": True, "default": None}[t]
                for _ in range(args.repeat):
                    for key in keys:
                        fixture, scorer = available[key]
                        temp = None if args.temperature == "model" else float(args.temperature)
                        row = run(model, key, fixture, scorer, think, ctx, temperature=temp)
                        row["temperature"] = temp
                        rows.append(row)
                        out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
                        print(f"  {model:<34} think {t:<7} ctx {ctx:>6} {key:<8} "
                              + (f"score {row['score']:.2f}  {row['seconds']:>6.1f}s  in {row['prompt_tokens']:>6}"
                                 f"{'' if row['fitted'] else ' CUT'}  out {row['answer_tokens']:>5}  think "
                                 f"{row['thinking_chars']:>6}ch  gpu {row['on_gpu']}  {row['done_reason']}  {row['detail']}"
                                 if "score" in row else row["error"]), flush=True)
        unload(model)  # two models loaded at once can spill into system RAM
    print("\n  model                              think   task      mean")
    for model in args.models:
        for t in args.think:
            for key in keys:
                s = [r["score"] for r in rows if r["model"] == model and r["task"] == key and "score" in r
                     and r["think"] == {"off": False, "on": True, "default": None}[t]]
                if s:
                    print(f"  {model:<34} {t:<7} {key:<8}  {statistics.mean(s):.2f}")
    print(f"  Saved to {out}")


if __name__ == "__main__":
    main()
