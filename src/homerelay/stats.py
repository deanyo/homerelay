"""Background sampler for PC resources: CPU, RAM, GPU, VRAM and the models Ollama has loaded."""

import json
import threading
import time
import urllib.request

import psutil

from . import gpu
from .config import CONFIG


class Sampler:
    """Samples every `interval` seconds on a daemon thread, so the UI never blocks on a GPU tool."""

    def __init__(self, interval=2.0):
        self.interval = interval
        self.snap = {}
        psutil.cpu_percent(interval=None)  # prime: the first call always returns 0
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                self.snap = self._sample()
            except Exception:  # a failed sample must never kill the thread
                pass
            time.sleep(self.interval)

    def _sample(self):
        vm = psutil.virtual_memory()
        s = {"cpu": psutil.cpu_percent(interval=None), "ram_used": vm.used / 2**30,
             "ram_total": vm.total / 2**30, "gpu": gpu.probe(), "models": []}
        try:
            with urllib.request.urlopen(CONFIG["ollama_url"] + "/api/ps", timeout=2) as r:
                s["models"] = json.load(r).get("models", [])
        except OSError:
            pass
        return s

    def gpu_state(self):
        """Same shape as engine.gpu_state(), from the latest sample."""
        g = self.snap.get("gpu")
        if not g:
            return None
        return {"free": g["free"], "util": g["util"],
                "ours": {m["name"]: m.get("size_vram", 0) // 2**20 for m in self.snap.get("models", [])}}
