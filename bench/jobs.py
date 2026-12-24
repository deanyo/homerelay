"""Job types local models are often said to be good at, each with a strict score. Used by bench/models.py
(extract, codegen) and run on its own for embeddings:

  extract   30 customer emails, some quoting older emails with other order numbers. Pull five fields from each
            into JSON lines. Scored per field.
  codegen   8 small functions from a one-line spec. The model's code runs against hidden tests.
  embed     the 42 bug reports from workloads.py, embedded; a pair counts as found when each report is the
            other's nearest neighbour. Same F1 as the dupes task, so the two are directly comparable.

  python bench/jobs.py embed --models nomic-embed-text qwen3-embedding:0.6b
"""

import argparse
import json
import math
import random
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))
sys.path.insert(0, str(HERE))

import workloads  # noqa: E402

from homerig.config import CONFIG  # noqa: E402

# --- extract ---------------------------------------------------------------------------

PRODUCTS = ["Aero 2 headphones", "TrailPro running shoes", "Nimbus desk lamp", "Orbit smartwatch", "Cedar bookshelf",
            "Kettle One", "Pixel backpack", "Summit tent"]
OPENERS = ["Hi there,", "Hello,", "Dear support team,", "Hey,", "Good morning,", "To whom it may concern,"]
SIGNS = ["Thanks,\n{n}", "Best regards,\n{n}\nSent from my phone", "Cheers, {n}", "{n}\n--\nThis email and any "
         "attachments are confidential.", "Kind regards\n{n}"]
NAMES = ["Priya", "Tom", "Aisha", "Marek", "Sofia", "Daniel", "Hana", "Luis", "Grace", "Omar"]
ISSUES = {
    "damaged": ["arrived with a cracked {part}", "was smashed when I opened the box", "came with a big dent in the {part}"],
    "late": ["still hasn't turned up and it's been {d} days", "was due on Monday and there's no sign of it",
             "shows as 'in transit' for {d} days now"],
    "wrong_item": ["turned out to be a completely different product", "isn't what I ordered, you sent the wrong colour",
                   "was swapped for someone else's order by the look of it"],
    "billing": ["was charged twice on my card", "cost more than the price on the website",
                "shows a charge I never agreed to"],
}
PARTS = ["case", "frame", "lid", "strap", "base", "screen"]


def emails(seed=3, n=30):
    """[(text, truth)] where truth has order_id, product, issue, amount (a number or None) and wants_refund."""
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        order = str(rng.randint(10000, 99999))
        product = rng.choice(PRODUCTS)
        issue = rng.choice(list(ISSUES))
        amount = rng.choice([None, round(rng.uniform(15, 400), 2)])
        refund = rng.random() < 0.5
        name = rng.choice(NAMES)
        what = rng.choice(ISSUES[issue]).format(part=rng.choice(PARTS), d=rng.randint(5, 20))
        ref = rng.choice([f"order #{order}", f"order number {order}", f"my order ({order})", f"order ref {order}"])
        body = [rng.choice(OPENERS), "", f"The {product} from {ref} {what}."]
        if amount is not None:
            body.append(rng.choice([f"I paid £{amount:.2f} for it.", f"It cost me £{amount:.2f}.",
                                    f"That's £{amount:.2f} I've spent."]))
        body.append(rng.choice(["I'd like my money back, please.", "Please refund me.", "I want a full refund."]) if refund
                    else rng.choice(["Can you send a replacement?", "Please just sort it out.", "What can you do?"]))
        body += ["", rng.choice(SIGNS).format(n=name)]
        if rng.random() < 0.4:  # a quoted older email about a different order: a trap for careless extraction
            old = str(rng.randint(10000, 99999))
            body += ["", "> On a previous date, Support wrote:", f"> Your order #{old} has been dispatched. The "
                     f"{rng.choice(PRODUCTS)} should arrive soon.", f"> Total charged: £{rng.uniform(5, 300):.2f}"]
        out.append(("\n".join(body), {"order_id": order, "product": product, "issue": issue, "amount": amount,
                                      "wants_refund": refund}))
    return out


def extract_fixture(scale=1, seed=3):
    es = emails(seed)
    text = "\n\n".join(f"=== EMAIL {i + 1} ===\n{e}" for i, (e, _) in enumerate(es))
    task = ("inbox.txt holds customer emails separated by === EMAIL n === lines. For each email, output one line of "
            "JSON with these keys: email (its number), order_id (the order this email is about, as a string; ignore "
            "orders mentioned only in quoted older emails), product (the product name as written), issue (one of "
            "damaged, late, wrong_item, billing), amount (the price the customer says they paid, as a number, or null "
            "if they don't say), wants_refund (true if they ask for their money back, false otherwise). Output only "
            "the JSON lines.")
    return {"inbox.txt": text}, task, [t for _, t in es]


def score_extract(answer, truth):
    got = {}
    for line in answer.splitlines():
        line = line.strip().strip(",")
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
            got[int(row.get("email"))] = row
        except (ValueError, TypeError):
            continue
    fields = ["order_id", "product", "issue", "amount", "wants_refund"]
    right = {f: 0 for f in fields}
    for i, want in enumerate(truth, start=1):
        row = got.get(i, {})
        right["order_id"] += str(row.get("order_id", "")).lstrip("#") == want["order_id"]
        right["product"] += str(row.get("product", "")).lower().strip() == want["product"].lower()
        right["issue"] += row.get("issue") == want["issue"]
        a = row.get("amount")
        right["amount"] += (a is None and want["amount"] is None) or (
            want["amount"] is not None and isinstance(a, (int, float)) and abs(a - want["amount"]) < 0.01)
        right["wants_refund"] += row.get("wants_refund") is want["wants_refund"]
    total = len(truth) * len(fields)
    return sum(right.values()) / total, {f: f"{n}/{len(truth)}" for f, n in right.items()}


# --- codegen ---------------------------------------------------------------------------

FUNCS = {
    "slugify": ("slugify(text) -> str: lowercase, words joined by single hyphens, only a-z and 0-9 kept, no leading "
                "or trailing hyphens.",
                ["slugify('Hello, World!') == 'hello-world'", "slugify('  A  B--C ') == 'a-b-c'",
                 "slugify('Café 2 Go') == 'caf-2-go'", "slugify('---') == ''"]),
    "parse_duration": ("parse_duration(s) -> int: seconds in a string like '1h30m', '45s', '2h5s', '1h2m3s'. Raise "
                       "ValueError for anything else, including ''.",
                       ["parse_duration('1h30m') == 5400", "parse_duration('45s') == 45", "parse_duration('2h5s') == 7205",
                        "raises(ValueError, parse_duration, '')", "raises(ValueError, parse_duration, '5x')"]),
    "merge_intervals": ("merge_intervals(pairs) -> list: merge overlapping or touching [start, end] pairs; return them "
                        "sorted as lists.",
                        ["merge_intervals([[1,3],[2,6],[8,10]]) == [[1,6],[8,10]]",
                         "merge_intervals([[5,6],[1,2],[2,4]]) == [[1,4],[5,6]]", "merge_intervals([]) == []"]),
    "roman_to_int": ("roman_to_int(s) -> int: value of a valid Roman numeral such as 'XIV' or 'MCMXCIV'.",
                     ["roman_to_int('XIV') == 14", "roman_to_int('MCMXCIV') == 1994", "roman_to_int('III') == 3"]),
    "is_ipv4": ("is_ipv4(s) -> bool: True for a dotted-quad IPv4 address with each part 0-255 and no leading zeros.",
                ["is_ipv4('192.168.1.1')", "not is_ipv4('256.1.1.1')", "not is_ipv4('01.2.3.4')",
                 "not is_ipv4('1.2.3')", "is_ipv4('0.0.0.0')", "not is_ipv4('1.2.3.4 ')"]),
    "wrap": ("wrap(text, width) -> list: split text into lines of at most width characters, breaking only at spaces "
             "and dropping the spaces at breaks; a word longer than width goes on its own line unbroken.",
             ["wrap('the quick brown fox', 10) == ['the quick', 'brown fox']", "wrap('abcdefghij xy', 4) == "
              "['abcdefghij', 'xy']", "wrap('', 5) == []"]),
    "flatten": ("flatten(x) -> list: all non-list items of an arbitrarily nested list, in order.",
                ["flatten([1,[2,[3,[4]]],5]) == [1,2,3,4,5]", "flatten([]) == []", "flatten([[[]],['a']]) == ['a']"]),
    "rle": ("rle(s) -> str: run-length encoding where each run is the count then the character, e.g. 'aaab' -> "
            "'3a1b'.", ["rle('aaab') == '3a1b'", "rle('') == ''", "rle('abc') == '1a1b1c'", "rle('zzzzzzzzzzzz') == '12z'"]),
}


def codegen_fixture(scale=1):
    specs = "\n".join(f"- {spec}" for spec, _ in FUNCS.values())
    task = ("Write these Python functions, using only the standard library. Put all of them in one ```python code "
            "block and output nothing else.\n" + specs)
    return {}, task, {name: tests for name, (_, tests) in FUNCS.items()}


def score_codegen(answer, truth):
    blocks = re.findall(r"```(?:python)?\n(.*?)```", answer, re.S)
    code = "\n\n".join(blocks) if blocks else answer
    passed = {}
    with tempfile.TemporaryDirectory() as d:
        for name, tests in truth.items():
            harness = (code + "\n\ndef raises(e, f, *a):\n    try:\n        f(*a)\n    except e:\n        return True\n"
                       "    return False\n\n" + "\n".join(f"assert {t}, {t!r}" for t in tests) + "\nprint('ok')\n")
            path = Path(d) / f"t_{name}.py"
            path.write_text(harness, encoding="utf-8")
            try:  # model-written code: isolated interpreter, empty working folder, short timeout
                p = subprocess.run([sys.executable, "-I", str(path)], capture_output=True, text=True, timeout=10, cwd=d)
                passed[name] = p.returncode == 0 and "ok" in p.stdout
            except subprocess.TimeoutExpired:
                passed[name] = False
    return sum(passed.values()) / len(passed), {k: v for k, v in passed.items() if not v} or "all passed"


# --- embed -----------------------------------------------------------------------------

def embed(model, texts):
    req = urllib.request.Request(CONFIG["ollama_url"] + "/api/embed", json.dumps({"model": model, "input": texts}).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)["embeddings"]


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def embed_dupes(model, strip_console):
    rs = workloads.reports()
    texts = [t.split("Console output:")[0] if strip_console else t for _, t, _, _ in rs]
    start = time.time()
    vecs = embed(model, texts)
    seconds = time.time() - start
    ids = [rid for rid, _, _, _ in rs]
    nearest = {}
    for i, v in enumerate(vecs):
        sims = [(cosine(v, w), j) for j, w in enumerate(vecs) if j != i]
        nearest[ids[i]] = ids[max(sims)[1]]
    got = {tuple(sorted((a, b))) for a, b in nearest.items() if nearest.get(b) == a}
    _, _, truth = workloads.dupes_fixture()
    want = set(truth["pairs"])
    p = len(got & want) / len(got) if got else 0
    r = len(got & want) / len(want)
    return {"model": model, "strip_console": strip_console, "f1": round(2 * p * r / (p + r), 2) if p + r else 0.0,
            "precision": round(p, 2), "recall": round(r, 2), "seconds": round(seconds, 1)}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("job", choices=["embed"])
    ap.add_argument("--models", nargs="+", required=True)
    args = ap.parse_args()
    rows = []
    for model in args.models:
        for strip in (False, True):
            row = embed_dupes(model, strip)
            rows.append(row)
            print(f"  {model:<28} {'description only' if strip else 'whole report':<17} F1 {row['f1']:.2f}  "
                  f"precision {row['precision']}  recall {row['recall']}  {row['seconds']}s", flush=True)
    out = HERE / "results" / f"embed-{time.strftime('%Y%m%d-%H%M%S')}.json"
    out.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"  Saved to {out}")


if __name__ == "__main__":
    main()
