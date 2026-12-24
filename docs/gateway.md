# The gateway

`homerig gateway` runs in front of Ollama on the PC with the graphics card, on port 11435. `homerig share` starts it at login and makes it reachable from your other devices. Everything that uses the GPU through homerig goes through it, and it's what turns requests away while you game.

## Pointing apps at it

`homerig connect` on your laptop prints these settings with the right address filled in.

Apps that talk to Ollama: set `OLLAMA_HOST=http://<pc>:11435`, or enter that address where the app asks for an Ollama server. This works for the `ollama` command (`run`, `list`, `ps`, `show`), Open WebUI, Continue and Zed. `ollama pull`, `rm`, `cp`, `create` and `push` are refused, so manage models on the PC itself.

Apps that take an OpenAI-compatible server: use the base URL `http://<pc>:11435/v1`. The gateway serves `/v1/chat/completions`, `/v1/embeddings` and `/v1/models`. The API key is the token, or anything at all from your own devices.

In either kind of app, the model `homerig` runs on whichever of your models fits on the GPU at that moment. You can also name an installed model.

Claude Code: `homerig connect` registers `homerig mcp`, which gives Claude a `local_task` tool for sending work by file path and a `gpu_status` tool. [houtini-lm](https://github.com/houtini-ai/houtini-lm) works too, with its endpoint set to the gateway and its model set to `homerig`.

## Who can use it

On the PC itself, anything connecting to 127.0.0.1 gets in, apart from web pages. A request is refused if its Host header names a site other than this machine, which is how a DNS-rebinding page would arrive, or if it carries the Origin of a website. Pages on localhost and desktop apps such as VS Code extensions are allowed. To allow another name or origin, add it to `gateway.allowed_hosts` or `gateway.allowed_origins`.

From other machines, the gateway listens on the address `homerig share` set (your Tailscale IP). A request from one of your own devices gets in without a token: the gateway asks `tailscale whois` who owns the connecting device and lets it in if it's the same Tailscale user as this PC and isn't a tagged or shared node. The answer is kept for five minutes, so a device you remove can still get in for that long. If one of your devices is a Tailscale subnet router, machines on the network behind it arrive with the router's address and count as yours too. Set `gateway.trust_own_devices` to `false` to turn this off. Anything else needs `Authorization: Bearer <token>`, using the token in `logs/gateway_token` in the homerig folder.

Without Tailscale, `homerig share --host <LAN IP>` shares the gateway on your home network instead. Every request then needs the token. Ollama apps have no way to send one, so on that route only OpenAI-compatible apps and Claude Code work.

Leave Ollama itself listening on localhost only, since it has no authentication.

## How requests are handled

- The model `homerig` goes to the main local model if it fits in free GPU memory, and to the smaller one if not. A named model is checked against free memory first.
- While a game is running, the default policy (`gaming_first`) answers 503 with the reason, such as "a game is running (Cyberpunk2077.exe)". A request already in progress stops within two seconds, ends with an error, and the models are unloaded. `balanced` uses the smaller model instead, and `performance` ignores games as long as the model fits.
- `homerig pause` makes every request get a 503 until `homerig resume`.
- homerig sets how long a model stays loaded, whatever the app asks for. The context window is the one in homerig's config. An app may ask for a smaller one but not a bigger one, because a big window can push the model out of GPU memory.
- Thinking is off unless an OpenAI-style request sets `reasoning_effort` (or an Ollama-style one sets `think`). When it's on, the gateway adds room for the thinking to the token limit and the context check, so it can't crowd out the answer. `local_task` always asks for it.
- OpenAI-style requests run one at a time. A second one waits up to `gateway.queue_wait_s` seconds, then gets a 503. Ollama-style requests queue inside Ollama as usual.
- If generation never starts, slows to a crawl or runs past `gateway.deadline_s`, the request ends with an error instead of hanging.
- An OpenAI-style request too large for the context window gets a 413 before anything is sent to Ollama, since Ollama would otherwise silently cut it.
- Malformed requests get a 400 that says what's wrong.

Every request is logged to `logs/gateway.jsonl` with timings and token counts. Prompts and answers aren't logged unless `log_content` is on.

## What it doesn't do

The gateway only runs local models. It never calls Claude or Codex itself, so there's no review, no cloud fallback and no quota use on this path.

homerig's chat commands (`/uncensored`, `/review`, `/cd` and so on) don't apply here. The gateway uses whatever models your config names, uncensored ones included. When Claude Code is the client, Claude sees everything it sends and receives, so that route isn't private the way `/uncensored` in homerig's own chat is.

## Settings

| Key | Default | |
|---|---|---|
| `gateway.host` | `127.0.0.1` | The local address to listen on. |
| `gateway.share_host` | none | The second address to listen on, set by `homerig share`. |
| `gateway.port` | `11435` | Port for both. |
| `gateway.num_ctx` | `12288` | Context size for models that aren't in homerig's config. |
| `gateway.models` | none | Different models for the gateway than the chat, such as `{"orchestrator": "qwen3:14b"}` when the chat uses abliterated models, which score lower on work ([bench/REPORT.md](../bench/REPORT.md)). Each takes its tier's context size. |
| `gateway.queue_wait_s` | `20` | How long an OpenAI-style request waits for the GPU before getting a 503. |
| `gateway.deadline_s` | `600` | Longest a single request may run. |
| `gateway.max_request_mb` | `8` | Largest request body accepted. |
| `gateway.trust_own_devices` | `true` | Let your own Tailscale devices in without the token. |
| `gateway.allowed_hosts` | `[]` | Extra Host names to answer to. |
| `gateway.allowed_origins` | `[]` | Extra web origins to accept, such as a self-hosted web app. |
