"""Claude Code with and without a local model, on homerig's benchmark tasks.

  A  Claude Code alone: it reads the files itself (Read, Grep, Glob).
  B  Claude Code + houtini-lm pointed straight at Ollama (no GPU awareness).
  C  Claude Code + `homerig mcp` through the gateway.

Every run gets the same fixture, the same task text, the same Claude model and the same read-only tools.
B and C get one identical extra sentence telling Claude a local-model tool exists. Results come from
`claude -p --output-format json`: Claude's token usage, turns and time, and the answer, scored against the
planted ground truth. Local-side numbers for B and C are in the gateway log or houtini's own stats.

This uses your Claude subscription (each task is one headless session per configuration). It never uses
an API key: ANTHROPIC_API_KEY and friends are removed from the environment, as homerig itself does.

  python bench/compare.py --configs A C --model sonnet
  python bench/compare.py --tasks log tests --repeat 3 --houtini-model qwen3:8b

Writes bench/results/compare-<time>.json and prints a table. Gaming FPS isn't measured here; see
bench/README.md for doing that by hand with PresentMon or CapFrameX.
"""

import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from homerig import bench  # noqa: E402
from homerig.config import CONFIG  # noqa: E402
from homerig.engine import child_env  # noqa: E402

NUDGE = ("A tool backed by a local model on the user's GPU is available. Prefer it for reading bulky files, "
         "then check anything you rely on.")
READ_TOOLS = ["Read", "Grep", "Glob"]


def mcp_config(kind, root, args):
    if kind == "C":
        homerig = shutil.which("homerig") or str(Path(sys.executable).with_name("homerig"))
        env = {"HOMERIG_HOME": os.environ["HOMERIG_HOME"]} if os.environ.get("HOMERIG_HOME") else {}
        return {"mcpServers": {"homerig": {"command": homerig, "args": ["mcp", "--root", str(root)], "env": env}}}, \
            ["mcp__homerig__local_task", "mcp__homerig__gpu_status"]
    cmd = ["cmd", "/c", "npx", "-y", "@houtini/lm"] if os.name == "nt" else ["npx", "-y", "@houtini/lm"]
    env = {"HOUTINI_LM_ENDPOINT_URL": CONFIG["ollama_url"]}
    if args.houtini_model:
        env["HOUTINI_LM_MODEL"] = args.houtini_model
    return {"mcpServers": {"houtini": {"command": cmd[0], "args": cmd[1:], "env": env}}}, ["mcp__houtini"]


def local_calls():
    from homerig.gateway import LOG
    try:
        return sum(1 for line in LOG.read_text(encoding="utf-8").splitlines() if '"outcome": "ok"' in line)
    except OSError:
        return 0


def run(kind, key, args):
    title, fixture, scorer = bench.TASKS[key]
    files, task, truth = fixture()
    with tempfile.TemporaryDirectory(prefix=f"homerig-compare-{key}-") as root:
        bench.write(files, root)
        cmd = [shutil.which("claude"), "-p", "--model", args.model, "--output-format", "json",
               "--setting-sources", "user", "--permission-mode", "dontAsk", "--strict-mcp-config",
               "--tools", ",".join(READ_TOOLS)]
        allowed = list(READ_TOOLS)
        if kind != "A":
            cfg, tools = mcp_config(kind, root, args)
            path = Path(root) / ".mcp-compare.json"
            path.write_text(json.dumps(cfg), encoding="utf-8")
            cmd += ["--mcp-config", str(path), "--append-system-prompt", NUDGE]
            allowed += tools
        cmd += ["--allowedTools", *allowed]
        start, before = time.time(), local_calls()
        p = subprocess.run(cmd, input=task, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           cwd=root, timeout=900, env=child_env())
    row = {"config": kind, "task": key, "wall_s": round(time.time() - start, 1)}
    if kind == "C":  # did Claude actually hand anything to the GPU?
        row["local_calls"] = local_calls() - before
    try:
        d = json.loads(p.stdout)
    except ValueError:
        return {**row, "error": (p.stderr or p.stdout)[-400:]}
    u = d.get("usage") or {}
    row.update(answer=d.get("result", ""), turns=d.get("num_turns"), claude_s=round((d.get("duration_ms") or 0) / 1000, 1),
               input_tokens=u.get("input_tokens", 0), cache_write_tokens=u.get("cache_creation_input_tokens", 0),
               cache_read_tokens=u.get("cache_read_input_tokens", 0), output_tokens=u.get("output_tokens", 0),
               models=list((d.get("modelUsage") or {}).keys()), is_error=d.get("is_error"))
    row["score"], row["detail"] = scorer(row["answer"], truth)
    row["score"] = round(row["score"], 2)
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--configs", nargs="+", default=["A", "B", "C"], choices=["A", "B", "C"])
    ap.add_argument("--tasks", nargs="+", default=list(bench.TASKS), choices=list(bench.TASKS))
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--model", default="sonnet", help="the Claude model for every run")
    ap.add_argument("--houtini-model", default=CONFIG["orchestrator_light"]["model"],
                    help="model houtini-lm uses (default: homerig's light model, so B and C match while gaming)")
    args = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("Claude Code (claude) isn't on PATH.")
    rows = []
    for _ in range(args.repeat):
        for key in args.tasks:
            for kind in args.configs:
                print(f"  {kind} {key:<6}", end="", flush=True)
                row = run(kind, key, args)
                rows.append(row)
                if "error" in row:
                    print(f"error: {row['error'][:120]}")
                    continue
                total_in = row["input_tokens"] + row["cache_write_tokens"] + row["cache_read_tokens"]
                print(f"score {row['score']:.2f}  {row['wall_s']:>6.1f}s  {row['turns']} turns  "
                      f"in {total_in:>7,} (cache read {row['cache_read_tokens']:,})  out {row['output_tokens']:,}"
                      + (f"  local calls {row['local_calls']}" if "local_calls" in row else ""))
    out = Path(__file__).parent / "results" / f"compare-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"model": args.model, "houtini_model": args.houtini_model, "rows": rows}, indent=2),
                   encoding="utf-8")
    print("\n  config  score  seconds  Claude input tokens (all kinds)  output tokens")
    for kind in args.configs:
        rs = [r for r in rows if r["config"] == kind and "error" not in r]
        if rs:
            tin = statistics.mean(r["input_tokens"] + r["cache_write_tokens"] + r["cache_read_tokens"] for r in rs)
            print(f"  {kind:<7} {statistics.mean(r['score'] for r in rs):.2f}   {statistics.mean(r['wall_s'] for r in rs):6.1f}"
                  f"   {tin:>12,.0f}                    {statistics.mean(r['output_tokens'] for r in rs):>8,.0f}")
    print(f"\n  Saved to {out}")


if __name__ == "__main__":
    main()
