from prompt_toolkit.completion import CompleteEvent
from prompt_toolkit.document import Document
from prompt_toolkit.formatted_text import to_formatted_text

from homerelay import ui
from homerelay.engine import Engine


class FakeSampler:
    snap = {"cpu": 12.0, "ram_used": 10.0, "ram_total": 32.0, "models": [],
            "gpu": {"name": "GPU", "util": 97, "used": 15000, "total": 16384, "free": 1384, "temp": 80.0, "power": 250.0}}

    def gpu_state(self):
        g = self.snap["gpu"]
        return {"free": g["free"], "util": g["util"], "ours": {}}


def completions(eng, text):
    return [c.text for c in ui.RelayCompleter(eng).get_completions(Document(text), CompleteEvent())]


def test_command_completion(tmp_path):
    eng = Engine(str(tmp_path))
    assert completions(eng, "/re") == ["/review", "/reviewer"]
    assert completions(eng, "/review a") == ["auto", "always"]


def test_cd_completes_folders(tmp_path):
    (tmp_path / "project").mkdir()
    (tmp_path / "file.txt").write_text("x")
    eng = Engine(str(tmp_path))
    found = completions(eng, "/cd pro")
    assert found == ["ject"]
    assert "pick" in completions(eng, "/cd ")


def test_toolbar_shows_stats_and_route(tmp_path):
    eng = Engine(str(tmp_path))
    text = "".join(t[1] for t in to_formatted_text(ui.toolbar(eng, FakeSampler())()))
    assert "cpu 12%" in text and "vram 14.6/16G" in text and "→ cloud" in text


def test_toolbar_uncensored_badge(tmp_path):
    eng = Engine(str(tmp_path))
    eng.local_only = True
    text = "".join(t[1] for t in to_formatted_text(ui.toolbar(eng, FakeSampler())()))
    assert "UNCENSORED" in text and "review" not in text
