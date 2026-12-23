# Working on homerelay (for coding agents)

To *install* homerelay for a user, follow [SETUP.md](SETUP.md). This file covers changing the code.

## Layout

| Path | What |
|---|---|
| `src/homerelay/engine.py` | Core: Ollama calls with the streaming watchdog, GPU checks (`gpu_state`, `fits`), subscription CLIs (`run_claude`, `run_codex`), the quota bench and fallback, and `Engine` (orchestration loop, tools, review) |
| `src/homerelay/ui.py` | Interactive terminal UI (prompt_toolkit + rich) |
| `src/homerelay/gateway.py` | GPU-aware OpenAI-compatible gateway (stdlib `http.server`) |
| `src/homerelay/stats.py` | Background CPU/RAM/GPU sampler for the status bar |
| `src/homerelay/setup_wizard.py` | `setup` presets and `doctor` checks |
| `src/homerelay/config.py` | Home folder, shipped defaults, and merging with the user config |
| `tests/` | pytest, with no network, GPU or CLIs needed |

## Rules

- **Never introduce paid API usage.** Cloud calls go only through the `claude` / `codex` CLIs on subscription logins.
  - Keep `child_env()` stripping `PAID_ENV`.
  - Keep `forced_login_method="chatgpt"` for Codex.
  - Never pass `--bare` to `claude`: it switches auth to API keys.
- **Fail fast and fall back.** Anything that can hang (local generation, CLIs) needs a timeout and a fallback path. A busy GPU or an exhausted subscription is normal operation, not an error.
- **No personal paths or model choices in shipped defaults.** User-specific values belong in the user's `config.json`.
- Stdlib first. Runtime dependencies are `rich`, `prompt_toolkit` and `psutil`. Think hard before adding another.
- Keep Windows working: it's the primary platform. Guard platform-specific code with `sys.platform`.

## Checks

```bash
pip install -e ".[dev]"
ruff check .
pytest
```

CI runs both on Windows, macOS and Linux with Python 3.10 and 3.13.
