"""Tunable values in config\\settings.json, with safe defaults.

A missing file, bad JSON or a bad value falls back to the default for that value;
the problem is logged, never fatal. Keys this version doesn't know are kept when
the file is saved again (e.g. after a Settings menu toggle); keys of removed
features are dropped.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import threading
from pathlib import Path
from typing import Optional

from nitro_core import PROJECT_DIR

log = logging.getLogger("nitro")

SETTINGS_PATH = PROJECT_DIR / "config" / "settings.json"

DEFAULTS: dict = {}

OBSOLETE = ("notifications", "brightness")  # removed features: dropped from the file on save


def clean(raw) -> tuple[dict, list[str]]:
    """Merge raw file data onto the defaults. Returns (settings, problems)."""
    data = copy.deepcopy(DEFAULTS)
    problems: list[str] = []
    if not isinstance(raw, dict):
        return data, ["the file is not a JSON object"]

    for key, value in raw.items():       # keep unknown keys as they are
        if key not in DEFAULTS and key not in OBSOLETE:
            data[key] = value
    return data, problems


class Settings:
    def __init__(self, path: Optional[Path] = None):
        self.path = path or SETTINGS_PATH
        self._lock = threading.Lock()
        self.data, self.problems = self._load()
        for p in self.problems:
            log.warning("settings.json: %s (using the default)", p)

    def _load(self) -> tuple[dict, list[str]]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return copy.deepcopy(DEFAULTS), []
        except (OSError, ValueError) as e:
            return copy.deepcopy(DEFAULTS), [f"could not read it ({e})"]
        return clean(raw)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data, indent=2) + "\n", encoding="utf-8")
            os.replace(tmp, self.path)
