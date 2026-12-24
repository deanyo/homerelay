import json

import pytest

from homerig import config, setup_wizard


@pytest.mark.parametrize("vram,ram,orch,thinker", [
    (16, 32, "qwen3:14b", "qwen3:30b-a3b"),
    (16, 16, "qwen3:14b", None),        # thinker needs system RAM for its experts
    (12, 64, "qwen3:8b", None),
    (0, 16, "qwen3:4b", None),          # no NVIDIA GPU
])
def test_standard_preset_by_hardware(vram, ram, orch, thinker):
    picks = setup_wizard.choose("standard", vram, ram)
    assert picks["orchestrator"]["model"] == orch
    assert picks["thinker"]["model"] == thinker


def test_uncensored_preset_uses_abliterated_models():
    picks = setup_wizard.choose("uncensored", 16, 32)
    assert all("abliterated" in picks[t]["model"] for t in ("orchestrator", "orchestrator_light", "thinker"))


def test_vram_estimates_follow_model_size():
    picks = setup_wizard.choose("standard", 12, 16)
    assert picks["orchestrator"]["vram_mib"] == setup_wizard.VRAM_MIB["8b"]
    assert picks["orchestrator_light"]["vram_mib"] == setup_wizard.VRAM_MIB["4b"]


def test_merge_is_deep():
    base = {"a": {"x": 1, "y": 2}, "b": 1}
    assert config.merge(base, {"a": {"y": 3}, "c": 4}) == {"a": {"x": 1, "y": 3}, "b": 1, "c": 4}


def test_save_user_merges_into_user_config(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "USER_CONFIG", tmp_path / "config.json")
    config.save_user({"orchestrator": {"model": "hf.co/user/repo:Q4_K_M"}})
    config.save_user({"reviewer": "codex"})
    saved = json.loads((tmp_path / "config.json").read_text())
    assert saved == {"orchestrator": {"model": "hf.co/user/repo:Q4_K_M"}, "reviewer": "codex"}
    merged = config.load()
    assert merged["orchestrator"]["model"] == "hf.co/user/repo:Q4_K_M"
    assert merged["orchestrator"]["num_ctx"] == config.defaults()["orchestrator"]["num_ctx"]


def test_shipped_defaults_have_no_personal_values():
    text = json.dumps(config.defaults()).lower()
    for token in ("users/", "onedrive", "abliterated", "deanr"):
        assert token not in text


def test_16gb_cards_get_a_32k_window_for_the_14b():
    big = setup_wizard.choose("standard", 16, 32)["orchestrator"]
    assert big["num_ctx"] == 32768 and big["vram_mib"] >= 13000
    assert "num_ctx" not in setup_wizard.choose("standard", 12, 32)["orchestrator"]  # 8B keeps the default


def test_doctor_checks_the_gateway_models(monkeypatch):
    cfg = config.load()
    cfg["gateway"] = {**cfg["gateway"], "models": {"orchestrator": "qwen3:14b-work"}}
    monkeypatch.setattr(setup_wizard.config, "load", lambda: cfg)
    monkeypatch.setattr(setup_wizard, "ollama_up", lambda: True)
    monkeypatch.setattr(setup_wizard, "installed", lambda m: m != "qwen3:14b-work")
    rows = []
    for row in setup_wizard.checks():
        if row[1] == "gpu":  # stop before the checks that run real CLIs
            break
        rows.append(row)
    assert ("fail", "gateway orchestrator", "qwen3:14b-work missing: ollama pull qwen3:14b-work") in rows
