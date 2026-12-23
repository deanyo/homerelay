"""How big a context can the local models really use on this GPU?

For each model and context size: unload everything, load the model with that num_ctx, send a document that
fills about 85% of the window with three facts planted near the start, middle and end, and ask for all three.
Records load time, prompt and generation speed, VRAM (Ollama's own figure and nvidia-smi), whether any of the
model spilled to system RAM, and which facts it recalled.

Talks to Ollama directly; homerig isn't involved. Close games first unless measuring under load is the point.

  python bench/context.py                                  # homerig's two models at 12k and 32k
  python bench/context.py --models qwen3:8b --ctx 8192 16384 32768 49152

KV cache quantisation (much less VRAM per token) is a server setting: start Ollama with
OLLAMA_FLASH_ATTENTION=1 and OLLAMA_KV_CACHE_TYPE=q8_0, then run this again with --label kvq8.
"""

import argparse
import json
import random
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from homerig import gpu  # noqa: E402
from homerig.config import CONFIG  # noqa: E402

URL = CONFIG["ollama_url"]
NEEDLES = [  # (where, fact, question, answer pattern)
    (0.10, "The archive door code is 4417.", "What is the archive door code?", "4417"),
    (0.50, "The night courier is called Benedikt Varga.", "What is the night courier called?", "varga"),
    (0.90, "The spare generator runs on biodiesel from Hollins Farm.", "Where does the spare generator's fuel come from?", "hollins"),
]


def call(path, body=None, timeout=900):
    req = urllib.request.Request(URL + path, json.dumps(body).encode() if body else None,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def unload_all():
    for m in call("/api/ps").get("models", []):
        call("/api/generate", {"model": m["name"], "keep_alive": 0})
    time.sleep(2)


def document(tokens):
    rng = random.Random(1)
    words = ("the courier depot handles parcels routes vans drivers shifts weekly reports invoices schedules "
             "warehouse loading dock forklift inventory pallets labels scanners maintenance checks safety").split()
    sentences = []
    while sum(len(s) for s in sentences) < tokens * 4.2:  # about 4.2 characters per token for plain English
        sentences.append(" ".join(rng.choice(words) for _ in range(rng.randint(8, 16))).capitalize() + ".")
    for where, fact, _, _ in NEEDLES:
        sentences.insert(int(len(sentences) * where), fact)
    return " ".join(sentences)


def measure(model, ctx):
    unload_all()
    base = (gpu.probe() or {}).get("used")
    doc = document(int(ctx * 0.85) - 300)
    questions = "\n".join(f"{i + 1}. {q}" for i, (_, _, q, _) in enumerate(NEEDLES))
    body = {"model": model, "stream": False, "think": False, "keep_alive": "2m",
            "options": {"num_ctx": ctx, "num_predict": 120, "temperature": 0},
            "messages": [{"role": "user", "content": f"{doc}\n\n---\nAnswer from the text above, one numbered line each:\n{questions}"}]}
    start = time.time()
    r = call("/api/chat", body)
    wall = time.time() - start
    ps = next((m for m in call("/api/ps").get("models", []) if m["name"].startswith(model.split(":")[0])), {})
    used = (gpu.probe() or {}).get("used")
    answer = r.get("message", {}).get("content", "")
    lines = answer.lower().splitlines()
    recalled = [any(pat in ln for ln in lines if ln.strip().startswith(f"{i + 1}")) or pat in answer.lower()
                for i, (_, _, _, pat) in enumerate(NEEDLES)]
    ns = 1e9
    row = {"model": model, "ctx": ctx, "prompt_tokens": r.get("prompt_eval_count"),
           "truncated": (r.get("prompt_eval_count") or 0) >= ctx - 8,
           "load_s": round(r.get("load_duration", 0) / ns, 1),
           "prompt_tok_s": round(r["prompt_eval_count"] / (r["prompt_eval_duration"] / ns)) if r.get("prompt_eval_duration") else None,
           "gen_tok_s": round(r["eval_count"] / (r["eval_duration"] / ns), 1) if r.get("eval_duration") else None,
           "wall_s": round(wall, 1), "ollama_size_mib": ps.get("size", 0) // 2**20,
           "ollama_vram_mib": ps.get("size_vram", 0) // 2**20,
           "spilled_to_ram_mib": (ps.get("size", 0) - ps.get("size_vram", 0)) // 2**20,
           "nvidia_smi_delta_mib": used - base if used is not None and base is not None else None,
           "recall_start_middle_end": recalled, "answer": answer}
    return row


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--models", nargs="+", default=[CONFIG["orchestrator_light"]["model"], CONFIG["orchestrator"]["model"]])
    ap.add_argument("--ctx", nargs="+", type=int, default=[12288, 32768])
    ap.add_argument("--label", default="")
    args = ap.parse_args()
    g = gpu.probe()
    print(f"{g['name'] if g else 'unknown GPU'}: {g['used'] if g else '?'} MiB in use before starting\n")
    rows = []
    for model in args.models:
        for ctx in args.ctx:
            print(f"  {model.split('/')[-1]:<28} {ctx:>6}  ", end="", flush=True)
            try:
                row = measure(model, ctx)
            except OSError as e:
                print(f"failed: {e}")
                rows.append({"model": model, "ctx": ctx, "error": str(e)})
                continue
            rows.append(row)
            print(f"load {row['load_s']:>5}s  prompt {row['prompt_tok_s']} tok/s  gen {row['gen_tok_s']} tok/s  "
                  f"VRAM {row['ollama_vram_mib']} MiB  spilled {row['spilled_to_ram_mib']} MiB  "
                  f"recall {''.join('Y' if x else 'n' for x in row['recall_start_middle_end'])}"
                  + ("  TRUNCATED" if row["truncated"] else ""))
    unload_all()
    out = HERE / "results" / f"context-{time.strftime('%Y%m%d-%H%M%S')}{'-' + args.label if args.label else ''}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"gpu": g, "rows": rows}, indent=2), encoding="utf-8")
    print(f"\n  Saved to {out}")


if __name__ == "__main__":
    main()
