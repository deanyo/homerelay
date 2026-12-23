<h1 align="center"><img src="docs/logo.svg" alt="" width="56" valign="middle"> homerig</h1>

<div align="center">

Your gaming PC's GPU, on call for Claude Code. Off the GPU when you play.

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

### Claude Code can use your GPU

Run `homerig gateway` on the PC with the graphics card and Claude Code gets a tool for sending work to it, such as reading through a long log or a pile of files. It works from a laptop too, over Tailscale or your home network. See [docs/gateway.md](docs/gateway.md).

Whether that saves you anything is still being measured. In our tests so far, Claude usually reads small files itself, and that's the cheaper choice. [bench/README.md](bench/README.md) has the numbers, including the ones that don't flatter homerig.

### It gets out of the way when you game

homerig watches for games, by process name and by install folder (Steam, Epic, Battle.net and so on). When one starts, it stops taking work, stops anything it's in the middle of, and unloads its models so the game gets the memory back. It picks up again 30 seconds after the game closes. `homerig status` tells you what it's doing, and `homerig pause` stops it until you run `homerig resume`.

If you'd rather it kept working at a lower level while you play, set `gpu.policy` to `balanced`, which drops to a smaller model, or `performance`, which only looks at free GPU memory.

### A chat of its own

`homerig` on its own opens a terminal chat. A model in Ollama answers, and for a harder question it can ask a bigger local model, or send a job that needs to read your code to Claude Code or Codex. In the session above, Claude Sonnet reads the code and the local model writes the answer.

The local model can also ask Claude Opus or Codex to check its draft before you see it. It's meant to do that for code and claims about your project and skip it for small talk, so most turns don't use your subscription. `/review` checks any answer on demand.

### It uses your subscriptions

Cloud work goes through the `claude` and `codex` command-line tools you're already logged into. homerig removes `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar variables before running them, and makes Codex use its ChatGPT login, so nothing gets billed to an API account by accident. If you do want to use API keys, set `allow_paid_api` to `true`. When one subscription hits its limit, homerig leaves it alone for an hour and uses the other. If both run out, the local model answers and says so.

### Uncensored mode

`/uncensored` keeps everything on your machine, with no reviews or cloud workers. `homerig setup --preset uncensored` installs [abliterated](https://huggingface.co/blog/mlabonne/abliteration) models, which have had their refusal behaviour removed.

That only applies to homerig's own chat. When Claude Code uses your GPU, Claude reads your prompt and decides what to send, so that route is never fully private, whatever models you have installed.

<img src="docs/uncensored.svg" alt="Uncensored mode and /stats" width="100%">

## Using it

In the chat, Enter sends, Alt+Enter adds a new line, and Tab completes commands and folder names. `/help` lists the commands. The ones you'll use most are `/cd` to change the folder workers can read (`/cd pick` opens a folder dialog), `/uncensored`, `/review` and `/stats`. The bar at the bottom shows CPU, RAM, GPU load, GPU memory and which model the next turn will use.

`homerig ask "..."` prints a single answer, for scripts. `homerig demo` finds the problems in a sample log on your GPU and checks its own answer, which is a quick way to see whether your setup works.

## Models

No model files are included. `homerig setup` picks a set for your hardware:

| GPU memory | standard | uncensored |
|---|---|---|
| 16 GB or more | qwen3:14b, falling back to qwen3:8b | huihui_ai/qwen3-abliterated:14b, falling back to :8b |
| 10 to 15 GB | qwen3:8b, falling back to qwen3:4b | huihui_ai/qwen3-abliterated:8b, falling back to :4b |
| under 10 GB, or no GPU | qwen3:4b, falling back to qwen3:1.7b | huihui_ai/qwen3-abliterated:4b, falling back to :1.7b |

With 16 GB of GPU memory and 30 GB of RAM it also adds a larger thinker model. You can use any model Ollama runs, including GGUFs from Hugging Face (`hf.co/<user>/<repo>:<quant>`). Settings are covered in [docs/configuration.md](docs/configuration.md).

## Hardware

You'll want at least an 8 GB graphics card and 16 GB of RAM. A 12 to 16 GB card and 32 GB of RAM is the sweet spot. On an RTX 4080 Super the 14B model writes 55 to 68 tokens a second, and the 8B manages 45 to 50 with World of Warcraft running at the same time. Without a GPU it still works, slowly. Local models are fine for summaries, drafts and everyday questions. For hard reasoning they're a long way behind the cloud models, which is why the chat can hand work to them.

Only NVIDIA cards have been tested so far. AMD support is written but needs someone with an AMD card to try it, and Intel Arc and Apple Silicon need GPU readings added. If you have one of those, a [hardware report](https://github.com/deanyo/homerig/issues/new?template=hardware.yml) is the most useful thing you can send. [docs/hardware.md](docs/hardware.md) has the full specs, measurements and support status.

## How it compares

| | homerig | [houtini-lm](https://github.com/houtini-ai/lm) | [Ollama's Claude Code setup](https://docs.ollama.com/integrations/claude-code) | [Aider](https://github.com/Aider-AI/aider) |
|---|---|---|---|---|
| What it is | A GPU gateway and MCP tool for Claude Code, plus a terminal chat | An MCP tool that sends tasks from Claude Code to another model | Claude Code running on a local model instead of Claude | A terminal pair programmer that edits your code |
| Who does the thinking | Claude, with some jobs sent to your GPU | Claude, with some jobs sent to the other model | The local model | The model you configure |
| Notices games | Yes | No | No | No |
| Works from another computer | Yes, with `homerig share` and `homerig connect` | Yes, by pointing it at the other machine's address | Yes, by pointing it at the other machine's address | Yes, with API keys |
| Edits files | No | No | Yes | Yes, and commits |

houtini-lm supports far more backends and models than homerig and has a polished set of tools. If you don't game on the machine with the GPU, it may suit you better. If you want something to write and commit code for you, use Aider.

## FAQ

**Is using my subscription like this allowed?** homerig runs the same `claude` and `codex` commands you'd type yourself. Check your providers' terms for how you plan to use it.

**Do I need an NVIDIA GPU?** No. Any GPU Ollama supports will run the models. homerig can't read the memory and load of other cards yet, so it relies on spotting games by their process alone. Without a GPU, small models run on the CPU, slowly.

**Which platforms work?** Windows, macOS and Linux, all tested in CI. Windows gets the most real use. On a Mac with Apple Silicon, the shared memory means a 32 GB or larger Mac can run bigger models than most graphics cards, just more slowly.

**Does anything leave my machine?** Only what goes to Claude or Codex when they're called, which the chat shows you. Cloud workers can read files in the current folder, so don't point homerig at folders holding secrets. In `/uncensored` mode nothing leaves. homerig's logs keep timings and token counts but not your prompts or answers, unless you turn on `log_content`.

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and [AGENTS.md](AGENTS.md) if you're using an agent to work on the code.

[MIT](LICENSE)
