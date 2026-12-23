# Setting up homerelay (instructions for a coding agent)

You are a coding agent such as Claude Code, Codex or Cursor, setting up homerelay for the user on their machine. Follow the steps in order.

- Run commands yourself where it says **run**.
- Where it says **ask**, stop and get the user's answer before continuing.
- Where it says **user action**, the user has to do it themselves (logins, installers that need a GUI or admin rights). Explain what to do and wait.

Finish with `homerelay doctor` and report its output to the user.

Ground rules:

- Don't set up paid API keys unless the user asks for them. By default homerelay uses subscription logins and strips `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar from every call. If the user wants API billing, set `"allow_paid_api": true` in their config and tell them usage may be billed.
- Do not put homerelay's config or venv inside a synced folder (OneDrive, Dropbox, iCloud).
- Keep everything you install reversible, and tell the user what you installed.

## 1. Find out what's there

**Run** these, using the user's shell (PowerShell on Windows, a POSIX shell elsewhere):

```
python --version            # needs 3.10+ (try python3 / py -3 if python is missing)
ollama --version
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader   # NVIDIA; on AMD/Linux try: rocm-smi --showmeminfo vram
claude --version            # optional: Claude Code
codex --version             # optional: Codex CLI
```

Summarise for the user: OS, Python, Ollama yes/no, GPU and VRAM, Claude Code yes/no, Codex yes/no.

## 2. Ask the user two things

**Ask:**

1. Model preset:
   - `standard`: official Qwen3 models from the Ollama library.
   - `uncensored`: community *abliterated* builds with refusals removed.

   Explain that abliterated models will answer things the official ones refuse, and that this is the user's call.
2. Which subscriptions to use: Claude (Claude Code), ChatGPT (Codex CLI), both, or neither. With neither, homerelay is fully local.

## 3. Install prerequisites (only what's missing)

- Python 3.10+ if missing. **User action:** install it from python.org, or use the OS package manager (`winget install Python.Python.3.13` on Windows, `brew install python` on macOS).
- Ollama if missing. On Windows **run** `winget install --id Ollama.Ollama -e`. On macOS, `brew install ollama` or the app from ollama.com. On Linux, the official install script from ollama.com, but **ask** before piping a script to a shell. Then make sure the server is running:
  - Windows: start the Ollama app from the Start menu.
  - macOS: `open -a Ollama`.
  - Linux: `ollama serve` or the systemd service.

  Check with `curl http://127.0.0.1:11434/api/version`.
- Claude Code (if chosen and missing). **User action:** install it from https://claude.com/claude-code.
- Codex CLI (if chosen and missing). **User action:** install it from https://github.com/openai/codex.

## 4. Install homerelay

**Run** these to create a dedicated virtual environment outside any synced folder, then install:

Windows (PowerShell):

```powershell
python -m venv "$env:LOCALAPPDATA\homerelay\venv"
& "$env:LOCALAPPDATA\homerelay\venv\Scripts\python" -m pip install git+https://github.com/deanyo/homerelay
```

macOS / Linux:

```bash
python3 -m venv ~/.local/share/homerelay/venv
~/.local/share/homerelay/venv/bin/pip install git+https://github.com/deanyo/homerelay
```

From here, `homerelay` means the executable in that venv:

- Windows: `$env:LOCALAPPDATA\homerelay\venv\Scripts\homerelay.exe`
- elsewhere: `~/.local/share/homerelay/venv/bin/homerelay`

Offer to put it on `PATH`, or to create a shell alias.

## 5. Pick and pull models

**Run** `homerelay setup --preset <standard|uncensored> --yes`.

It reads VRAM and RAM, writes model choices to the user config, and pulls the models. That's 5 to 30 GB, so tell the user it may take a while. If a pull fails, report the error and retry once.

If the user wants a specific model instead, any Ollama name works, including Hugging Face GGUFs (`hf.co/<user>/<repo>:<quant>`). Edit `config.json` in the homerelay home folder; `homerelay doctor` prints its path.

## 6. Subscription logins (user action)

For each subscription the user chose:

- Claude. The user runs `claude`, then `/login` with their Claude account (not an API key). Verify with `claude auth status`: `loggedIn` must be true, and `authMethod` must not be an API key.
- ChatGPT. The user runs `codex login` and signs in with ChatGPT. Verify with `codex login status`, which must mention ChatGPT.

## 7. Verify

**Run** `homerelay doctor`.

- Every line should be ✓, or ! for optional parts.
- Fix any ✗ using the hint printed next to it, then run it again.
- Report the final output to the user.

Then do a smoke test. **Run** `homerelay ask --review off "Reply with exactly: pong"`. It should print `pong`, or something close, from the local model.

## 8. Optional extras (ask first)

**Ask** which of these the user wants.

### A. Desktop / Start-menu shortcut for the chat UI

- Windows. Create a shortcut whose target is `wt.exe`, with arguments `--title homerelay "<venv>\Scripts\homerelay.exe"`. If Windows Terminal is missing, target `homerelay.exe` directly. Put it on the Desktop and in `%APPDATA%\Microsoft\Windows\Start Menu\Programs`.
- macOS / Linux. Offer a shell alias instead.

### B. Claude Code offload: gateway at login + houtini-lm MCP

This lets Claude Code hand log summaries and large-file reads to the local GPU.

1. Start the gateway at login.
   - Windows: a shortcut in `shell:startup` targeting `<venv>\Scripts\pythonw.exe`, arguments `-m homerelay gateway`.
   - macOS: a LaunchAgent.
   - Linux: a systemd user service.

   Start it now, and check with `curl http://127.0.0.1:11435/health`.
2. Register the MCP server. Node.js 22.5+ is needed for `npx`.

   ```
   claude mcp add houtini-lm -s user -e HOUTINI_LM_ENDPOINT_URL=http://127.0.0.1:11435 -e HOUTINI_LM_MODEL=homerelay -- npx -y @houtini/lm
   ```

   On Windows, end the command with `-- cmd /c npx -y @houtini/lm`. Run it from **PowerShell**, because Git Bash rewrites `/c` into a path.

   Verify with `claude mcp get houtini-lm`. It should show **Connected**.
3. Offer to add this line to the CLAUDE.md of the user's main project(s):

   > For summarising logs or reading large files, use houtini-lm `code_task_files` first.

## Done

Tell the user:

- how to start homerelay: the shortcut, or `homerelay`
- that `/help` lists the commands and `/uncensored` keeps everything local
- where the config lives
- what you installed
