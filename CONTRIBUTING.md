# Contributing

Thanks for helping. Issues and PRs are welcome.

## Dev setup

```bash
git clone https://github.com/deanyo/homerelay && cd homerelay
python -m venv .venv && . .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
ruff check . && pytest
```

The tests need no GPU, no Ollama and no logins. Network, `nvidia-smi` and the CLIs are all faked.

## Guidelines

- Read [AGENTS.md](AGENTS.md). The rules there (never paid APIs, fail fast with fallbacks, no personal defaults) apply to humans too.
- Keep PRs focused, and add a test for any behaviour change.
- Use a user-facing commit message that explains what changed and why.
- Windows is the primary platform. Test there if your change touches processes, paths or the terminal.
