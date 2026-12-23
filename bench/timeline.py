"""Record what happens to GPU memory when a game starts while homerig is working, and draw it.

  python bench/timeline.py record             # keeps homerig busy and samples every second; Ctrl+C to stop
  python bench/timeline.py draw <file.jsonl>  # writes an SVG chart next to it

While recording, a background loop sends the benchmark's log task to the gateway (the same path Claude Code
uses), so homerig is genuinely working. Start a game partway through, play for a minute, quit, and wait about
a minute more. Each sample has total GPU memory in use, the share Ollama's models hold, GPU load, the gateway's
state and the games it sees, and the outcome of each task. Nothing is simulated.
"""

import json
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from homerig import bench, gpu  # noqa: E402
from homerig.config import CONFIG  # noqa: E402


def ours_mib():
    try:
        with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/ps", timeout=2) as r:
            return sum(m.get("size_vram", 0) for m in json.load(r).get("models", [])) // 2**20
    except OSError:
        return 0


def worker(events, stop):
    """Keep homerig busy with real tasks; record each outcome."""
    from homerig.mcp_server import run_local_task
    files, task, _ = bench.log_fixture()
    with tempfile.TemporaryDirectory() as root:
        bench.write(files, root)
        while not stop.is_set():
            start = time.time()
            r = run_local_task({"task": task, "paths": list(files), "max_tokens": 600}, Path(root))
            events.append({"t": start, "end": time.time(), "status": r["status"],
                           "why": (r.get("answer") or "")[:120] if r["status"] != "ok" else None})
            stop.wait(2 if r["status"] == "ok" else 5)


def record():
    from homerig.mcp_server import request
    out = HERE / "results" / f"timeline-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
    out.parent.mkdir(exist_ok=True)
    events, stop = [], threading.Event()
    threading.Thread(target=worker, args=(events, stop), daemon=True).start()
    print(f"Recording to {out}. homerig is working; start a game when you like, quit it, then Ctrl+C a minute later.")
    t0, written = time.time(), 0
    try:
        with out.open("w", encoding="utf-8") as f:
            while True:
                g = gpu.probe() or {}
                code, h = request("/health", timeout=3)
                h = h if code == 200 else {}
                row = {"t": round(time.time() - t0, 1), "gpu": g.get("name"), "used": g.get("used"), "total": g.get("total"),
                       "util": g.get("util"), "ours": ours_mib(), "state": h.get("state"), "games": h.get("games")}
                for e in events[written:]:
                    f.write(json.dumps({"task": True, **e, "t": round(e["t"] - t0, 1), "end": round(e["end"] - t0, 1)}) + "\n")
                written = len(events)
                f.write(json.dumps(row) + "\n")
                f.flush()
                print(f"\r  {row['t']:>6.0f}s  {row['state'] or '?':<8} VRAM {row['used']} MiB (homerig {row['ours']})  "
                      f"load {row['util']}%  {', '.join(row['games'] or [])[:30]:<30}", end="", flush=True)
                time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
        print(f"\nSaved {out}. Draw it with: python bench/timeline.py draw {out}")


def gpu_name(samples):
    return next((s["gpu"] for s in samples if s.get("gpu")), "the GPU").replace("NVIDIA GeForce ", "")


def draw(path):
    rows = [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines()]
    samples = [r for r in rows if not r.get("task") and r.get("used") is not None]
    tasks = [r for r in rows if r.get("task")]
    W, H, L, R, T, B = 1200, 520, 70, 30, 60, 90
    span = samples[-1]["t"] or 1
    total = max(r["total"] for r in samples)
    x = lambda t: L + (W - L - R) * t / span  # noqa: E731
    y = lambda m: T + (H - T - B) * (1 - m / total)  # noqa: E731
    base = y(0)
    other = " ".join(f"{x(r['t']):.1f},{y(r['used']):.1f}" for r in samples)
    mine = " ".join(f"{x(r['t']):.1f},{y(r['ours']):.1f}" for r in samples)
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="Segoe UI, system-ui, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#1b1b1a"/>']
    # Bands where a game was running.
    band = None
    for r in samples + [{"t": span, "state": None}]:
        gaming = r.get("state") == "gaming"
        if gaming and band is None:
            band = r["t"]
        elif not gaming and band is not None:
            svg.append(f'<rect x="{x(band):.1f}" y="{T}" width="{x(r["t"]) - x(band):.1f}" height="{base - T:.1f}" fill="#3a2a22"/>')
            names = next((s["games"] for s in samples if s["t"] >= band and s.get("games")), []) or ["game"]
            svg.append(f'<text x="{x(band) + 8:.1f}" y="{T + 22}" fill="#d97757" font-size="18">{names[0]} running</text>')
            band = None
    svg.append(f'<polygon points="{x(0):.1f},{base:.1f} {other} {x(span):.1f},{base:.1f}" fill="#5b5b58"/>')
    svg.append(f'<polygon points="{x(0):.1f},{base:.1f} {mine} {x(span):.1f},{base:.1f}" fill="#d97757"/>')
    for gb in range(0, int(total / 1024) + 1, 4):
        svg.append(f'<text x="{L - 12}" y="{y(gb * 1024) + 6:.1f}" fill="#8a8a8a" font-size="16" text-anchor="end">{gb} GB</text>')
    for t in range(0, int(span) + 1, 60):
        svg.append(f'<text x="{x(t):.1f}" y="{base + 26:.1f}" fill="#8a8a8a" font-size="16" text-anchor="middle">{t // 60} min</text>')
    for k in tasks:  # one tick per task: orange done, grey refused or stopped
        colour = "#d97757" if k["status"] == "ok" else "#8a8a8a"
        width = max(x(k["end"]) - x(k["t"]), 2)
        svg.append(f'<rect x="{x(k["t"]):.1f}" y="{base + 40:.1f}" width="{width:.1f}" height="10" fill="{colour}"/>')
    title = f"GPU memory on {gpu_name(samples)} while homerig works and a game starts"
    svg.append(f'<text x="{L}" y="{T - 24}" fill="#ece9e2" font-size="22">{title}</text>')
    svg.append(f'<text x="{L}" y="{H - 14}" fill="#8a8a8a" font-size="16"><tspan fill="#d97757">orange</tspan>: homerig\'s '
               'models and the tasks it finished.  grey: everything else, and tasks it refused or stopped.</text>')
    svg.append("</svg>")
    out = Path(path).with_suffix(".svg")
    out.write_text("\n".join(svg), encoding="utf-8")
    print(f"Wrote {out}")


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "record":
        record()
    elif len(sys.argv) >= 3 and sys.argv[1] == "draw":
        draw(sys.argv[2])
    else:
        print(__doc__)
