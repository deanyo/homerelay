"""`homerig benchmark` and `homerig demo`: real tasks with known answers, run the way Claude Code runs them.

Each task writes a fixture to a temporary folder (generated from a fixed seed, so everyone gets the same
files), sends it through mcp_server.run_local_task (the same code path as the local_task tool, files read
here and sent to the gateway) and scores the answer against the planted ground truth.

What is measured: whether the work ran, time, time to first token, tokens the local model read and wrote,
accuracy against the known answers, and GPU memory and load while it ran. What isn't: cloud tokens. Those
depend on what your agent would have done instead; bench/compare.py measures that with Claude Code.
"""

import json
import platform
import random
import re
import statistics
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import __version__, gpu
from .config import CONFIG, HOME

# --- fixtures ----------------------------------------------------------------------
# Each returns (files {relative path: text}, task, ground truth). Sizes are chosen to fit an 8B model's
# 12k context with room for the answer; scale > 1 makes them bigger, to see how truncation is reported.

PROBLEMS = [
    ("db", r"db|database|connection refused|5432|postgres", "ERROR db.pool: connection refused to 10.0.4.12:5432 (attempt {n})", 6),
    ("payments", r"payment|card|processor", "ERROR payments: card processor timeout after 30000ms order=ORD-{order}", 3),
    ("disk", r"disk|storage|full|/var/lib", "CRITICAL storage: /var/lib/app is 98% full", 1),
]


def log_fixture(scale=1):
    rng = random.Random(7)
    n = 380 * scale
    t = datetime(2026, 12, 1, 9, 0, 0)
    noise = [
        lambda: f"INFO api: GET /api/orders/{rng.randint(1000, 9999)} 200 {rng.randint(8, 90)}ms",
        lambda: f"INFO worker: job {rng.randint(10000, 99999)} completed in {rng.randint(100, 900)}ms",
        lambda: f"DEBUG cache: hit ratio 0.{rng.randint(85, 99)}",
        lambda: f"INFO auth: login ok user=u{rng.randint(1, 400)}",
        lambda: "INFO retry: request succeeded, no error after 1 retry",
        lambda: f"WARN db.query: slow query took {rng.randint(1200, 4000)}ms",
    ]
    slots = rng.sample(range(20, n - 5), sum(c for *_, c in PROBLEMS))
    plan, i = {}, 0
    for key, _, template, count in PROBLEMS:
        for k in range(count):
            plan[slots[i]] = (key, template.format(n=k + 1, order=rng.randint(10000, 99999)))
            i += 1
    lines, truth = [], {key: {"count": c, "first": None} for key, _, _, c in PROBLEMS}
    for ln in range(1, n + 1):
        t += timedelta(seconds=rng.randint(1, 4))
        if ln in plan:
            key, msg = plan[ln]
            truth[key]["first"] = truth[key]["first"] or ln
        else:
            msg = rng.choice(noise)()
        lines.append(f"{t:%Y-%m-%d %H:%M:%S} {msg}")
    task = ("app.log is an application log. List every distinct ERROR or CRITICAL problem in it (ignore INFO, DEBUG "
            "and WARN lines). For each, give a short name, how many times it occurs, and the line number of its "
            "first occurrence. One line per problem, in the form: name | count | first line")
    return {"app.log": "\n".join(lines) + "\n"}, task, truth


def score_log(answer, truth):
    points, rows = 0, [r for r in answer.splitlines() if r.strip()]
    detail = {}
    for key, pattern, _, _ in PROBLEMS:
        row = next((r for r in rows if re.search(pattern, r, re.I)), None)
        nums = [int(x) for x in re.findall(r"\d+", row or "")]
        found = row is not None
        count_ok = found and truth[key]["count"] in nums
        line_ok = found and truth[key]["first"] in nums
        points += found + count_ok + line_ok
        detail[key] = {"found": found, "count": count_ok, "first_line": line_ok}
    return points / 9, detail


BUGGY = {
    "shop/cart.py": '''"""Cart maths for the shop."""


def subtotal(items):
    """Sum of price times quantity."""
    return sum(item["price"] * item["qty"] for item in items)


def apply_discount(total, percent):
    """Take percent (0-100) off total."""
    return total - total * percent


def paginate(items, page, per_page):
    """Items on a page. Pages are numbered from 1."""
    start = page * per_page
    return items[start:start + per_page]


def item_count(items):
    """Total number of units in the cart."""
    return sum(item["qty"] for item in items)
''',
    "shop/stock.py": '''"""Stock checks."""


def can_ship(stock, qty):
    """True if there is enough stock to ship qty units."""
    return stock > qty


def reorder_needed(stock, threshold):
    """True once stock has fallen to the threshold or below."""
    return stock <= threshold


def reserve(stock, qty):
    """Stock left after reserving qty units; never below zero."""
    return max(stock - qty, 0)
''',
}
BUGS = ["apply_discount", "paginate", "can_ship"]
CORRECT = ["subtotal", "item_count", "reorder_needed", "reserve"]


def bugs_fixture(scale=1):
    task = ("Review shop/cart.py and shop/stock.py against their docstrings. List each function that has a bug, one "
            "per line, as: file | function | what is wrong. Don't list functions that are correct.")
    return dict(BUGGY), task, {"bugs": BUGS, "correct": CORRECT}


CLEARED = re.compile(r"\b(is|are|looks|seems) (already )?correct\b|\bno (bug|issue|problem)\b|\bcorrect\.?\s*$", re.I)


def score_bugs(answer, truth):
    # A row that names a function only to say it's fine isn't a finding (models do this despite being asked not to).
    rows = [r for r in answer.splitlines() if r.strip() and not CLEARED.search(r)]
    text = "\n".join(rows)
    found = [b for b in truth["bugs"] if re.search(rf"\b{b}\b", text)]
    wrong = [c for c in truth["correct"] if re.search(rf"\b{c}\b", text)]
    return max(len(found) - len(wrong), 0) / len(truth["bugs"]), {"found": found, "false_alarms": wrong}


ARCH = {  # module: modules it really imports
    "main": ["api", "config", "db"],
    "api": ["auth", "db", "models", "utils"],
    "auth": ["config", "db"],
    "db": ["config"],
    "models": [],
    "utils": [],
    "worker": ["db", "models", "utils"],
    "config": [],
}


def arch_fixture(scale=1):
    files = {}
    for mod, deps in ARCH.items():
        body = [f'"""The {mod} module."""', ""]
        body += [f"from app import {d}" for d in deps] + [""]
        if mod == "models":
            body += ["# auth and db code used to live here; it moved out in 2025", ""]
        if mod == "utils":
            body += ['HELP = "run `import db` in a shell to inspect the database"', ""]
        for k in range(3):
            body += [f"def {mod}_step_{k}(x):", f"    return x + {k}", ""]
        files[f"app/{mod}.py"] = "\n".join(body)
    task = ("These are the modules of the app package. For each module, list the other app modules it imports. "
            "One line per module, as: module: dep, dep (write none if it imports no app modules). Only count real "
            "import statements, not comments or strings.")
    return files, task, ARCH


def score_arch(answer, truth):
    got = set()
    for line in answer.splitlines():
        m = re.match(r"[\W_]*(?:[\w.]*/)?(\w+)(?:\.py)?\W*:\s*(.*)", line)  # main: / app/main.py: / **main**:
        if m and m.group(1) in truth:
            got |= {(m.group(1), d) for d in re.findall(r"\w+", m.group(2)) if d in truth and d != m.group(1)}
    want = {(m, d) for m, deps in truth.items() for d in deps}
    if not got:
        return 0.0, {"precision": 0, "recall": 0}
    precision, recall = len(got & want) / len(got), len(got & want) / len(want)
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0
    return f1, {"precision": round(precision, 2), "recall": round(recall, 2)}


def tests_fixture(scale=1):
    rng = random.Random(11)
    out = ["============================= test session starts =============================",
           "platform linux -- Python 3.12.4, pytest-8.3.2", "collected 214 items", ""]
    names = [f"tests/test_{m}.py::test_{m}_{w}_{k}" for m in ("orders", "cart", "auth", "payments", "stock")
             for w in ("create", "update", "list", "edge") for k in range(8 * scale)]
    rng.shuffle(names)
    for name in names:
        out.append(f"{name} PASSED")
    out[len(out) // 3] = "tests/test_payments.py::test_refund_rounding FAILED"
    out[len(out) // 2] = "tests/test_auth.py::test_login_lockout FAILED"
    out[2 * len(out) // 3] = "tests/test_stock.py::test_bulk_import SKIPPED (needs S3)"
    out += ["", "=================================== FAILURES ===================================",
            "_________________________ test_refund_rounding _________________________", "",
            "    def test_refund_rounding():", "        order = make_order(total=30.03)",
            ">       assert refund(order, parts=3) == 10.01", "E       assert 10.0 == 10.01",
            "E        +  where 10.0 = refund(<Order total=30.03>, parts=3)", "",
            "tests/test_payments.py:88: AssertionError", "",
            "    def refund(order, parts):", "        share = order.total / parts",
            ">       return math.floor(share * 10) / 10", "",
            "src/payments.py:41: AssertionError",
            "_________________________ test_login_lockout _________________________", "",
            "    def test_login_lockout():", "        for _ in range(5):", "            login('ann', 'wrong')",
            ">       assert is_locked('ann')", "", "tests/test_auth.py:132: ", "",
            "    def is_locked(user):", "        record = ATTEMPTS.get(user, {})",
            ">       return record['attempts'] >= MAX_ATTEMPTS", "E       KeyError: 'attempts'", "",
            "src/auth.py:57: KeyError",
            "=========================== short test summary info ===========================",
            "FAILED tests/test_payments.py::test_refund_rounding - assert 10.0 == 10.01",
            "FAILED tests/test_auth.py::test_login_lockout - KeyError: 'attempts'",
            "============ 2 failed, 211 passed, 1 skipped, 3 warnings in 41.07s ============"]
    task = ("pytest.txt is the output of a test run. Which tests failed? For each, give the test name, the root "
            "cause in one sentence, and the file:line in the source code (not the test file) where it goes wrong.")
    truth = {"test_refund_rounding": "src/payments.py:41", "test_login_lockout": "src/auth.py:57"}
    return {"pytest.txt": "\n".join(out) + "\n"}, task, truth


def score_tests(answer, truth):
    detail = {name: {"named": name in answer, "location": where in answer.replace("\\", "/")}
              for name, where in truth.items()}
    return sum(d["named"] + d["location"] for d in detail.values()) / (2 * len(truth)), detail


FACTS = [
    ("What is the retry limit for failed deliveries?", r"\b7\b|seven", "The retry limit for failed deliveries is 7."),
    ("Which team owns the service?", r"kestrel", "The service is owned by team Kestrel."),
    ("How long is order data kept?", r"45 days|forty-five", "Order data is kept for 45 days and then deleted."),
    ("What is the queue called?", r"orders-v3", "All new orders go through the queue named orders-v3."),
    ("What is the launch date?", r"14 march|march 14", "Launch is planned for 14 March 2027."),
]


def doc_fixture(scale=1):
    rng = random.Random(3)
    subjects = ["The delivery service", "The scheduler", "Each worker", "The API layer", "The billing hook",
                "Our monitoring", "The order store", "The retry loop"]
    verbs = ["handles", "records", "batches", "validates", "forwards", "logs", "caches", "retries"]
    objects = ["incoming orders", "status updates", "courier events", "refund requests", "address changes",
               "failed webhooks", "nightly reports", "stock levels"]
    tails = ["without blocking the caller.", "in the order they arrive.", "once per minute.", "under normal load.",
             "and reports any failure.", "using the shared client.", "behind a feature flag.", "for each region."]
    paras = []
    for _ in range(70 * scale):
        paras.append(" ".join(f"{rng.choice(subjects)} {rng.choice(verbs)} {rng.choice(objects)} {rng.choice(tails)}"
                              for _ in range(rng.randint(3, 5))))
    paras.insert(5, "In the first draft the retry limit was 5 and order data was kept for 90 days; both changed.")
    for k, (_, _, fact) in enumerate(FACTS):
        paras.insert(12 + k * (len(paras) - 15) // len(FACTS), fact)
    text = "# Delivery service design\n\n" + "\n\n".join(paras) + "\n"
    task = ("Answer from design.md only, one numbered line each:\n"
            + "\n".join(f"{i + 1}. {q}" for i, (q, _, _) in enumerate(FACTS)))
    return {"design.md": text}, task, [p for _, p, _ in FACTS]


def score_doc(answer, truth):
    # Each numbered item runs until the next one, so answers on the line under a repeated question still count.
    parts = re.split(r"^\W*(\d)[.)]", answer, flags=re.M)
    items = {int(parts[i]): parts[i + 1] for i in range(1, len(parts) - 1, 2)}
    hits = [bool(re.search(p, items.get(i + 1, ""), re.I)) for i, p in enumerate(truth)]
    return sum(hits) / len(truth), {"correct": hits}


TASKS = {
    "log": ("Find errors in a 380-line log", log_fixture, score_log),
    "bugs": ("Spot 3 seeded bugs in 2 files", bugs_fixture, score_bugs),
    "arch": ("Map imports across 8 modules", arch_fixture, score_arch),
    "tests": ("Explain 2 failures in pytest output", tests_fixture, score_tests),
    "doc": ("Pull 5 facts from a long design doc", doc_fixture, score_doc),
}


def write(files, root):
    for rel, text in files.items():
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


# --- GPU sampling --------------------------------------------------------------------

class Sampler:
    """Peak VRAM use and mean load while a task runs. Local GPU only; remote runs read /health instead."""

    def __init__(self, remote):
        self.remote, self.samples, self.stop = remote, [], threading.Event()

    def __enter__(self):
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def run(self):
        from .mcp_server import request
        while not self.stop.is_set():
            g = (request("/health", timeout=5)[1] or {}).get("gpu") if self.remote else gpu.probe()
            if isinstance(g, dict) and g.get("total"):
                self.samples.append((g["used"], g["util"]))
            self.stop.wait(2 if self.remote else 0.5)

    def __exit__(self, *a):
        self.stop.set()
        self.thread.join(timeout=6)

    def summary(self):
        if not self.samples:
            return {}
        return {"vram_peak_mib": max(u for u, _ in self.samples),
                "gpu_util_mean": round(statistics.mean(x for _, x in self.samples))}


# --- running -------------------------------------------------------------------------

def run_task(key, scale=1):
    from .mcp_server import run_local_task
    title, fixture, scorer = TASKS[key]
    files, task, truth = fixture(scale)
    with tempfile.TemporaryDirectory(prefix="homerig-bench-") as root:
        write(files, root)
        remote = bool((CONFIG.get("remote") or {}).get("url"))
        with Sampler(remote) as s:
            r = run_local_task({"task": task, "paths": list(files), "max_tokens": 1200}, Path(root))
    row = {"task": key, "title": title, "status": r["status"], "model": r.get("model"), "seconds": r.get("seconds"),
           "ttft": r.get("ttft"), "prompt_tokens": r.get("prompt_tokens"), "completion_tokens": r.get("completion_tokens"),
           "input_chars": sum(len(t) for t in files.values()), "notes": r.get("notes", []), **s.summary(),
           "answer": r.get("answer")}
    if r["status"] in ("ok", "partial"):
        row["score"], row["detail"] = scorer(r["answer"], truth)
        row["score"] = round(row["score"], 2)
        if row["completion_tokens"] and row["seconds"]:
            gen = row["seconds"] - (row["ttft"] or 0)
            row["tok_s"] = round(row["completion_tokens"] / gen, 1) if gen > 0 else None
    else:
        row["reason"] = r.get("answer")
    return row, r


def machine():
    from .mcp_server import request
    code, h = request("/health", timeout=8)
    g = (h or {}).get("gpu") if code == 200 else None
    return {"homerig": __version__, "when": time.strftime("%Y-%m-%dT%H:%M:%S"), "os": platform.platform(),
            "gpu": g and g.get("name"), "vram_mib": g and g.get("total"), "policy": code == 200 and h.get("policy"),
            "state_at_start": code == 200 and h.get("state"), "route": code == 200 and h.get("route"),
            "main_model": CONFIG["orchestrator"]["model"], "light_model": CONFIG["orchestrator_light"]["model"],
            "remote": bool((CONFIG.get("remote") or {}).get("url"))}


def benchmark(tasks=None, repeat=1, scale=1, out=None):
    tasks = tasks or list(TASKS)
    info = machine()
    print(f"homerig benchmark on {info['gpu'] or 'unknown GPU'} ({info['state_at_start'] or 'gateway unreachable'}, "
          f"policy {info['policy']}), {len(tasks)} task(s) x {repeat}\n")
    rows = []
    for _ in range(repeat):
        for key in tasks:
            print(f"  {TASKS[key][0]:<40}", end="", flush=True)
            row, _ = run_task(key, scale)
            rows.append(row)
            if row["status"] in ("ok", "partial"):
                print(f"{row['status']:<8} score {row['score']:.2f}  {row['seconds']:>5.1f}s  "
                      f"{row.get('tok_s') or '?':>5} tok/s  {row['prompt_tokens']} tokens read  "
                      f"{(row['model'] or '?').split('/')[-1]}")
            else:
                print(f"{row['status']}: {(row.get('reason') or '').splitlines()[-1][:90]}")
    done = [r for r in rows if "score" in r]
    if done:
        print(f"\n  {len(done)}/{len(rows)} ran on the GPU, mean score {statistics.mean(r['score'] for r in done):.2f}, "
              f"{sum(r['prompt_tokens'] or 0 for r in done):,} tokens read locally in "
              f"{sum(r['seconds'] or 0 for r in done):.0f}s.")
    out = Path(out) if out else HOME / "bench" / f"{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"machine": info, "results": rows}, indent=2), encoding="utf-8")
    print(f"\n  Saved to {out}. Attach it to a hardware report: https://github.com/deanyo/homerig/issues/new?template=hardware.yml")
    return 0 if done else 1


def demo():
    from .mcp_server import gateway
    url, _ = gateway()
    files, task, truth = log_fixture()
    print("homerig demo: the kind of job Claude Code hands to your GPU.\n")
    print(f"  A 380-line application log with three real problems hidden among {sum(1 for _ in files['app.log'].splitlines())} lines")
    print("  of noise (including a WARN that looks bad and an INFO line that says 'error').")
    print(f"  Sending it to the local model at {url}...\n")
    row, r = run_task("log")
    if row["status"] not in ("ok", "partial"):
        print(r["answer"])
        print("\n  Nothing ran. `homerig status` shows why; `homerig pause`/`resume` and gpu.policy control it.")
        return 1
    print("  " + r["answer"].replace("\n", "\n  ") + "\n")
    print("  Checked against what was planted:")
    for key, d in row["detail"].items():
        t = truth[key]
        marks = f"found {'yes' if d['found'] else 'NO'}, count {t['count']} {'ok' if d['count'] else 'wrong'}, " \
                f"first at line {t['first']} {'ok' if d['first_line'] else 'wrong'}"
        print(f"    {key:<9} {marks}")
    print(f"\n  {row['model'].split('/')[-1]} read {row['prompt_tokens']:,} tokens and answered in {row['seconds']:.1f}s "
          f"(first token after {row['ttft']}s). Score {row['score']:.2f}.")
    print(f"  The log went from this computer to {url} and nowhere else; no cloud service saw it.")
    print("  In Claude Code, the same call costs Claude a short tool call and this answer instead of the whole log.")
    return 0
