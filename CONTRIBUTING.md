# Contributing

Thanks for helping. Issues and PRs are welcome.

## What fits

homerig does one thing: it lets a coding agent use the GPU in a gaming PC, and gets off that GPU when a game starts. Fixes, better game detection, support for more GPUs, clearer setup and honest measurements are all welcome. Other inference backends, web or desktop UIs, new chat features and anything that sends data off the machine aren't, so please open an issue before writing a feature, and a pull request that adds one without an issue will be closed with a link here.

## Pull requests written with an agent

They're welcome; most of homerig was written that way. The person opening the pull request is responsible for it, though: you should have read the diff, run it, and be able to answer questions about it without asking the agent. Point your agent at [AGENTS.md](AGENTS.md) first. It has the rules, a map of the code and the mistakes that have already been made once.

Big pull requests without a linked issue, and ones that change files the task didn't need, will be closed, however good the code is. There's one maintainer, and that's the only way to keep up.

## Dev setup

```bash
git clone https://github.com/deanyo/homerig && cd homerig
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check . && pytest
```

The tests need no GPU, no Ollama and no logins. Network, GPU tools and the CLIs are all faked.

## Guidelines

- Read [AGENTS.md](AGENTS.md). The rules there (never paid APIs, fail fast with fallbacks, no personal defaults) apply to humans too.
- Keep PRs focused, and add a test for any behaviour change.
- Use a user-facing commit message that explains what changed and why.
- Windows is the primary platform. Test there if your change touches processes, paths or the terminal.

## Testing on your hardware

The most useful contribution right now is testing on GPUs other than NVIDIA: AMD, Intel Arc and Apple Silicon. [docs/hardware.md](docs/hardware.md) lists what's been tested and how to send a report. If you'd like to add support, a GPU backend is one small function plus a test, and a coding agent can write most of it from your tool's output.

## Trying a pull request

To try a PR without touching your normal install, use a separate virtual environment:

```bash
python -m venv /tmp/hr-pr && /tmp/hr-pr/bin/pip install "git+https://github.com/deanyo/homerig@refs/pull/<number>/head"
/tmp/hr-pr/bin/homerig doctor
```

On Windows, use `python -m venv $env:TEMP\hr-pr` and `$env:TEMP\hr-pr\Scripts\pip`.
