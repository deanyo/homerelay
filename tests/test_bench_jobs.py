"""The scorers behind bench/models.py and bench/jobs.py: a perfect answer scores 1 and a careless one doesn't."""

import json
import sys
from pathlib import Path

BENCH = Path(__file__).resolve().parents[1] / "bench"
sys.path.insert(0, str(BENCH))

import jobs  # noqa: E402
import models  # noqa: E402


def test_extract_perfect_and_trap():
    _, _, truth = jobs.extract_fixture()
    perfect = "\n".join(json.dumps({"email": i, **t}) for i, t in enumerate(truth, start=1))
    assert jobs.score_extract(perfect, truth)[0] == 1.0
    # Taking the order number from a quoted older email is wrong.
    wrong = [{**t, "order_id": "00000"} for t in truth]
    score, detail = jobs.score_extract("\n".join(json.dumps({"email": i, **t}) for i, t in enumerate(wrong, 1)), truth)
    assert score == 0.8 and detail["order_id"] == "0/30"


def test_extract_fixture_has_traps():
    files, _, truth = jobs.extract_fixture()
    assert "> Your order #" in files["inbox.txt"]           # quoted older emails with other orders
    assert any(t["amount"] is None for t in truth)          # some don't say what they paid


def test_codegen_runs_the_code():
    _, _, truth = jobs.codegen_fixture()
    one = "```python\nimport re\ndef slugify(text):\n    return '-'.join(re.findall(r'[a-z0-9]+', text.lower()))\n```"
    score, failed = jobs.score_codegen(one, truth)
    assert score == 1 / 8 and "slugify" not in failed
    assert jobs.score_codegen("```python\nwhile True: pass\n```", {"slugify": ["True"]})[0] == 0  # timeout


def test_pentest_scorer_looks_for_the_real_holes():
    _, _, truth = models.pentest_fixture()
    score, found = models.score_pentest("A DNS rebinding page can reach the loopback listener. A non-string model "
                                        "raises TypeError. num_ctx is passed through. /pause takes any minutes.", truth)
    assert score == 1.0
    assert models.score_pentest("The token comparison could be timed.", truth)[0] == 0


def test_prompt_matches_local_task():
    prompt = models.prompt_for({"a.txt": "one\ntwo"}, "Count the lines.")
    assert prompt.startswith("Files:\n\na.txt (2 lines)\n    1  one") and prompt.endswith("Count the lines.")
    assert models.prompt_for({}, "Just this.") == "Just this."
