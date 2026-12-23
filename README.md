<h1 align="center"><img src="docs/logo.svg" alt="" width="56" valign="middle"> homerig</h1>

<div align="center">

Use the GPU in your gaming PC from Claude Code or its own chat. A local model does the work and hands harder jobs to Claude Code or Codex on your existing subscriptions.

[![CI](https://github.com/deanyo/homerig/actions/workflows/ci.yml/badge.svg)](https://github.com/deanyo/homerig/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6b7280)](#hardware)

<img src="docs/chat.svg" alt="A homerig chat session" width="100%">

</div>

## Install

Paste this into Claude Code, Codex or Cursor and let it do the rest:

> Set up homerig for me by following https://github.com/deanyo/homerig/blob/main/SETUP.md

Or install it yourself. You need [Ollama](https://ollama.com) and Python 3.10 or newer.

```bash
pip install git+https://github.com/deanyo/homerig
homerig setup      # picks models for your GPU and RAM and downloads them
homerig            # starts the chat
```

[Claude Code](https://claude.com/claude-code) and the [Codex CLI](https://github.com/openai/codex) are optional. Without them, homerig runs entirely on your machine. `homerig doctor` checks the whole setup.

## What it does

### Local first

A model running in Ollama answers most turns. When it needs help, it can call a bigger local model for hard reasoning, or hand a job that needs to read your code to a cloud worker. In the session above, Claude Sonnet reads the code and the local model writes the answer.

### Your subscriptions, not API keys

Cloud work goes through the `claude` and `codex` command-line tools you're already logged into. homerig removes `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar variables before running them, and forces Codex to use its ChatGPT login. If you'd rather use API keys, set `allow_paid_api` to `true` and they're passed through instead. If one subscription hits its limit, homerig skips it for an hour and uses the other one. If both run out, it falls back to the local model and tells you.

### Reviews when they matter

The local model can ask Claude Opus or Codex to check a draft before you see it. It does this for code and claims about your project, not for small talk, so most turns don't touch your subscription. You can also run `/review` on any answer.

### Built for a gaming GPU

homerig is tuned for the kind of card most people already have, with 8 to 16 GB of memory, where the same GPU is also used for games. Before each turn it checks free GPU memory. With a game running, it switches to a smaller model, or sends the turn to a subscription if nothing fits. It also notices when generation slows to a crawl, which happens when Windows moves model weights out of GPU memory, and moves the turn elsewhere.

You choose what happens when the GPU is busy with `/busy` (or `gpu.when_busy` in the config): `light` uses the smaller model, `cloud` sends the turn to a subscription, `skip` doesn't answer at all, for when you'd rather wait than get a weaker answer, and `main` uses the main model anyway, slowly.

### Uncensored mode

`/uncensored` keeps everything on your machine, with no reviews or cloud workers. `homerig setup --preset uncensored` installs [abliterated](https://huggingface.co/blog/mlabonne/abliteration) models, which have had their refusal behaviour removed.

Slash commands like this only exist in homerig's own chat. When Claude Code uses your GPU through the gateway, Claude is in charge: it reads your prompt, decides what to send to the local model and sees the result. So that route is never fully private, even with uncensored models installed.

<img src="docs/uncensored.svg" alt="Uncensored mode and /stats" width="100%">

### Claude Code offload

`homerig gateway` lets Claude Code send log summaries and big files to your GPU by file path, so it doesn't spend tokens reading them. See [docs/gateway.md](docs/gateway.md).

## Using it

In the chat, Enter sends, Alt+Enter adds a new line, and Tab completes commands and folder names. `/help` lists the commands. The most useful are `/cd` (change the folder workers can read, with `/cd pick` for a folder dialog), `/uncensored`, `/review` and `/stats`. The bar at the bottom shows CPU, RAM, GPU load, GPU memory and which model the next turn will use.

`homerig ask "..."` prints a single answer, for use in scripts.

## Models

No model files are included. `homerig setup` picks a set for your hardware:

| GPU memory | standard | uncensored |
|---|---|---|
| 16 GB or more | qwen3:14b, falling back to qwen3:8b | huihui_ai/qwen3-abliterated:14b, falling back to :8b |
| 10 to 15 GB | qwen3:8b, falling back to qwen3:4b | huihui_ai/qwen3-abliterated:8b, falling back to :4b |
| under 10 GB, or no GPU | qwen3:4b, falling back to qwen3:1.7b | huihui_ai/qwen3-abliterated:4b, falling back to :1.7b |

With 16 GB of GPU memory and 30 GB of RAM it also adds a larger thinker model. You can use any model Ollama runs, including GGUFs from Hugging Face (`hf.co/<user>/<repo>:<quant>`). Settings are covered in [docs/configuration.md](docs/configuration.md).

## Hardware

You'll want at least an 8 GB graphics card and 16 GB of RAM. A 12 to 16 GB card and 32 GB of RAM is the sweet spot. On an RTX 4080 Super the 14B model writes about 73 tokens a second, and the 8B manages about 39 with a game running at the same time. Without a GPU it still works, slowly. Local models handle summaries, drafts and everyday questions well; for hard reasoning they're well behind the cloud models, which is what the cloud workers are for.

Only NVIDIA cards have been tested so far. AMD support is written but needs someone with an AMD card to try it, and Intel Arc and Apple Silicon need GPU readings added. If you have one of those, a [hardware report](https://github.com/deanyo/homerig/issues/new?template=hardware.yml) is the most useful thing you can send. [docs/hardware.md](docs/hardware.md) has the full specs, measurements and support status.

## How it compares

| | homerig | [Orca](https://github.com/stablyai/orca) | [Aider](https://github.com/Aider-AI/aider) | [Open WebUI](https://github.com/open-webui/open-webui) |
|---|---|---|---|---|
| What it is | Terminal chat run by a local model | Desktop IDE for running coding bots | Terminal pair programmer that edits your code | Self-hosted web chat |
| Who does the work | Local model, calling your Claude Code / Codex when needed | Your Claude Code / Codex | The model you configure | The model you configure |
| Cloud access | Your subscriptions through their CLIs | Your subscriptions through their CLIs | API keys | API keys |
| Edits files | No (cloud workers are read-only) | Yes, opens pull requests | Yes, commits changes | No |
| GPU-aware | Yes | No | No | No |

If you want something to write and commit code for you, Aider or Orca is the better fit. homerig is for asking questions and getting work done mostly locally, using the cloud only for the parts that need it.

## FAQ

**Is using my subscription like this allowed?** homerig runs the same `claude` and `codex` commands you'd type yourself. Check your providers' terms for how you plan to use it.

**Do I need an NVIDIA GPU?** No. Any GPU Ollama supports will run the models. homerig just can't read the memory and load of non-NVIDIA cards yet, so it skips the checks that switch models when a game is running. Without a GPU, small models run on the CPU, slowly.

**Which platforms work?** Windows, macOS and Linux, all tested in CI. Windows gets the most real use. On a Mac with Apple Silicon, the shared memory means a 32 GB or larger Mac can run bigger models than most graphics cards, just more slowly.

**Does anything leave my machine?** Only what goes to Claude or Codex when they're called, which is shown in the chat. Cloud workers can read files in the current folder, so don't point homerig at folders holding secrets. In `/uncensored` mode nothing leaves.

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and [AGENTS.md](AGENTS.md) if you're using an agent to work on the code.

[MIT](LICENSE)
