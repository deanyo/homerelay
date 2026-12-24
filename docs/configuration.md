# Configuration

Defaults are in [`src/homerig/default_config.json`](../src/homerig/default_config.json). Put your own settings in `config.json` in the homerig folder, which also holds logs and state:

| OS | Folder |
|---|---|
| Windows | `%LOCALAPPDATA%\homerig` |
| macOS | `~/Library/Application Support/homerig` |
| Linux | `~/.config/homerig` |

Set `HOMERIG_HOME` to use a different folder. `homerig doctor` prints the path it's using.

Your file only needs the values you want to change. Nested settings merge, so this keeps every other `orchestrator` setting at its default:

```json
{
  "orchestrator": {"model": "hf.co/bartowski/Qwen_Qwen3-14B-GGUF:Q4_K_M"},
  "claude": {"review_model": "opus"},
  "default_workdir": "~/code"
}
```

## Models

| Key | Used for |
|---|---|
| `orchestrator` | The main local model. In the chat it writes most replies and decides when to call the others. |
| `orchestrator_light` | Used instead of the main model when the GPU doesn't have room, usually because a game is running. |
| `thinker` | Optional bigger local model for hard reasoning. Set `model` to `null` to turn it off. |

Each tier has `model` (any name Ollama accepts, including `hf.co/...` GGUFs), `num_ctx` (context length), `think` (Ollama's thinking mode) and `vram_mib` (how much free GPU memory the tier needs before homerig uses it). On a 16 GB card `homerig setup` gives the 14B a 32k context, which needs about 13.4 GB.

`think` only applies to the chat, where it's off so replies come quickly. Work sent with `local_task` always thinks first, at temperature 0.2, because that scored much higher in [bench/REPORT.md](../bench/REPORT.md). Other apps can ask the gateway for thinking with OpenAI's `reasoning_effort`. To give the gateway different models from the chat, such as standard ones when the chat uses abliterated models, set `gateway.models` ([gateway.md](gateway.md)).

## Cloud workers and reviewers

| Key | Default | |
|---|---|---|
| `claude.worker_model` | `sonnet` | Model for delegated jobs. Aliases such as `haiku`, `sonnet` and `opus` work. |
| `claude.review_model` | `opus` | Model for reviews. |
| `claude.allowed_tools` | `Read`, `Grep`, `Glob` | Tools the Claude worker may use. Keep this read-only. |
| `codex.worker_model` | `null` | `null` uses the default from `~/.codex/config.toml`. |
| `codex.review_model` | `null` | Same. |
| `default_worker` | `claude` | Which subscription delegated jobs go to first. |
| `reviewer` | `claude` | `claude`, `codex` or `both`. |
| `review_mode` | `auto` | `auto` (the local model decides), `always` or `off`. |
| `max_delegations` | `2` | Cloud worker calls allowed per turn. |
| `allow_paid_api` | `false` | When `false`, API keys are removed before running `claude` and `codex`, and Codex is locked to its ChatGPT login. Set `true` to let them use API keys (which may be billed). |
| `quota_cooldown_min` | `60` | How long a subscription that hit its limit is skipped. |

## GPU and watchdog

| Key | Default | |
|---|---|---|
| `gpu.headroom_mib` | `600` | Spare GPU memory to leave free on top of a tier's `vram_mib`. |
| `gpu.when_busy` | `light` | What to do when the main model doesn't fit: `light` (smaller model), `cloud` (subscription model), `skip` (don't answer) or `main` (main model anyway, slowly). The chat's `/busy` command changes it for you. The gateway follows it too, answering with a 503 for `skip` and `cloud`. |
| `gpu.busy_util_pct` | `70` | GPU load (from other programs) at which homerig treats the GPU as busy. |
| `gpu.keep_alive` | `5m` | How long Ollama keeps a model loaded after a turn. |
| `gpu.keep_alive_busy` | `30s` | The same, while the GPU is busy, so a game gets its memory back sooner. |
| `watchdog.first_token_s` | `150` | Longest wait for the first token, including loading the model. |
| `watchdog.min_tps` | `3` | Tokens per second below which a turn is moved to a subscription model. Not applied in `/uncensored` mode. |

## Other

| Key | Default | |
|---|---|---|
| `ollama_url` | `http://127.0.0.1:11434` | Where Ollama is running. |
| `default_workdir` | `null` | Folder the chat starts in, if you haven't used `/cd` yet. |
| `history_turns` | `6` | How many earlier turns the local model sees. |
| `max_steps` | `8` | Tool-call rounds allowed per turn. |
| `timeout_s` | `900` | Timeout for a single cloud call. |
| `gateway.*` | | See [gateway.md](gateway.md). |
