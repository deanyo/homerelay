"""`homerig share` (on the GPU machine) and `homerig connect` (where Claude Code runs).

share    makes the gateway reachable over Tailscale (or a LAN address you give it), with a token, starting at login.
connect  stores the GPU machine's address and token, checks it works, and registers homerig with Claude Code.
         Without an address it sets up the same-machine case: Claude Code and the GPU on one computer.
"""

import json
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

import psutil

from . import config

PORT = config.CONFIG["gateway"]["port"]
FIREWALL_RULE = "homerig gateway (Tailscale)"


def _run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)


ASSUME_YES = False  # set by --yes


def ask(question, default=True):
    """Yes/no prompt. Without a terminal (e.g. run by an agent) the answer is no unless --yes was given."""
    if ASSUME_YES:
        return True
    if not sys.stdin.isatty():
        return False
    try:
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except EOFError:  # some shells report a terminal but give no input
        print()
        return False
    return default if not answer else answer in ("y", "yes")


def exe(name):
    """Path to one of our own console scripts, next to the running Python (works without PATH)."""
    folder = Path(sys.executable).parent
    for candidate in (folder / f"{name}.exe", folder / name):
        if candidate.exists():
            return str(candidate)
    return shutil.which(name) or name


# --- share ------------------------------------------------------------------------

def tailscale_address():
    """(ip, dns name) of this machine on the tailnet, or (None, None)."""
    if not shutil.which("tailscale"):
        return None, None
    code, out = _run(["tailscale", "ip", "-4"])
    ip = out.split()[0] if code == 0 and out.strip() else None
    code, out = _run(["tailscale", "status", "--json"])
    try:
        dns = (json.loads(out).get("Self") or {}).get("DNSName", "").rstrip(".") or None
    except ValueError:
        dns = None
    return ip, dns


def is_gateway(args):
    """True for `python -m homerig gateway` or `homerig gateway`, and nothing that merely mentions those words."""
    names = [Path(a).name.lower().removesuffix(".exe") for a in args]
    return any(names[i] == "homerig" and names[i + 1] == "gateway" for i in range(len(names) - 1))


def gateway_processes():
    found = []
    for p in psutil.process_iter(["cmdline"]):
        try:
            if p.pid != os.getpid() and is_gateway(p.info.get("cmdline") or []):
                found.append(p)
        except (psutil.Error, TypeError):
            continue
    return found


def restart_gateway():
    for p in gateway_processes():
        p.terminate()
    psutil.wait_procs(gateway_processes(), timeout=5)
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    subprocess.Popen([str(pythonw if pythonw.exists() else python), "-m", "homerig", "gateway"],
                     creationflags=flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=sys.platform != "win32")


def autostart():
    """Start the gateway at login. Returns a sentence describing what was done or what to do."""
    if sys.platform == "win32":
        startup = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        vbs = startup / "homerig-gateway.vbs"
        if (startup / "homerig-gateway.lnk").exists() or vbs.exists():
            return "The gateway already starts when you log in."
        # A .vbs launcher needs no COM or PowerShell and starts pythonw without a console window.
        vbs.write_text(f'CreateObject("WScript.Shell").Run """{pythonw}"" -m homerig gateway", 0, False\n',
                       encoding="utf-8")
        return f"The gateway now starts when you log in ({vbs.name} in your Startup folder)."
    if sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / "dev.homerig.gateway.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>dev.homerig.gateway</string>
  <key>ProgramArguments</key><array><string>{sys.executable}</string><string>-m</string><string>homerig</string><string>gateway</string></array>
  <key>RunAtLoad</key><true/><key>KeepAlive</key><true/>
</dict></plist>
""", encoding="utf-8")
        _run(["launchctl", "load", "-w", str(plist)])
        return "The gateway now starts when you log in (a LaunchAgent)."
    unit = Path.home() / ".config" / "systemd" / "user" / "homerig-gateway.service"
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text(f"""[Unit]
Description=homerig gateway
After=network-online.target

[Service]
ExecStart={sys.executable} -m homerig gateway
Restart=on-failure

[Install]
WantedBy=default.target
""", encoding="utf-8")
    code, _ = _run(["systemctl", "--user", "enable", "--now", "homerig-gateway"])
    return ("The gateway now starts when you log in (systemd user service)." if code == 0 else
            f"Wrote {unit}. Enable it with: systemctl --user enable --now homerig-gateway")


def windows_firewall():
    """Allow the port from Tailscale addresses only. Needs admin, so it asks and opens an elevated prompt."""
    code, out = _run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"])
    if code == 0 and FIREWALL_RULE in out:
        return "The Windows Firewall rule is already in place."
    rule = (f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE}' -Direction Inbound -Protocol TCP "
            f"-LocalPort {PORT} -RemoteAddress 100.64.0.0/10 -Action Allow")
    if ask("Windows Firewall needs a rule so your other devices can connect (Tailscale addresses only). "
           "Add it now? This opens an admin prompt."):
        _run(["powershell", "-NoProfile", "-Command",
              f"Start-Process powershell -Verb RunAs -Wait -ArgumentList '-NoProfile','-Command',\"{rule}\""], timeout=120)
        code, out = _run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"])
        if code == 0 and FIREWALL_RULE in out:
            return "Added the Windows Firewall rule."
    return f"Add the firewall rule yourself in an admin PowerShell:\n    {rule}"


def share(host=None):
    from .gateway import token
    ip, dns = (host, None) if host else tailscale_address()
    if not ip:
        print("Tailscale isn't installed or isn't logged in on this machine.\n"
              "  1. Install it from https://tailscale.com/download and log in.\n"
              "  2. Do the same on your laptop, with the same account.\n"
              "  3. Run `homerig share` again.\n"
              "Or, to share on your home network instead, run `homerig share --host <this PC's LAN IP>`.")
        return 1
    config.save_user({"gateway": {"share_host": ip}})
    tok = token()
    print(f"Sharing the gateway on {ip}:{PORT}. Your own devices on Tailscale get in without the token; "
          "anything else needs it.")
    print(" ", autostart())
    if sys.platform == "win32" and not host:
        print(" ", windows_firewall())
    restart_gateway()
    print("  Restarted the gateway with the new settings.\n")
    if host:
        print("On your laptop, install homerig and run:\n")
        print(f"    homerig connect http://{ip}:{PORT} --token {tok}\n")
    else:
        print("On your laptop, signed in to the same Tailscale account, install homerig and run:\n")
        print(f"    homerig connect {dns or ip}\n")
        print("For a device on another account, or a shared node, add the token:\n")
        print(f"    homerig connect http://{dns or ip}:{PORT} --token {tok}\n")
    print("Keep the token private: anyone who can reach this PC and has it can use your GPU.")
    return 0


# --- connect ----------------------------------------------------------------------

def normalise(url):
    url = url.strip().rstrip("/")
    if "://" not in url:
        url = "http://" + url
    if url.count(":") < 2:
        url += f":{PORT}"
    return url


def register_with_claude():
    claude = shutil.which("claude")
    if not claude:
        print("Claude Code isn't installed here. When it is, register homerig with:\n"
              f"    claude mcp add homerig -s user -- \"{exe('homerig')}\" mcp")
        return
    code, out = _run([claude, "mcp", "get", "homerig"])
    if code == 0 and "homerig" in out:
        print("homerig is already registered with Claude Code.")
        return
    if ask("Register homerig with Claude Code now?"):
        code, out = _run([claude, "mcp", "add", "homerig", "-s", "user", "--", exe("homerig"), "mcp"], timeout=60)
        print("Registered. Start a new Claude Code session and ask it to use homerig." if code == 0 else
              f"That didn't work: {out.strip()[-300:]}")


def connect(url=None, tok=None):
    from .mcp_server import request
    if url:
        config.save_user({"remote": {"url": normalise(url), "token": tok}})
    else:
        config.save_user({"remote": {"url": None, "token": None}})
    config.CONFIG.clear()
    config.CONFIG.update(config.load())
    status, health = request("/health", timeout=8)
    target = normalise(url) if url else "the gateway on this computer"
    if status == 0:
        print(f"Couldn't reach {target} ({health}).")
        if url:
            print("  Check that the GPU computer is on and awake, that Tailscale is running on both computers,\n"
                  "  and that `homerig share` has been run on the GPU computer.")
        else:
            print("  Start it with `homerig gateway` (or `homerig share` to make it start at login).")
        return 1
    if status == 401:
        print("The GPU computer rejected the token. Copy the `homerig connect` line from `homerig share` again.")
        return 1
    if status != 200:
        print(f"Unexpected reply from {target}: {status} {health}")
        return 1
    g = health.get("gpu")
    print(f"Connected to {target}: " + (f"{g['name']}, {g['free'] / 1024:.1f} GB free." if g else "GPU readings unavailable."))
    print()
    register_with_claude()
    print()
    other_apps(normalise(url) if url else f"http://127.0.0.1:{PORT}", tok)
    return 0


def open_to_ollama_apps(base):
    """True if base answers Ollama's API without a token, which is all an Ollama app can send."""
    try:
        with urllib.request.urlopen(base + "/api/version", timeout=8) as r:
            return r.status == 200
    except (OSError, ValueError):
        return False


def other_apps(base, tok):
    """How to point everything else on this computer at the GPU machine."""
    print("Other apps on this computer can use it too.\n")
    if open_to_ollama_apps(base):
        shell = (f"setx OLLAMA_HOST {base}    (then open a new terminal)" if sys.platform == "win32" else
                 f"export OLLAMA_HOST={base}    (add it to your shell profile to keep it)")
        print("  Apps that talk to Ollama (the ollama command, Open WebUI, Continue, Zed):")
        print(f"    {shell}")
        print(f"    or enter {base} where the app asks for its Ollama address.\n")
    else:
        print("  Apps that talk to Ollama can't send a token, so they only work from your own devices on\n"
              "  Tailscale. From here, use the OpenAI-compatible settings below.\n")
    print("  Apps that take an OpenAI-compatible server (Aider, LibreChat, Open WebUI):")
    print(f"    base URL {base}/v1, model homerig, API key {tok or 'anything'}")
    print("    The homerig model picks whichever of your models fits on the GPU at that moment.")


# --- status / pause / resume (work from either machine) ----------------------------

def where():
    url = (config.CONFIG.get("remote") or {}).get("url")
    return f"the GPU machine at {url}" if url else "this computer"


def headline(health):
    """The answer to "will it take work right now?" in one line."""
    state, games = health.get("state"), ", ".join(health.get("games") or [])
    model = (health.get("route") or "").split("/")[-1]
    if state == "paused":
        return "Paused: not taking work. `homerig resume` to start again."
    if state == "gaming":
        return f"Gaming ({games or 'just closed'}): " + (f"taking light work on {model}." if model else "staying off the GPU.")
    if not model:
        return f"Not taking work: {(health.get('reason') or 'unknown').removesuffix(' Do this task yourself.')}"
    return f"Ready: work runs on {model}."


def status():
    from .mcp_server import request
    code, health = request("/health", timeout=8)
    if code != 200:
        print(f"Can't get the status of {where()}: {health if code == 0 else f'{code} {health}'}")
        return 1
    print(headline(health))
    print(f"  machine   {where()}, homerig {health.get('version', '?')}")
    g = health.get("gpu")
    print("  gpu       " + (f"{g['name']}, {g['free'] / 1024:.1f} of {g['total'] / 1024:.0f} GB free, {g['util']}% load"
                            if g else "no readings (games are still spotted by process)"))
    print(f"  policy    {health.get('policy', '?')}: {POLICIES.get(health.get('policy'), '')}")
    code, s = request("/stats", timeout=8)
    if code == 200 and s.get("requests"):
        counts = [(s["ok"], "on the GPU"), (s["refused_busy"], "refused while busy"), (s["stopped"], "stopped part-way"),
                  (s["too_large"], "too large"), (s["errors"], "errors")]
        print(f"  so far    {s['requests']} requests: " + ", ".join(f"{n} {what}" for n, what in counts if n))
        if s["ok"]:
            print(f"            read {s['prompt_tokens']:,} tokens and wrote {s['completion_tokens']:,} "
                  f"in {s['local_seconds']:.0f}s of GPU time")
    return 0


POLICIES = {"gaming_first": "stays off the GPU while a game runs, and picks up again after it closes",
            "balanced": "uses a smaller model while a game runs",
            "performance": "keeps working through games, as long as the model fits in free GPU memory"}


def pause(minutes=None):
    from . import arbiter
    from .mcp_server import request
    code, body = request("/pause", {"minutes": minutes}, timeout=10)
    if code == 200:
        print(f"Paused on {where()}: {body['reason']}. Models were unloaded. `homerig resume` to start again.")
        return 0
    if code == 0 and not (config.CONFIG.get("remote") or {}).get("url"):
        print(f"Paused: {arbiter.pause(minutes)}. (The gateway isn't running; it will start paused.)")
        return 0
    print(f"Couldn't pause {where()}: {body}")
    return 1


def resume():
    from . import arbiter
    from .mcp_server import request
    code, body = request("/resume", {}, timeout=10)
    if code == 200 or (code == 0 and not (config.CONFIG.get("remote") or {}).get("url")):
        if code == 0:
            arbiter.resume()
        print(f"Resumed on {where()}.")
        return 0
    print(f"Couldn't resume {where()}: {body}")
    return 1
