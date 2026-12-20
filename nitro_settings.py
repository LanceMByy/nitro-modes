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

from nitro_core import BATTERY, PERFORMANCE, PROJECT_DIR

log = logging.getLogger("nitro")

SETTINGS_PATH = PROJECT_DIR / "config" / "settings.json"

DEFAULTS = {
    "refresh_rate": {                       # built-in screen only
        "enabled": True,
        PERFORMANCE: "max",                 # "max" = highest rate Windows lists (165 Hz here)
        BATTERY: 60,                        # Hz; used only if Windows lists it
    },
}

OBSOLETE = ("notifications", "brightness")  # removed features: dropped from the file on save

RATE_MIN, RATE_MAX = 24, 1000


def _valid_rate(v) -> bool:
    return v is None or v == "max" or (isinstance(v, int) and not isinstance(v, bool)
                                       and RATE_MIN <= v <= RATE_MAX)


def clean(raw) -> tuple[dict, list[str]]:
    """Merge raw file data onto the defaults. Returns (settings, problems)."""
    data = copy.deepcopy(DEFAULTS)
    problems: list[str] = []
    if not isinstance(raw, dict):
        return data, ["the file is not a JSON object"]

    for key, value in raw.items():       # keep unknown keys as they are
        if key not in DEFAULTS and key not in OBSOLETE:
            data[key] = value

    r = raw.get("refresh_rate")
    if r is not None:
        if not isinstance(r, dict):
            problems.append("refresh_rate must be an object")
        else:
            for key, value in r.items():
                if key == "enabled":
                    if isinstance(value, bool):
                        data["refresh_rate"]["enabled"] = value
                    else:
                        problems.append("refresh_rate.enabled must be true or false")
                elif key in (PERFORMANCE, BATTERY):
                    if _valid_rate(value):
                        data["refresh_rate"][key] = value
                    else:
                        problems.append(f'refresh_rate.{key} must be null, "max" or a whole '
                                        f"number {RATE_MIN}-{RATE_MAX}")
                else:
                    data["refresh_rate"][key] = value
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

    # -- values ------------------------------------------------------------------
    @property
    def refresh_enabled(self) -> bool:
        return self.data["refresh_rate"]["enabled"]

    def refresh_for(self, plan: str):
        """'max', a number of Hz, or None (= your own rate)."""
        return self.data["refresh_rate"].get(plan)

    # -- toggles from the Settings menu --------------------------------------
    def set_refresh_enabled(self, on: bool) -> None:
        self.data["refresh_rate"]["enabled"] = bool(on)
        self.save()
