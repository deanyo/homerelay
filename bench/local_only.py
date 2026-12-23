"""The local model alone on the semantic workloads, through the same path as the local_task tool.

Answers the question underneath the Claude comparison: how good is the local answer that Claude is deciding
whether to trust?

  python bench/local_only.py --items path/to/items.json --repeat 2
"""

import argparse
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

from compare import tasks  # noqa: E402

from homerig import bench  # noqa: E402
from homerig.mcp_server import run_local_task  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", nargs="+", default=["triage", "dupes", "items", "log"])
    ap.add_argument("--items")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    available, rows = tasks(args.items), []
    for _ in range(args.repeat):
        for key in args.tasks:
            files, task, truth, scorer = available[key]()
            with tempfile.TemporaryDirectory() as root:
                bench.write(files, root)
                r = run_local_task({"task": task, "paths": list(files), "max_tokens": 3000}, Path(root))
            row = {"task": key, **{k: r.get(k) for k in ("status", "model", "seconds", "prompt_tokens",
                                                         "completion_tokens", "notes", "answer")}}
            if r["status"] in ("ok", "partial"):
                row["score"], row["detail"] = scorer(r["answer"], truth)
                row["score"] = round(row["score"], 2)
            rows.append(row)
            print(f"  {key:<7} {r['status']:<8} score {row.get('score', '-')}  {r.get('seconds')}s  "
                  f"{r.get('prompt_tokens')} tokens in  {r.get('completion_tokens')} out  {row.get('detail', '')}")
    for key in args.tasks:
        scores = [r["score"] for r in rows if r["task"] == key and "score" in r]
        if scores:
            print(f"  {key:<7} mean {statistics.mean(scores):.2f}")
    out = HERE / "results" / f"local-only-{time.strftime('%Y%m%d-%H%M%S')}{'-' + args.label if args.label else ''}.json"
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"  Saved to {out}")


if __name__ == "__main__":
    main()
