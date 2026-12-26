"""Impostazioni e percorsi dei dati locali."""

from __future__ import annotations

import json
import os
import threading
from typing import Any

APP_NAME = "Win Disk Manager"

DEFAULTS: dict[str, Any] = {
    "drives": None,        # ["C:", "D:"]; None = primo avvio, da scegliere
    "exclude": [],         # cartelle da non leggere (anche con * come jolly)
    "recycle": True,       # "Elimina" manda nel Cestino, se il disco ce l'ha
    "workers": 6,          # cartelle lette in parallelo
}


def data_dir() -> str:
    env = os.environ.get("WINDISK_HOME")
    if env:
        return env
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, APP_NAME)
    return os.path.join(os.path.expanduser("~"), ".windisk")


def cache_path() -> str:
    return os.path.join(data_dir(), "cache.json")


def actions_log_path() -> str:
    return os.path.join(data_dir(), "actions.log")


class Config:
    def __init__(self, path: str | None = None):
        self.path = path or os.path.join(data_dir(), "config.json")
        self._lock = threading.Lock()
        self.data: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
        try:
            with open(self.path, encoding="utf-8") as f:
                stored = json.load(f)
            if isinstance(stored, dict):
                self.data.update({k: v for k, v in stored.items() if k in DEFAULTS})
        except (OSError, ValueError):
            pass

    def save(self) -> None:
        with self._lock:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)

    def __getitem__(self, k: str) -> Any:
        return self.data.get(k, DEFAULTS.get(k))

    def __setitem__(self, k: str, v: Any) -> None:
        self.data[k] = v
