# Setting up homerig (instructions for a coding agent)

You are a coding agent such as Claude Code, Codex or Cursor, setting up homerig for the user on their machine. Follow the steps in order.

- Run commands yourself where it says **run**.
- Where it says **ask**, stop and get the user's answer before continuing.
- Where it says **user action**, the user has to do it themselves (logins, installers that need a GUI or admin rights). Explain what to do and wait.

Finish with `homerig doctor` and report its output to the user.

Ground rules:

- Don't set up paid API keys unless the user asks for them. By default homerig uses subscription logins and strips `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and similar from every call. If the user wants API billing, set `"allow_paid_api": true` in their config and tell them usage may be billed.
- Do not put homerig's config or venv inside a synced folder (OneDrive, Dropbox, iCloud).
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

## 2. Ask the user three things

**Ask:**

1. Which computer is this?
   - The PC with the graphics card (often a gaming PC). Do every step.
   - A laptop or other computer that will use that PC's GPU. It needs Python and homerig only: do steps 3 (Python only), 4 and 8C, then skip to Done. If the user wants to use the GPU away from home, Tailscale must be installed and logged in with the same account on both computers (**user action**: https://tailscale.com/download).
   - One computer that does both. Do every step except 8C.
2. Model preset (not asked on a laptop):
   - `standard`: official Qwen3 models from the Ollama library.
   - `uncensored`: community *abliterated* builds with refusals removed.

   Explain that abliterated models will answer things the official ones refuse, and that this is the user's call.
3. Which subscriptions to use: Claude (Claude Code), ChatGPT (Codex CLI), both, or neither. With neither, homerig is fully local.

## 3. Install prerequisites (only what's missing)

- Python 3.10+ if missing. **User action:** install it from python.org, or use the OS package manager (`winget install Python.Python.3.13` on Windows, `brew install python` on macOS).
- Ollama if missing. On Windows **run** `winget install --id Ollama.Ollama -e`. On macOS, `brew install ollama` or the app from ollama.com. On Linux, the official install script from ollama.com, but **ask** before piping a script to a shell. Then make sure the server is running:
  - Windows: start the Ollama app from the Start menu.
  - macOS: `open -a Ollama`.
  - Linux: `ollama serve` or the systemd service.

  Check with `curl http://127.0.0.1:11434/api/version`.
- Claude Code (if chosen and missing). **User action:** install it from https://claude.com/claude-code.
- Codex CLI (if chosen and missing). **User action:** install it from https://github.com/openai/codex.

## 4. Install homerig

**Run** these to create a dedicated virtual environment outside any synced folder, then install:

Windows (PowerShell):

```powershell
python -m venv "$env:LOCALAPPDATA\homerig\venv"
& "$env:LOCALAPPDATA\homerig\venv\Scripts\python" -m pip install git+https://github.com/deanyo/homerig
```

macOS / Linux:

```bash
python3 -m venv ~/.local/share/homerig/venv
~/.local/share/homerig/venv/bin/pip install git+https://github.com/deanyo/homerig
```

From here, `homerig` means the executable in that venv:

- Windows: `$env:LOCALAPPDATA\homerig\venv\Scripts\homerig.exe`
- elsewhere: `~/.local/share/homerig/venv/bin/homerig`

Offer to put it on `PATH`, or to create a shell alias.

## 5. Pick and pull models

**Run** `homerig setup --preset <standard|uncensored> --yes`.

It reads VRAM and RAM, writes model choices to the user config, and pulls the models. That's 5 to 30 GB, so tell the user it may take a while. If a pull fails, report the error and retry once.

If the user wants a specific model instead, any Ollama name works, including Hugging Face GGUFs (`hf.co/<user>/<repo>:<quant>`). Edit `config.json` in the homerig home folder; `homerig doctor` prints its path.

## 6. Subscription logins (user action)

For each subscription the user chose:

- Claude. The user runs `claude`, then `/login` with their Claude account (not an API key). Verify with `claude auth status`: `loggedIn` must be true, and `authMethod` must not be an API key.
- ChatGPT. The user runs `codex login` and signs in with ChatGPT. Verify with `codex login status`, which must mention ChatGPT.

## 7. Verify

**Run** `homerig doctor`.

- Every line should be ✓, or ! for optional parts.
- Fix any ✗ using the hint printed next to it, then run it again.
- Report the final output to the user.

Then do a smoke test. **Run** `homerig ask --review off "Reply with exactly: pong"`. It should print `pong`, or something close, from the local model.

## 8. Optional extras (ask first)

**Ask** which of these the user wants.

### A. Desktop / Start-menu shortcut for the chat UI

- Windows. Create a shortcut whose target is `wt.exe`, with arguments `--title homerig "<venv>\Scripts\homerig.exe"`. If Windows Terminal is missing, target `homerig.exe` directly. Put it on the Desktop and in `%APPDATA%\Microsoft\Windows\Start Menu\Programs`.
- macOS / Linux. Offer a shell alias instead.

### B. Share the GPU with the user's other devices (on the PC with the graphics card)

**Run** `homerig share`. It starts the gateway at login, shares it on the Tailscale address, and prints the `homerig connect` line for the laptop. On Windows it may need to add a firewall rule, which asks for admin rights; if it can't, tell the user to run `homerig share` once in their own terminal (**user action**).

Without Tailscale, `homerig share --host <LAN IP>` shares it on the home network instead, and every request then needs the token it prints.

Check with `homerig status`, which should start with "Ready".

If the user only wants Claude Code on this same computer to use the GPU, skip `share`: **run** `homerig connect --yes`, which starts nothing but registers the `homerig mcp` tool with Claude Code. The gateway still has to run (`homerig gateway`, or `share` to start it at login).

### C. Connect to the GPU (on the laptop)

**Ask** for the PC's name or address, from the `homerig connect` line `homerig share` printed. Then **run** `homerig connect <name> --yes`.

It checks the PC answers, registers homerig with Claude Code if Claude Code is installed, and prints how to point Ollama and OpenAI-compatible apps at the PC. Show the user that part of the output. Check with `homerig status`.

## Done

Tell the user:

- how to start homerig: the shortcut, or `homerig`
- that `/help` lists the commands and `/uncensored` keeps everything local
- where the config lives
- what you installed
