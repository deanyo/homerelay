<div align="center">

# ✻ homerelay

**Your home GPU does the work. Your Claude and ChatGPT subscriptions do the hard parts.<br>You never pay for an API.**

[![CI](https://github.com/deanyo/homerelay/actions/workflows/ci.yml/badge.svg)](https://github.com/deanyo/homerelay/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6b7280)](#platform-support)
<br>
[![Ollama](https://img.shields.io/badge/runs%20on-Ollama-000000?logo=ollama&logoColor=white)](https://ollama.com)
[![Claude Code](https://img.shields.io/badge/works%20with-Claude%20Code-d97757?logo=anthropic&logoColor=white)](https://claude.com/claude-code)
[![Codex CLI](https://img.shields.io/badge/works%20with-Codex%20CLI-412991?logo=openai&logoColor=white)](https://github.com/openai/codex)
[![Paid APIs: never](https://img.shields.io/badge/paid%20APIs-never-e06c75)](#why)
[![Agent-installable](https://img.shields.io/badge/setup-agent--ready-8b5cf6)](SETUP.md)

<img src="docs/chat.svg" alt="homerelay chat: the local model delegates codebase reading to Claude, Opus reviews, the answer is revised" width="100%">

</div>

homerelay is a terminal chat and a small gateway, built around a local model running in [Ollama](https://ollama.com). The local model plans, drafts and routes. When a job needs to read a codebase, it hands that job to Claude Code or the Codex CLI, logged in to the subscriptions you already pay for. When a mistake would actually cost something, it asks a frontier model to review the draft.

In the screenshot above, a game is holding the GPU, so homerelay drops to the light local model. Claude Sonnet reads the codebase. Opus catches two problems in the draft, and the local model fixes them.

```
you ─► local orchestrator (Ollama)  plans · drafts · routes      free · private
         ├─ think_harder ─► bigger local model                   free · private
         ├─ delegate ─────► Claude Code / Codex CLI, read-only   your subscriptions
         └─ request_review ► Claude Opus / Codex, argues against the draft
                             (a tool call, only when a wrong answer would cost something)
```

## Why

- **Never paid APIs.** homerelay drives the official `claude` and `codex` CLIs on your subscription logins. Before every call it strips `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar variables, and it forces Codex to use its ChatGPT login.
- **Graceful when a subscription runs out.** A provider that hits its limit is benched for a cooldown, and work moves to the other subscription, then to local models. Local answers are labelled as local.
- **GPU-aware, so you can game at the same time.** Before each turn homerelay reads free VRAM. It uses the big local model if it fits, drops to a smaller one if a game is holding the GPU, or hands the turn to a subscription if nothing fits. A streaming watchdog catches the case where Windows silently pages "resident" weights out to system RAM and generation slows to a crawl.
- **Uncensored mode.** `/uncensored` switches to local models only, with no reviews and no cloud fallback. Nothing leaves your machine.
- **Offload grunt work from Claude Code.** `homerelay gateway` is a GPU-aware, OpenAI-compatible front for Ollama. With the [houtini-lm](https://github.com/houtini-ai/houtini-lm) MCP server, Claude Code can hand log summaries and large-file reads to your GPU by **file path**. Claude never spends tokens reading those files, and when the GPU is busy it gets an instant "do it yourself".

## Quick start

### Let your coding agent set it up

Paste this into Claude Code (or Codex, Cursor, …):

> Set up homerelay for me by following https://github.com/deanyo/homerelay/blob/main/SETUP.md

[`SETUP.md`](SETUP.md) is written for agents. It has explicit commands, says where the agent should stop and ask you (for example, to log in), and ends with `homerelay doctor` to check the result.

### Or do it yourself

```bash
pip install git+https://github.com/deanyo/homerelay
homerelay setup              # picks models for your VRAM/RAM and pulls them (add --preset uncensored)
homerelay doctor             # ✓/✗ checklist: Ollama, models, logins, GPU, gateway
homerelay                    # chat
```

<img src="docs/doctor.svg" alt="homerelay doctor output: every check passing" width="80%">

Prerequisites:

- [Ollama](https://ollama.com).
- Optionally, [Claude Code](https://claude.com/claude-code) logged in with a Claude subscription, and/or the [Codex CLI](https://github.com/openai/codex) logged in with ChatGPT.
- An NVIDIA GPU is optional. Without one, GPU-aware routing is off and the local model is always used.

## Using it

| | |
|---|---|
| `homerelay` | Interactive chat. `Enter` sends, `Alt+Enter` adds a new line, `Tab` completes commands and folders. |
| `homerelay ask "…"` | One-shot answer to stdout. Takes `--review`, `--reviewer`, `--cd` and `--local`. |
| `homerelay gateway` | GPU-aware OpenAI-compatible gateway on `127.0.0.1:11435`. |
| `homerelay setup` | Picks and pulls models for this hardware (`--preset standard\|uncensored`). |
| `homerelay doctor` | Checks everything works. |

Chat commands:

- `/cd`: change folder. `/cd` on its own lists recent folders, `/cd 2` jumps to one, `/cd pick` opens a folder picker.
- `/uncensored`: local models only.
- `/review`: review the last answer now. `/review auto|always|off` sets the mode.
- `/reviewer claude|codex|both` and `/worker claude|codex`.
- `/stats`, `/quota`, `/trace`, `/clear`.

The status bar shows live CPU, RAM, GPU, VRAM and temperature, plus which model the next turn will use.

<img src="docs/uncensored.svg" alt="Uncensored mode with /stats: local models only, live GPU and VRAM usage" width="100%">

## Models

homerelay ships no model weights. Models are referenced by name and pulled by Ollama. `homerelay setup` picks a set based on your hardware:

| VRAM | standard | uncensored ([abliterated](https://huggingface.co/blog/mlabonne/abliteration)) |
|---|---|---|
| 16 GB+ | qwen3:14b → qwen3:8b, thinker qwen3:30b-a3b* | huihui_ai/qwen3-abliterated:14b → :8b, thinker huihui_ai/Qwen4-abliterated:35b-a3b* |
| 10–15 GB | qwen3:8b → qwen3:4b | huihui_ai/qwen3-abliterated:8b → :4b |
| < 10 GB / no GPU | qwen3:4b → qwen3:1.7b | huihui_ai/qwen3-abliterated:4b → :1.7b |

\* The thinker is only chosen with 30 GB+ of system RAM. It is a mixture-of-experts model that spills into RAM.

Any Ollama model name works in config, **including GGUFs straight from Hugging Face**: `hf.co/<user>/<repo>:<quant>`.

## Configuration

The shipped defaults live in [`src/homerelay/default_config.json`](src/homerelay/default_config.json). Your overrides go in `config.json` in the homerelay home folder, which also holds logs and state:

| OS | Home folder |
|---|---|
| Windows | `%LOCALAPPDATA%\homerelay` |
| macOS | `~/Library/Application Support/homerelay` |
| Linux | `~/.config/homerelay` |

`HOMERELAY_HOME` overrides the location. A minimal override looks like this:

```json
{
  "orchestrator": {"model": "hf.co/bartowski/Qwen_Qwen3-14B-GGUF:Q4_K_M"},
  "claude": {"review_model": "opus"},
  "default_workdir": "~/code"
}
```

Useful keys:

- `vram_mib` is how much free VRAM a tier needs to be used.
- `gpu.busy_util_pct` and `gpu.keep_alive_busy` control how gently homerelay treats a game.
- `watchdog.min_tps` is the crawl threshold.
- `max_delegations` caps cloud calls per turn.
- `quota_cooldown_min` is how long an exhausted subscription stays benched.

## Claude Code offload (gateway + houtini-lm)

```bash
homerelay gateway   # or start it at login, see SETUP.md
claude mcp add houtini-lm -s user \
  -e HOUTINI_LM_ENDPOINT_URL=http://127.0.0.1:11435 -e HOUTINI_LM_MODEL=homerelay \
  -- npx -y @houtini/lm
```

On Windows, use `-- cmd /c npx -y @houtini/lm`.

- **Routing.** The gateway's virtual model `homerelay` (`relay` also works) picks per request: the big local model if it fits, the light one if a game is running, or an instant `503 … do this task yourself`.
- **Watchdog.** A stall before any output becomes a 503. A stall mid-stream becomes an SSE error chunk, and the client marks the result as truncated.
- **Context.** `/v1/models` advertises the real context size, so the client doesn't overfill prompts.
- **Auth.** Bound to anything other than localhost, the gateway requires a bearer token, stored in `<home>/logs/gateway_token` and passed via `HOUTINI_LM_API_KEY`. Pair it with a firewall rule or a private network such as Tailscale.

To have Claude use it reliably, add a line like this to your project's `CLAUDE.md`:

> For summarising logs or reading large files, use houtini-lm `code_task_files` first.

## Platform support

- **Windows:** primary, used daily. Includes the Ollama tray-app quirks.
- **macOS and Linux:** supported but less exercised.
- **GPU-aware routing:** needs an NVIDIA GPU (`nvidia-smi`). Elsewhere homerelay just uses your local models.

## A note on subscriptions

homerelay drives the official CLIs you're already logged into, the way you would by hand. It's your responsibility to use them within your providers' terms.

## Contributing

PRs welcome. See [CONTRIBUTING.md](CONTRIBUTING.md). Agents working on the code should read [AGENTS.md](AGENTS.md).

## License

[MIT](LICENSE)
