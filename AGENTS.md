# Working on homerig (for coding agents)

To install homerig for a user, follow [SETUP.md](SETUP.md). This file is for changing the code.

## Rules

1. Paid API use is opt-in only (`allow_paid_api`, default `false`). With it off, cloud calls go only through the `claude` and `codex` CLIs on subscription logins: keep `child_env()` stripping `PAID_ENV`, keep `forced_login_method="chatgpt"` for Codex, and never pass `--bare` to `claude` (it switches auth to API keys). Never turn it on for a user who hasn't asked.
2. Anything that can hang (local generation, the CLIs, GPU tools) needs a timeout and a fallback. A busy GPU or a used-up subscription happens all the time, so treat it as a normal case.
3. No personal paths or model choices in shipped defaults. User-specific values belong in the user's `config.json`.
4. Don't claim hardware support you haven't seen. A new GPU backend starts with `tested=False`, and docs/hardware.md says what has and hasn't been tested.

## Scope

homerig lets a coding agent use the GPU in a gaming PC and gets off that GPU when a game starts. Changes that make that more reliable, more honest or easier to set up are welcome. These aren't, even if they work: other inference backends, a web or desktop UI, new chat features, model downloads beyond `homerig setup`, telemetry that leaves the machine, and file editing by the local model. If a change isn't clearly inside the scope, open an issue first.

## Map

| Path | What |
|---|---|
| [src/homerig/engine.py](src/homerig/engine.py) | Ollama calls with the streaming watchdog, GPU fit checks, the subscription CLIs, the quota bench, and `Engine` (orchestration loop, tools, review) |
| [src/homerig/gpu.py](src/homerig/gpu.py) | One probe per GPU vendor; the only place that runs vendor tools |
| [src/homerig/arbiter.py](src/homerig/arbiter.py) | Who gets the GPU: game detection, `gpu.policy`, pause/resume, the verdict every request goes through |
| [src/homerig/mcp_server.py](src/homerig/mcp_server.py) | `homerig mcp`: the `local_task` and `gpu_status` tools for Claude Code, a client of the gateway |
| [src/homerig/files.py](src/homerig/files.py) | Read-only file access confined to one folder, and the token estimate |
| [src/homerig/remote.py](src/homerig/remote.py) | `share`, `connect`, `status`, `pause`, `resume`, autostart and the firewall rule |
| [src/homerig/bench.py](src/homerig/bench.py) | `homerig demo` and `homerig benchmark`: fixtures with planted answers and their scorers |
| [bench/](bench) | The Claude Code comparison, semantic workloads, context probe and timeline recorder; results and how to run them in bench/README.md |
| [src/homerig/ui.py](src/homerig/ui.py) | Interactive chat (prompt_toolkit + rich) |
| [src/homerig/gateway.py](src/homerig/gateway.py) | GPU-aware OpenAI-compatible gateway (stdlib `http.server`) |
| [src/homerig/stats.py](src/homerig/stats.py) | Background sampler for the status bar |
| [src/homerig/setup_wizard.py](src/homerig/setup_wizard.py) | `setup` presets and `doctor` checks |
| [src/homerig/config.py](src/homerig/config.py) | Home folder, shipped defaults, merging with the user's config |
| [tests/](tests) | pytest. No network, GPU, Ollama or logins needed; all are faked |
| [docs/](docs) | configuration, gateway, hardware, screenshot generator |

## Commands

```bash
pip install -e ".[dev]"
ruff check .
pytest                          # about 10 s
homerig status                # will the GPU take work right now, and why not
homerig doctor --json         # one JSON object: version, GPU reading, every check
homerig ask --review off "…"  # one turn without the chat UI
homerig gateway               # then: curl http://127.0.0.1:11435/health
homerig benchmark             # planted-answer tasks through the real local_task path
python docs/make_screenshots.py # regenerate the README screenshots after UI changes
```

## Traps

| Trap | What to do |
|---|---|
| `homerig.config` reads the config at import time | Tests set `HOMERIG_HOME` in `tests/conftest.py` before importing anything. Keep it that way, and never let tests read the developer's real config. |
| Ollama reports a model as "100% GPU" while Windows has paged part of it to system RAM | `fits()` only trusts a resident model while the card has headroom, and the watchdog catches the crawl. Don't trust `/api/ps` alone. |
| The Ollama tray app keeps its own models path in `%LOCALAPPDATA%\Ollama\db.sqlite` | It overrides `OLLAMA_MODELS`, and Ollama doesn't follow junctions. Change it in the app's settings. |
| Starting `ollama app.exe` as a child of another process | Its server never starts. Launch it through `explorer.exe` (see `start_ollama()` in ui.py). |
| `pythonw` (hidden autostart) has `sys.stdout = None` | Guard anything that touches stdout, as `cli.main` does. |
| Git Bash rewrites `/c` in arguments into a path | Run `claude mcp add … -- cmd /c npx …` from PowerShell. |
| houtini-lm assumes a 100k-token context | The gateway's `/v1/models` reports the real one. Keep it there when changing the model list. |
| Nested same-type quotes in f-strings | Only valid on Python 3.12+. We support 3.10, and CI tests it. |
| Matching processes by command line | `remote.is_gateway()` matches the arguments `homerig gateway` exactly. A looser match once killed the shell that ran `homerig share`. |
| Characters per token | Logs run at 1.6 characters per token and prose at 4.8, and Ollama silently drops whatever doesn't fit. Use `files.estimate_tokens()`, never a fixed ratio. |
| GPU load while an Ollama model is loaded | It's probably Ollama serving someone. `arbiter.assess()` only counts load as foreign when no model is loaded; keep it that way or the gateway unloads the chat's model mid-answer. |
| Tests and real processes | `tests/conftest.py` stubs the game scan. A test that scans for real will fail on a machine with a game open. |
| CI cancels a run when a newer commit lands on the same branch | A cancelled run isn't a failure. Check the run for the latest commit. |

## Before you open a pull request

- Stay inside the scope above, and change only what the task needs: no drive-by refactors, renames or reformatting.
- No new dependencies without an issue agreeing to them.
- Run `ruff check .` and `pytest`, and the real command your change affects (`homerig doctor --json`, `homerig benchmark`, `homerig status`). Paste what it printed into the PR.
- Fill in the PR template truthfully, including what you didn't test. A person has to read and run the change before it's sent.

## Definition of done

- `ruff check .` and `pytest` pass. CI runs them on Windows and Linux with Python 3.10 and 3.13, and on macOS with 3.13.
- Behaviour changes have a test. GPU backends are tested against the tool's real output, saved in the test.
- Hardware-dependent changes say what they were tested on, in the PR and in docs/hardware.md if support changes.
- UI changes: regenerate the screenshots.
- Docs are plain prose: no em dashes, no bold-label bullet lists, no slogans.
- Commit subject: short and imperative, no trailing period, under 72 characters. The body says why first, in a few sentences.
