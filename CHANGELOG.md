# Changelog

## 0.1.0 (2026-12-23)

First public release.

- Local orchestrator over Ollama, with `think_harder`, `delegate` (Claude Code / Codex CLI, read-only) and `request_review` tools.
- Subscription-only cloud calls, with a quota bench and fallback (other subscription, then local).
- GPU-aware routing (main local model, then a smaller one, then a subscription model) and a streaming watchdog for when another program takes GPU memory.
- Terminal UI with `/cd` (completion, recent folders, picker), `/uncensored`, live PC stats, `/review`, `/trace` and persisted settings.
- GPU-aware OpenAI-compatible gateway for Claude Code offload via houtini-lm.
- `homerelay setup` (hardware-based model presets) and `homerelay doctor`.
