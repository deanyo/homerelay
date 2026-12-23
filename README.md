<div align="center">

# homerelay

[![CI](https://github.com/deanyo/homerelay/actions/workflows/ci.yml/badge.svg)](https://github.com/deanyo/homerelay/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6b7280)](#platforms)
[![Ollama](https://img.shields.io/badge/runs%20on-Ollama-000000?logo=ollama&logoColor=white)](https://ollama.com)

<img src="docs/chat.svg" alt="A homerelay chat session" width="100%">

</div>

homerelay is a terminal chat that runs a local model through [Ollama](https://ollama.com). The local model answers what it can. It passes jobs that need to read a codebase to Claude Code or the Codex CLI, using the subscriptions you're already logged into. homerelay doesn't use API keys.

In the session above, a game is using most of the GPU, so homerelay switches to a smaller local model. Claude Sonnet reads the code, Opus reviews the draft and finds two mistakes, and the local model fixes them.

```
you > local model (Ollama)
        think_harder    bigger local model, for hard reasoning
        delegate        Claude Code or Codex CLI, read-only, on your subscription
        request_review  Claude Opus or Codex checks the draft (only when it matters)
```

## What it does

The local model handles most turns on its own. It has three tools it can call when it needs help: a bigger local model for hard reasoning, a cloud worker that can read files in the current folder, and a reviewer. Review is a tool call, so a quick question gets a quick answer and doesn't use any of your subscription.

Cloud calls go through the official `claude` and `codex` command-line tools. homerelay removes `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar variables before running them, and forces Codex to use its ChatGPT login, so nothing is billed per token. If one subscription hits its usage limit, homerelay stops calling it for an hour and uses the other one. If both are out, it falls back to the local model and says so.

Before each turn it checks how much GPU memory is free. If the main model doesn't fit (because a game is running, say), it uses a smaller one, and if that doesn't fit either it sends the turn to a subscription model. It also watches generation speed, because Windows can quietly move model weights out of GPU memory when another program needs it, and generation then drops to a fraction of a token per second.

`/uncensored` keeps everything on your machine. It turns off reviews and cloud workers, and if the GPU is busy it runs the local model slowly instead of sending the turn elsewhere.

`homerelay gateway` lets Claude Code use your GPU for bulky work. It's covered [below](#claude-code-offload).

## Install

The easiest way is to ask a coding agent to do it. Paste this into Claude Code, Codex or Cursor:

> Set up homerelay for me by following https://github.com/deanyo/homerelay/blob/main/SETUP.md

[SETUP.md](SETUP.md) is written for that. It tells the agent which commands to run, when to stop and ask you something, and how to check the result.

To do it yourself:

```bash
pip install git+https://github.com/deanyo/homerelay
homerelay setup      # chooses models for your GPU and RAM, then downloads them
homerelay doctor     # checks Ollama, models, logins, GPU and gateway
homerelay            # starts the chat
```

You need [Ollama](https://ollama.com). [Claude Code](https://claude.com/claude-code) and the [Codex CLI](https://github.com/openai/codex) are optional; without them homerelay runs fully local. An NVIDIA GPU is also optional. Without one, the GPU checks are skipped and the local model is always used.

<img src="docs/doctor.svg" alt="homerelay doctor output" width="80%">

## Usage

| Command | |
|---|---|
| `homerelay` | Interactive chat. Enter sends, Alt+Enter adds a new line, Tab completes commands and folder names. |
| `homerelay ask "..."` | Prints one answer and exits. Accepts `--review`, `--reviewer`, `--cd` and `--local`. |
| `homerelay gateway` | Runs the gateway on `127.0.0.1:11435`. |
| `homerelay setup` | Chooses and downloads models. Use `--preset uncensored` for abliterated models. |
| `homerelay doctor` | Checks the install. |

In the chat, `/cd` changes the folder that workers can read. On its own it lists recent folders, `/cd 2` picks one, and `/cd pick` opens a folder dialog. `/review` reviews the last answer, and `/review auto`, `always` or `off` sets when reviews happen. `/reviewer` and `/worker` choose between Claude and Codex. `/stats`, `/quota`, `/trace` and `/clear` do what they say, and `/help` lists everything.

The bar at the bottom shows CPU, RAM, GPU load, GPU memory and temperature, and which model the next turn will use.

<img src="docs/uncensored.svg" alt="Uncensored mode and /stats" width="100%">

## Models

No model files are included. `homerelay setup` picks a set based on your hardware and Ollama downloads them:

| GPU memory | standard | uncensored |
|---|---|---|
| 16 GB or more | qwen3:14b, qwen3:8b, thinker qwen3:30b-a3b | huihui_ai/qwen3-abliterated:14b and :8b, thinker huihui_ai/Qwen4-abliterated:35b-a3b |
| 10 to 15 GB | qwen3:8b, qwen3:4b | huihui_ai/qwen3-abliterated:8b and :4b |
| under 10 GB, or no GPU | qwen3:4b, qwen3:1.7b | huihui_ai/qwen3-abliterated:4b and :1.7b |

The first model is the main one and the second is used when the GPU is busy. The thinker model is only chosen if you have at least 30 GB of RAM, since part of it runs from system memory. The uncensored set uses [abliterated](https://huggingface.co/blog/mlabonne/abliteration) models, which have had their refusal behaviour removed.

You can use any model Ollama can run, including GGUF files from Hugging Face written as `hf.co/<user>/<repo>:<quant>`.

## Configuration

Defaults are in [`src/homerelay/default_config.json`](src/homerelay/default_config.json). Put your own settings in a `config.json` in the homerelay folder, which also holds logs:

| OS | Folder |
|---|---|
| Windows | `%LOCALAPPDATA%\homerelay` |
| macOS | `~/Library/Application Support/homerelay` |
| Linux | `~/.config/homerelay` |

Set `HOMERELAY_HOME` to use a different folder. Your file only needs the values you want to change:

```json
{
  "orchestrator": {"model": "hf.co/bartowski/Qwen_Qwen3-14B-GGUF:Q4_K_M"},
  "claude": {"review_model": "opus"},
  "default_workdir": "~/code"
}
```

The settings you're most likely to touch are `vram_mib` (free GPU memory a model needs before it's used), `gpu.busy_util_pct` and `gpu.keep_alive_busy` (how quickly homerelay gives memory back to a game), `watchdog.min_tps` (the speed below which a turn is moved elsewhere), `max_delegations` and `quota_cooldown_min`.

## Claude Code offload

The gateway is an OpenAI-compatible server in front of Ollama. Combined with the [houtini-lm](https://github.com/houtini-ai/houtini-lm) MCP server, it lets Claude Code send log summaries and large files to your local model by file path, so Claude doesn't spend tokens reading them.

```bash
homerelay gateway
claude mcp add houtini-lm -s user \
  -e HOUTINI_LM_ENDPOINT_URL=http://127.0.0.1:11435 -e HOUTINI_LM_MODEL=homerelay \
  -- npx -y @houtini/lm
```

On Windows the last line is `-- cmd /c npx -y @houtini/lm`. SETUP.md explains how to start the gateway at login.

Requests to the model name `homerelay` go to the main local model if it fits in GPU memory and to the smaller one if not. If neither fits, the gateway replies straight away with a 503 telling Claude to do the work itself, which is quicker than waiting for a timeout. If generation stalls partway through, the client gets an error and marks the result as truncated. The gateway also reports the model's real context size, since houtini-lm otherwise assumes 100k tokens.

It listens on localhost by default. If you bind it to another address it requires a token, stored in `logs/gateway_token` and passed with `HOUTINI_LM_API_KEY`. Only do that on a private network.

To get Claude to use it consistently, add something like this to your project's `CLAUDE.md`: "For summarising logs or reading large files, use houtini-lm `code_task_files` first."

## Platforms

Windows is where it's used day to day. macOS and Linux work but have had less use. The GPU checks need an NVIDIA card with `nvidia-smi`; on other hardware homerelay always uses the local model.

## Subscriptions

homerelay runs the same `claude` and `codex` commands you would run yourself. Check that the way you use it fits your providers' terms.

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and [AGENTS.md](AGENTS.md) if you're using an agent to work on the code.

## License

[MIT](LICENSE)
