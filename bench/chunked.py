"""The same items task, split into chunks: does a model that fails on the whole list succeed piece by piece?

Each chunk keeps the header line, gets the same task, and runs as a separate request; the answers are joined and
scored once with the usual scorer, so the score is directly comparable with bench/models.py's.

  python bench/chunked.py --models qwen3:14b --think off on --lines 60 --items path/to/items.json
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import models  # noqa: E402
import workloads  # noqa: E402


def chunks(text, lines_per_chunk):
    header, *rows = text.rstrip("\n").split("\n")
    for i in range(0, len(rows), lines_per_chunk):
        yield header + "\n" + "\n".join(rows[i:i + lines_per_chunk]) + "\n"


def run(model, items_path, think, lines_per_chunk, ctx):
    files, task, truth = workloads.items_fixture(items_path)
    parts = list(chunks(files["items.txt"], lines_per_chunk))
    answers, start, cut, tokens = [], time.time(), 0, 0
    for part in parts:
        row = models.run(model, "items", lambda part=part: ({"items.txt": part}, task, truth), workloads.score_items,
                         think, ctx, answer_tokens=1500)
        answers.append(row.get("answer", ""))
        cut += row.get("done_reason") == "length"
        tokens += row.get("answer_tokens", 0)
    score, detail = workloads.score_items("\n".join(answers), truth)
    return {"model": model, "think": think, "lines": lines_per_chunk, "chunks": len(parts), "score": round(score, 2),
            "precision": detail["precision"], "extra": len(detail["extra"]), "missed": detail["missed"],
            "seconds": round(time.time() - start, 1), "cut_off": cut, "answer_tokens": tokens}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", required=True)
    ap.add_argument("--think", nargs="+", default=["off"], choices=["off", "on", "default"])
    ap.add_argument("--lines", type=int, nargs="+", default=[60])
    ap.add_argument("--ctx", type=int, default=16384)
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--items", required=True)
    args = ap.parse_args()
    rows = []
    out = HERE / "results" / f"chunked-{time.strftime('%Y%m%d-%H%M%S')}.json"
    for model in args.models:
        for t in args.think:
            for lines in args.lines:
                for _ in range(args.repeat):
                    row = run(model, args.items, {"off": False, "on": True, "default": None}[t], lines, args.ctx)
                    rows.append(row)
                    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
                    print(f"  {model:<34} think {t:<7} {lines:>3} lines x {row['chunks']:>2}  recall {row['score']:.2f}  "
                          f"precision {row['precision']}  extra {row['extra']}  {row['seconds']}s  cut off {row['cut_off']}",
                          flush=True)
    if args.repeat > 1:
        for model in args.models:
            for t in args.think:
                s = [r["score"] for r in rows if r["model"] == model and r["think"] == {"off": False, "on": True,
                                                                                         "default": None}[t]]
                print(f"  {model} think {t}: mean {statistics.mean(s):.2f}")
    print(f"  Saved to {out}")


if __name__ == "__main__":
    main()
