"""Where homerelay keeps its config and state, and the merged config itself.

Defaults ship inside the package (default_config.json). Your overrides live in config.json under the
homerelay home folder, so personal model choices and paths never touch the repo:

  Windows  %LOCALAPPDATA%\\homerelay
  macOS    ~/Library/Application Support/homerelay
  Linux    $XDG_CONFIG_HOME/homerelay (default ~/.config/homerelay)

Set HOMERELAY_HOME to use another folder.
"""

import json
import os
import sys
from importlib import resources
from pathlib import Path


def home_dir():
    if os.environ.get("HOMERELAY_HOME"):
        return Path(os.environ["HOMERELAY_HOME"])
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "homerelay"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "homerelay"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "homerelay"


HOME = home_dir()
LOGS = HOME / "logs"
USER_CONFIG = HOME / "config.json"


def merge(base, override):
    """Deep-merge override into base (dicts merge, everything else replaces). Returns base."""
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            merge(base[key], value)
        else:
            base[key] = value
    return base


def defaults():
    return json.loads(resources.files("homerelay").joinpath("default_config.json").read_text(encoding="utf-8"))


def load():
    cfg = defaults()
    if USER_CONFIG.exists():
        merge(cfg, json.loads(USER_CONFIG.read_text(encoding="utf-8")))
    return cfg


def save_user(overrides):
    """Merge overrides into the user's config.json (never the shipped defaults)."""
    HOME.mkdir(parents=True, exist_ok=True)
    current = json.loads(USER_CONFIG.read_text(encoding="utf-8")) if USER_CONFIG.exists() else {}
    USER_CONFIG.write_text(json.dumps(merge(current, overrides), indent=2) + "\n", encoding="utf-8")


CONFIG = load()
