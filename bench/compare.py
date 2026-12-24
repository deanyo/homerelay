"""Does handing work to a local model help Claude Code? Same tasks, four strategies.

  A  Claude alone, with Read, Grep and Glob.
  B  Claude with homerig available and nothing said about it: does it choose to delegate?
  C  Claude told to use homerig for the first pass, then check and finish: does delegation help when used?
  D  as C, with houtini-lm pointed straight at Ollama instead of homerig.

Every run gets the same fixture, task text, Claude model and read-only tools. Each run is one headless
`claude -p --output-format stream-json` session, so every tool call is visible: what was called, how much
text each result put into Claude's context, and whether Claude re-read the files after delegating.

Workloads: the semantic ones in workloads.py (items needs --items pointing at a copy of Botter Idle's
project/data/items.json), plus homerig.bench's log task as a negative control that grep should win.

This uses your Claude subscription, one session per task, strategy and repeat. API keys are removed from
the environment, as homerig itself does. Raw rows go to bench/results/; nothing is summarised away.

  python bench/compare.py --tasks triage dupes items log --strategies A B C --repeat 2 --items path/to/items.json
  python bench/compare.py --overhead      # what having the MCP tools loaded costs on a trivial prompt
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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import jobs  # noqa: E402
import models  # noqa: E402
import workloads  # noqa: E402

from homerig import bench  # noqa: E402
from homerig.config import CONFIG  # noqa: E402
from homerig.engine import child_env  # noqa: E402

READ_TOOLS = ["Read", "Grep", "Glob"]
EXPLICIT = {
    "C": "Use the homerig local_task tool for the first pass: give it the task and the file path(s). Then check its "
         "findings as you see fit and give the final answer.",
    "D": "Use the houtini code_task_files tool for the first pass: give it the task and the file path(s). Then check "
         "its findings as you see fit and give the final answer.",
}


def tasks(items_path):
    t = {"log": lambda: bench.log_fixture()[:3] + (bench.score_log,)}
    t["triage"] = lambda: workloads.triage_fixture() + (workloads.score_triage,)
    t["dupes"] = lambda: workloads.dupes_fixture() + (workloads.score_dupes,)
    if items_path:
        t["items"] = lambda: workloads.items_fixture(items_path) + (workloads.score_items,)
    t["extract"] = lambda: jobs.extract_fixture() + (jobs.score_extract,)
    t["codegen"] = lambda: jobs.codegen_fixture() + (jobs.score_codegen,)
    t["pentest"] = lambda: models.pentest_fixture() + (models.score_pentest,)
    return t


def mcp_config(strategy, root, houtini_model):
    if strategy in ("B", "C"):
        homerig = shutil.which("homerig") or str(Path(sys.executable).with_name("homerig"))
        env = {"HOMERIG_HOME": os.environ["HOMERIG_HOME"]} if os.environ.get("HOMERIG_HOME") else {}
        return ({"mcpServers": {"homerig": {"command": homerig, "args": ["mcp", "--root", str(root)], "env": env}}},
                ["mcp__homerig__local_task", "mcp__homerig__gpu_status"])
    cmd = ["cmd", "/c", "npx", "-y", "@houtini/lm"] if os.name == "nt" else ["npx", "-y", "@houtini/lm"]
    env = {"HOUTINI_LM_ENDPOINT_URL": CONFIG["ollama_url"], "HOUTINI_LM_MODEL": houtini_model}
    return {"mcpServers": {"houtini": {"command": cmd[0], "args": cmd[1:], "env": env}}}, ["mcp__houtini"]


def gateway_log():
    from homerig.gateway import LOG
    try:
        return [json.loads(x) for x in LOG.read_text(encoding="utf-8").splitlines()]
    except (OSError, ValueError):
        return []


def claude(prompt, root, strategy, model, houtini_model):
    cmd = [shutil.which("claude"), "-p", "--model", model, "--output-format", "stream-json", "--verbose",
           "--setting-sources", "user", "--permission-mode", "dontAsk", "--strict-mcp-config",
           "--tools", ",".join(READ_TOOLS)]
    allowed = list(READ_TOOLS)
    if strategy != "A":
        cfg, names = mcp_config(strategy, root, houtini_model)
        path = Path(root) / ".mcp-compare.json"
        path.write_text(json.dumps(cfg), encoding="utf-8")
        cmd += ["--mcp-config", str(path)]
        allowed += names
        if strategy in EXPLICIT:
            cmd += ["--append-system-prompt", EXPLICIT[strategy]]
    cmd += ["--allowedTools", *allowed]
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace",
                       cwd=root, timeout=1200, env=child_env())
    return [json.loads(x) for x in p.stdout.splitlines() if x.startswith("{")], p.stderr


def parse(events):
    """Tool calls in order, characters each result added to Claude's context, and the final result event."""
    calls, pending, result = [], {}, {}
    for e in events:
        if e.get("type") == "assistant":
            for c in e.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    call = {"name": c["name"], "input": c.get("input", {}), "result_chars": 0}
                    calls.append(call)
                    pending[c["id"]] = call
        elif e.get("type") == "user":
            for c in (e.get("message", {}).get("content") or []):
                if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in pending:
                    body = c.get("content")
                    text = body if isinstance(body, str) else json.dumps(body)
                    pending[c["tool_use_id"]]["result_chars"] = len(text)
                    pending[c["tool_use_id"]]["error"] = bool(c.get("is_error"))
        elif e.get("type") == "result":
            result = e
    return calls, result


def run(strategy, key, make, args):
    files, task, truth, scorer = make()
    with tempfile.TemporaryDirectory(prefix=f"homerig-compare-{key}-") as root:
        bench.write(files, root)
        before = len(gateway_log())
        start = time.time()
        events, err = claude(task, root, strategy, args.model, args.houtini_model)
        wall = round(time.time() - start, 1)
        local = [e for e in gateway_log()[before:] if e.get("outcome") == "ok"]
    calls, res = parse(events)
    row = {"strategy": strategy, "task": key, "wall_s": wall}
    if not res:
        return {**row, "error": err[-400:]}
    u = res.get("usage") or {}
    delegate = [c for c in calls if c["name"].startswith(("mcp__homerig__local_task", "mcp__houtini__"))
                and "discover" not in c["name"] and "list_models" not in c["name"]]
    first_delegation = calls.index(delegate[0]) if delegate else None
    reads_after = [c for c in calls[first_delegation + 1:] if c["name"] in READ_TOOLS] if delegate else []
    row.update(
        answer=res.get("result", ""), turns=res.get("num_turns"), claude_s=round((res.get("duration_ms") or 0) / 1000, 1),
        input_tokens=u.get("input_tokens", 0), cache_write_tokens=u.get("cache_creation_input_tokens", 0),
        cache_read_tokens=u.get("cache_read_input_tokens", 0), output_tokens=u.get("output_tokens", 0),
        models=list((res.get("modelUsage") or {}).keys()), is_error=res.get("is_error"),
        tool_calls=[{"name": c["name"], "result_chars": c["result_chars"], "error": c.get("error", False),
                     "input": {k: (v if len(str(v)) < 200 else str(v)[:200] + "...") for k, v in c["input"].items()}}
                    for c in calls],
        file_chars_into_claude=sum(c["result_chars"] for c in calls if c["name"] in READ_TOOLS),
        delegated=len(delegate), delegation_chars_into_claude=sum(c["result_chars"] for c in delegate),
        delegation_failed=sum(1 for c in delegate if c.get("error")), reads_after_delegating=len(reads_after),
        local_prompt_tokens=sum(e.get("prompt_tokens", 0) for e in local),
        local_completion_tokens=sum(e.get("completion_tokens", 0) for e in local),
        local_seconds=round(sum(e.get("s", 0) for e in local), 1))
    row["score"], row["detail"] = scorer(row["answer"], truth)
    row["score"] = round(row["score"], 2)
    return row


def overhead(args):
    """Cost of having the MCP tools loaded, on a prompt that needs no tools at all."""
    rows = []
    for strategy in ("A", "B", "D"):
        with tempfile.TemporaryDirectory() as root:
            events, _ = claude("Reply with the single word OK.", root, strategy, args.model, args.houtini_model)
        _, res = parse(events)
        u = res.get("usage") or {}
        total = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        rows.append({"strategy": strategy, "input_all": total, **u})
        print(f"  {strategy}: {total:,} input tokens (all kinds) for a one-word reply")
    return rows


def total_in(r):
    return r["input_tokens"] + r["cache_write_tokens"] + r["cache_read_tokens"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategies", nargs="+", default=["A", "B", "C"], choices=["A", "B", "C", "D"])
    ap.add_argument("--tasks", nargs="+", default=["triage", "dupes", "items", "log"])
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--model", default="sonnet", help="the Claude model for every run")
    ap.add_argument("--items", help="path to a copy of Botter Idle's project/data/items.json")
    ap.add_argument("--houtini-model", default=CONFIG["orchestrator_light"]["model"])
    ap.add_argument("--overhead", action="store_true", help="only measure the cost of loaded MCP tools")
    ap.add_argument("--label", default="", help="added to the results file name, e.g. ctx32k")
    args = ap.parse_args()
    if not shutil.which("claude"):
        sys.exit("Claude Code (claude) isn't on PATH.")
    out = HERE / "results" / f"compare-{time.strftime('%Y%m%d-%H%M%S')}{'-' + args.label if args.label else ''}.json"
    out.parent.mkdir(exist_ok=True)
    meta = {"model": args.model, "houtini_model": args.houtini_model, "label": args.label,
            "homerig_models": {t: (CONFIG[t]["model"], CONFIG[t]["num_ctx"]) for t in ("orchestrator", "orchestrator_light")}}
    if args.overhead:
        out.write_text(json.dumps({**meta, "overhead": overhead(args)}, indent=2), encoding="utf-8")
        return
    available = tasks(args.items)
    rows = []
    for _ in range(args.repeat):
        for key in args.tasks:
            for strategy in args.strategies:
                print(f"  {strategy} {key:<7}", end="", flush=True)
                row = run(strategy, key, available[key], args)
                rows.append(row)
                out.write_text(json.dumps({**meta, "rows": rows}, indent=2), encoding="utf-8")  # keep partial runs
                if "error" in row:
                    print(f"error: {row['error'][:120]}")
                    continue
                print(f"score {row['score']:.2f}  {row['wall_s']:>6.1f}s  {row['turns']:>2} turns  in {total_in(row):>7,}  "
                      f"out {row['output_tokens']:>5,}  file text into Claude {row['file_chars_into_claude']:>7,} chars  "
                      f"delegated {row['delegated']}  reads after {row['reads_after_delegating']}  "
                      f"local {row['local_prompt_tokens']:,} tok")
    print("\n  task     strategy  score  seconds  Claude input (all)  output  delegated")
    for key in args.tasks:
        for strategy in args.strategies:
            rs = [r for r in rows if r["task"] == key and r["strategy"] == strategy and "error" not in r]
            if rs:
                print(f"  {key:<8} {strategy:<9} {statistics.mean(r['score'] for r in rs):.2f}   "
                      f"{statistics.mean(r['wall_s'] for r in rs):6.1f}   {statistics.mean(total_in(r) for r in rs):>14,.0f}   "
                      f"{statistics.mean(r['output_tokens'] for r in rs):>6,.0f}   {sum(r['delegated'] > 0 for r in rs)}/{len(rs)}")
    print(f"\n  Saved to {out}")


if __name__ == "__main__":
    main()
