# Contributing

Thanks for helping. Issues and PRs are welcome.

## Dev setup

```bash
git clone https://github.com/deanyo/homerelay && cd homerelay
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
python -m venv /tmp/hr-pr && /tmp/hr-pr/bin/pip install "git+https://github.com/deanyo/homerelay@refs/pull/<number>/head"
/tmp/hr-pr/bin/homerelay doctor
```

On Windows, use `python -m venv $env:TEMP\hr-pr` and `$env:TEMP\hr-pr\Scripts\pip`.
