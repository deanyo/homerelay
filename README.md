<h1 align="center"><img src="https://raw.githubusercontent.com/deanyo/homerig/main/docs/logo.svg" alt="" width="56" valign="middle"> homerig</h1>

<div align="center">

Use the GPU in your gaming PC from your laptop, with Claude Code or any app that talks to Ollama. When you start a game, it gets out of the way.

[![CI](https://github.com/deanyo/homerig/actions/workflows/ci.yml/badge.svg)](https://github.com/deanyo/homerig/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-22c55e)](LICENSE)
[![Platforms](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-6b7280)](#hardware)

<img src="https://raw.githubusercontent.com/deanyo/homerig/main/docs/laptop.svg" alt="A laptop connecting to a gaming PC, running a model on it, and being turned away while a game runs" width="100%">

</div>

## Install

Paste this into Claude Code, Codex or Cursor and let it do the rest:

> Set up homerig for me by following https://github.com/deanyo/homerig/blob/main/SETUP.md

Or install it yourself. You need Python 3.10 or newer on both computers, [Ollama](https://ollama.com) on the gaming PC, and [Tailscale](https://tailscale.com) on both if you want to use it away from home.

On the gaming PC:

```bash
pip install git+https://github.com/deanyo/homerig
homerig setup      # picks models for your GPU and RAM and downloads them
homerig share      # starts the gateway at login and shares it with your other devices
```

On your laptop:

```bash
pip install git+https://github.com/deanyo/homerig
homerig connect gaming-pc     # the name or address `homerig share` printed
```

`connect` registers homerig with Claude Code if you have it, and prints the settings for everything else. If you only have the one computer, skip `share` and `connect` and run `homerig` for the chat. `homerig doctor` checks the whole setup.

## What it does

### Your laptop's apps can use the PC's GPU

`homerig share` puts a gateway in front of Ollama on the gaming PC. It speaks Ollama's API and the OpenAI API, so the `ollama` command, Open WebUI, Continue, Zed, Aider and anything else you can point at an Ollama or OpenAI address will work with it. Ask for the model `homerig` and you get whichever of your models fits on the GPU at that moment, or name a model yourself.

Your own devices on Tailscale get in without any setup. Anything else needs the token `homerig share` prints. [docs/gateway.md](docs/gateway.md) has the details.

### It gets out of the way when you game

homerig watches for games, by process name and by install folder (Steam, Epic, Battle.net and so on). When one starts, it stops taking work, stops anything it's in the middle of, and unloads its models so the game gets the memory back. Apps get a clear error saying a game is running. It picks up again 30 seconds after the game closes. `homerig status` tells you what it's doing from either computer, and `homerig pause` stops it until you run `homerig resume`.

If you'd rather it kept working at a lower level while you play, set `gpu.policy` to `balanced`, which drops to a smaller model, or `performance`, which only looks at free GPU memory.

### It's safe to leave running

Sharing Ollama directly, with `OLLAMA_HOST=0.0.0.0`, lets anyone who can reach the PC use it, pull models onto its disk, and keep a model loaded for as long as they like. Through homerig, only your own devices or someone with the token get in. Models can't be pulled, copied or deleted through it. homerig decides how long a model stays loaded and how big its context window is, so an app can't hold on to memory a game needs. Web pages open in a browser on the PC can't reach it either, which matters because local Ollama servers have been attacked that way before.

### Claude Code gets a tool for it

`homerig connect` gives Claude Code a tool for sending work to the GPU, such as reading through a long log. Claude doesn't choose to use it on its own. Told to, on a big file, it read about 80% less new input in our tests, but the answer was less accurate (0.86 against 0.96) and took four times as long. On small files it reads them itself either way.

### What the local model is good for

In our tests Qwen3 14B on a 16 GB card came close to Claude at reading logs, labelling bug reports, pulling fields out of emails, explaining test failures and writing small functions. That's with thinking on, a low temperature, a 32k context and the standard model rather than an abliterated one, which is how homerig now runs it for work. It did badly at security review and at scanning a long list for a few needles. [bench/REPORT.md](bench/REPORT.md) has the numbers, including the ones that don't flatter it.

### A chat on the PC itself

Run `homerig` on the gaming PC for a terminal chat. A model in Ollama answers, and for a harder question it can ask a bigger local model, or send a job that needs to read your code to Claude Code or Codex. In the session below, Claude Sonnet reads the code and the local model writes the answer.

The local model can also ask Claude Opus or Codex to check its draft before you see it. It's meant to do that for code and claims about your project and skip it for small talk, so most turns don't use your subscription. `/review` checks any answer on demand.

<img src="https://raw.githubusercontent.com/deanyo/homerig/main/docs/chat.svg" alt="A homerig chat session" width="100%">

### It uses your subscriptions

Cloud work goes through the `claude` and `codex` command-line tools you're already logged into. homerig removes `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar variables before running them, and makes Codex use its ChatGPT login, so nothing gets billed to an API account by accident. If you do want to use API keys, set `allow_paid_api` to `true`. When one subscription hits its limit, homerig leaves it alone for an hour and uses the other. If both run out, the local model answers and says so.

### Uncensored mode

`/uncensored` keeps everything on your machine, with no reviews or cloud workers. `homerig setup --preset uncensored` installs [abliterated](https://huggingface.co/blog/mlabonne/abliteration) models, which have had their refusal behaviour removed.

That only applies to homerig's own chat. When Claude Code uses your GPU, Claude reads your prompt and decides what to send, so that route is never fully private, whatever models you have installed.

Abliterated models score lower on work tasks, so if your apps or Claude Code use the GPU too, set `gateway.models` to keep standard models for them ([docs/gateway.md](docs/gateway.md)).

<img src="https://raw.githubusercontent.com/deanyo/homerig/main/docs/uncensored.svg" alt="Uncensored mode and /stats" width="100%">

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

With 16 GB of GPU memory and 30 GB of RAM it also adds a larger thinker model. On a 16 GB card, gpt-oss:20b is worth trying for work: in our tests it matched Qwen3 14B on accuracy overall and wrote about twice as fast, though it was less steady at spotting duplicates. You can use any model Ollama runs, including GGUFs from Hugging Face (`hf.co/<user>/<repo>:<quant>`). Settings are covered in [docs/configuration.md](docs/configuration.md).

## Hardware

You'll want at least an 8 GB graphics card and 16 GB of RAM. A 12 to 16 GB card and 32 GB of RAM is the sweet spot. On an RTX 4080 Super the 14B model writes 55 to 68 tokens a second, and the 8B manages 45 to 50 with World of Warcraft running at the same time. Without a GPU it still works, slowly. Local models are fine for summaries, drafts and everyday questions. For hard reasoning they're a long way behind the cloud models, which is why the chat can hand work to them.

Only NVIDIA cards have been tested so far. AMD support is written but needs someone with an AMD card to try it, and Intel Arc and Apple Silicon need GPU readings added. If you have one of those, a [hardware report](https://github.com/deanyo/homerig/issues/new?template=hardware.yml) is the most useful thing you can send. [docs/hardware.md](docs/hardware.md) has the full specs, measurements and support status.

## How it compares

| | homerig | Ollama shared with `OLLAMA_HOST=0.0.0.0` | [houtini-lm](https://github.com/houtini-ai/houtini-lm) | [Ollama's Claude Code setup](https://docs.ollama.com/integrations/claude-code) |
|---|---|---|---|---|
| What it is | A gateway in front of Ollama, a Claude Code tool, and a terminal chat | Ollama listening on your network | A Claude Code tool that sends tasks to another model | Claude Code running on a local model instead of Claude |
| Who can use it | Your own Tailscale devices, or anyone with the token | Anyone who can reach the PC | Whoever can reach the model server it points at | Whoever can reach the Ollama it points at |
| Can pull and delete models remotely | No | Yes | Depends on the server | Yes |
| Notices games | Yes | No | No | No |
| Works with Ollama and OpenAI apps | Yes | Yes | No, Claude Code only | No, Claude Code only |

If you don't game on the PC and only need Claude Code to reach another model, houtini-lm supports far more backends and has a polished set of tools. If you want a local model to write and commit code, [Aider](https://github.com/Aider-AI/aider) can use homerig through its OpenAI address.

## FAQ

**Is using my subscription like this allowed?** homerig runs the same `claude` and `codex` commands you'd type yourself. Check your providers' terms for how you plan to use it.

**Do I need an NVIDIA GPU?** No. Any GPU Ollama supports will run the models. homerig can't read the memory and load of other cards yet, so it relies on spotting games by their process alone. Without a GPU, small models run on the CPU, slowly.

**Which platforms work?** Windows, macOS and Linux, all tested in CI. Windows gets the most real use. On a Mac with Apple Silicon, the shared memory means a 32 GB or larger Mac can run bigger models than most graphics cards, just more slowly.

**Does anything leave my machine?** Only what goes to Claude or Codex when they're called, which the chat shows you. Cloud workers can read files in the current folder, so don't point homerig at folders holding secrets. In `/uncensored` mode nothing leaves. homerig's logs keep timings and token counts but not your prompts or answers, unless you turn on `log_content`.

## Contributing

Pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md), and [AGENTS.md](AGENTS.md) if you're using an agent to work on the code.

[MIT](LICENSE)
