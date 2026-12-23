# Claude Code offload

`homerelay gateway` runs an OpenAI-compatible server in front of Ollama. With the [houtini-lm](https://github.com/houtini-ai/houtini-lm) MCP server, Claude Code can send log summaries and large files to your local model by file path. Claude only reads the short result, so those files don't use its tokens.

## Set up

```bash
homerelay gateway
claude mcp add houtini-lm -s user \
  -e HOUTINI_LM_ENDPOINT_URL=http://127.0.0.1:11435 -e HOUTINI_LM_MODEL=homerelay \
  -- npx -y @houtini/lm
```

On Windows, end the second command with `-- cmd /c npx -y @houtini/lm`, and run it from PowerShell (Git Bash rewrites `/c` into a path). houtini-lm needs Node.js 22.5 or newer.

Check it with `claude mcp get houtini-lm`, which should say Connected, and `curl http://127.0.0.1:11435/health`.

To start the gateway when you log in:

- Windows: put a shortcut in `shell:startup` that runs `<venv>\Scripts\pythonw.exe -m homerelay gateway`.
- macOS: a LaunchAgent.
- Linux: a systemd user service.

To get Claude to use it consistently, add a line like this to your project's `CLAUDE.md`: "For summarising logs or reading large files, use houtini-lm `code_task_files` first."

## How requests are handled

- Requests for the model name `homerelay` go to the main local model if it fits in free GPU memory, and to the smaller one if not.
- If neither fits, the gateway replies at once with a 503 that tells Claude to do the job itself. That's quicker than letting the request time out.
- If generation stalls before any output, the reply is a 503. If it stalls partway through a streamed reply, the gateway sends an error event and houtini-lm marks the result as truncated.
- Only one generation runs at a time. A second request waits up to `gateway.queue_wait_s` seconds, then gets a 503.
- `/v1/models` reports the real context size. houtini-lm assumes 100k tokens unless told otherwise.
- Requests for any other model name pass through to Ollama unchanged.
- The model name `relay` works as well as `homerelay`.

Every request is logged to `logs/gateway.jsonl` in the homerelay folder.

## What it doesn't do

The gateway only runs local models. It never calls Claude or Codex itself, so there's no review, no cloud fallback and no quota use on this path. When the GPU is busy, the job goes back to Claude Code instead.

homerelay's chat commands (`/uncensored`, `/review`, `/cd` and so on) don't apply here. The gateway uses whatever models your config names, uncensored ones included. But Claude Code sees everything it sends and receives, so this path isn't private the way `/uncensored` in homerelay's own chat is. Claude will also decline to pass along requests it won't handle itself.

## Settings

| Key | Default | |
|---|---|---|
| `gateway.host` | `127.0.0.1` | Address to listen on. |
| `gateway.port` | `11435` | Port. |
| `gateway.num_ctx` | `12288` | Context size reported to clients. |
| `gateway.queue_wait_s` | `20` | How long a request waits for the GPU before getting a 503. |

## Using it from another machine

Set `gateway.host` to an address on a private network, such as the machine's LAN or Tailscale IP. The gateway then requires a bearer token. It's created on first start in `logs/gateway_token`. Pass it to houtini-lm with `-e HOUTINI_LM_API_KEY=<token>`. Also add a firewall rule so only that network can reach the port. Leave Ollama itself on localhost, since it has no authentication.
