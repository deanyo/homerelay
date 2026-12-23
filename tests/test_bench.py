"""The benchmark's fixtures and scorers: a perfect answer scores 1, a lazy or wrong one doesn't."""

import pytest

from homerig import bench


def perfect(key):
    files, task, truth = bench.TASKS[key][1]()
    if key == "log":
        return "\n".join(f"{k} | {t['count']} | {t['first']}" for k, t in truth.items())
    if key == "bugs":
        return "\n".join(f"shop/x.py | {b} | wrong" for b in truth["bugs"])
    if key == "arch":
        return "\n".join(f"{m}: {', '.join(d) or 'none'}" for m, d in truth.items())
    if key == "tests":
        return "\n".join(f"{n}: rounding, at {w}" for n, w in truth.items())
    return "1. 7\n2. Kestrel\n3. 45 days\n4. orders-v3\n5. 14 March 2027"


@pytest.mark.parametrize("key", list(bench.TASKS))
def test_perfect_answer_scores_full_marks(key):
    _, _, truth = bench.TASKS[key][1]()
    assert bench.TASKS[key][2](perfect(key), truth)[0] == 1


@pytest.mark.parametrize("key", list(bench.TASKS))
def test_empty_answer_scores_zero(key):
    _, _, truth = bench.TASKS[key][1]()
    assert bench.TASKS[key][2]("I could not find anything.", truth)[0] == 0


def test_fixtures_are_reproducible_and_fit_a_small_context():
    for key, (_, fixture, _) in bench.TASKS.items():
        a, b = fixture(), fixture()
        assert a[0] == b[0], key
        assert sum(len(t) for t in a[0].values()) < 30_000, key  # an 8B model's 12k context, with room to answer


def test_log_distractors_are_not_counted():
    _, _, truth = bench.log_fixture()
    answer = perfect("log") + "\nslow query | 40 | 12"
    assert bench.score_log(answer, truth)[0] == 1


def test_flagging_correct_functions_costs_points():
    _, _, truth = bench.bugs_fixture()
    assert bench.score_bugs(perfect("bugs") + "\nshop/cart.py | subtotal | wrong", truth)[0] < 1


def test_bench_runs_through_the_local_task_path(monkeypatch):
    from homerig import mcp_server
    _, _, truth = bench.log_fixture()
    monkeypatch.setattr(mcp_server, "run_local_task", lambda args, root: {
        "status": "ok", "answer": perfect("log"), "notes": [], "model": "qwen3:8b", "seconds": 3.0, "ttft": 0.5,
        "prompt_tokens": 7000, "completion_tokens": 50, "files": 1})
    monkeypatch.setattr(bench.gpu, "probe", lambda: None)
    row, _ = bench.run_task("log")
    assert row["score"] == 1 and row["tok_s"] == 20.0


# Answer shapes a real qwen3 8B produced, which the first scorers misread.

def test_arch_accepts_paths_and_none_in_brackets():
    answer = ("app/main.py: api, config, db\napp/api.py: auth, db, models, utils\napp/auth.py: config, db\n"
              "app/db.py: config\napp/models.py: (none)\napp/utils.py: (none)\n"
              "app/worker.py: db, models, utils\napp/config.py: (none)")
    assert bench.score_arch(answer, bench.ARCH)[0] == 1


def test_doc_accepts_answers_under_repeated_questions():
    _, _, truth = bench.doc_fixture()
    answer = ("1. What is the retry limit for failed deliveries?\n   7\n\n2. Which team owns the service?\n   team Kestrel\n\n"
              "3. How long is order data kept?\n   45 days\n\n4. What is the queue called?\n   orders-v3\n\n"
              "5. What is the launch date?\n   14 March 2027")
    assert bench.score_doc(answer, truth)[0] == 1


def test_bugs_ignores_rows_that_clear_a_function():
    _, _, truth = bench.bugs_fixture()
    answer = ("shop/cart.py | apply_discount | should divide percent by 100\n"
              "shop/stock.py | reserve | returns max(stock - qty, 0), which it already does, so this function is correct.\n"
              "shop/stock.py | can_ship | should be >=\n"
              "shop/stock.py | reorder_needed | The function returns True if stock <= threshold, which is correct.")
    score, detail = bench.score_bugs(answer, truth)
    assert detail["false_alarms"] == [] and round(score, 2) == 0.67
