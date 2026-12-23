# Working on homerelay (for coding agents)

To install homerelay for a user, follow [SETUP.md](SETUP.md). This file is for changing the code.

## Rules

1. Paid API use is opt-in only (`allow_paid_api`, default `false`). With it off, cloud calls go only through the `claude` and `codex` CLIs on subscription logins: keep `child_env()` stripping `PAID_ENV`, keep `forced_login_method="chatgpt"` for Codex, and never pass `--bare` to `claude` (it switches auth to API keys). Never turn it on for a user who hasn't asked.
2. Anything that can hang (local generation, the CLIs, GPU tools) needs a timeout and a fallback. A busy GPU or a used-up subscription happens all the time, so treat it as a normal case.
3. No personal paths or model choices in shipped defaults. User-specific values belong in the user's `config.json`.
4. Don't claim hardware support you haven't seen. A new GPU backend starts with `tested=False`, and docs/hardware.md says what has and hasn't been tested.

## Map

| Path | What |
|---|---|
| [src/homerelay/engine.py](src/homerelay/engine.py) | Ollama calls with the streaming watchdog, GPU fit checks, the subscription CLIs, the quota bench, and `Engine` (orchestration loop, tools, review) |
| [src/homerelay/gpu.py](src/homerelay/gpu.py) | One probe per GPU vendor; the only place that runs vendor tools |
| [src/homerelay/ui.py](src/homerelay/ui.py) | Interactive chat (prompt_toolkit + rich) |
| [src/homerelay/gateway.py](src/homerelay/gateway.py) | GPU-aware OpenAI-compatible gateway (stdlib `http.server`) |
| [src/homerelay/stats.py](src/homerelay/stats.py) | Background sampler for the status bar |
| [src/homerelay/setup_wizard.py](src/homerelay/setup_wizard.py) | `setup` presets and `doctor` checks |
| [src/homerelay/config.py](src/homerelay/config.py) | Home folder, shipped defaults, merging with the user's config |
| [tests/](tests) | pytest. No network, GPU, Ollama or logins needed; all are faked |
| [docs/](docs) | configuration, gateway, hardware, screenshot generator |

## Commands

```bash
pip install -e ".[dev]"
ruff check .
pytest                          # about 5 s
homerelay doctor --json         # one JSON object: version, GPU reading, every check
homerelay ask --review off "…"  # one turn without the chat UI
homerelay gateway               # then: curl http://127.0.0.1:11435/health
python docs/make_screenshots.py # regenerate the README screenshots after UI changes
```

## Traps

| Trap | What to do |
|---|---|
| `homerelay.config` reads the config at import time | Tests set `HOMERELAY_HOME` in `tests/conftest.py` before importing anything. Keep it that way, and never let tests read the developer's real config. |
| Ollama reports a model as "100% GPU" while Windows has paged part of it to system RAM | `fits()` only trusts a resident model while the card has headroom, and the watchdog catches the crawl. Don't trust `/api/ps` alone. |
| The Ollama tray app keeps its own models path in `%LOCALAPPDATA%\Ollama\db.sqlite` | It overrides `OLLAMA_MODELS`, and Ollama doesn't follow junctions. Change it in the app's settings. |
| Starting `ollama app.exe` as a child of another process | Its server never starts. Launch it through `explorer.exe` (see `start_ollama()` in ui.py). |
| `pythonw` (hidden autostart) has `sys.stdout = None` | Guard anything that touches stdout, as `cli.main` does. |
| Git Bash rewrites `/c` in arguments into a path | Run `claude mcp add … -- cmd /c npx …` from PowerShell. |
| houtini-lm assumes a 100k-token context | The gateway's `/v1/models` reports the real one. Keep it there when changing the model list. |
| Nested same-type quotes in f-strings | Only valid on Python 3.12+. We support 3.10, and CI tests it. |
| CI cancels a run when a newer commit lands on the same branch | A cancelled run isn't a failure. Check the run for the latest commit. |

## Definition of done

- `ruff check .` and `pytest` pass. CI runs them on Windows and Linux with Python 3.10 and 3.13, and on macOS with 3.13.
- Behaviour changes have a test. GPU backends are tested against the tool's real output, saved in the test.
- Hardware-dependent changes say what they were tested on, in the PR and in docs/hardware.md if support changes.
- UI changes: regenerate the screenshots.
- Docs are plain prose: no em dashes, no bold-label bullet lists, no slogans.
- Commit subject: short and imperative, no trailing period, under 72 characters. The body says why first, in a few sentences.
