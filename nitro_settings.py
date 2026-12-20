"""Tunable values in config\\settings.json, with safe defaults.

A missing file, bad JSON or a bad value falls back to the default for that value;
the problem is logged, never fatal. Keys this version doesn't know are kept when
the file is saved again (e.g. after a Settings menu toggle).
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

BRIGHTNESS_MIN = 5   # never dim the screen to (almost) black

DEFAULTS = {
    "notifications": True,                  # "Switched to Battery mode" pop-up
    "brightness": {
        "enabled": True,
        PERFORMANCE: None,                  # None = don't change
        BATTERY: 40,                        # percent
    },
}


def _valid_level(v) -> bool:
    return v is None or (isinstance(v, int) and not isinstance(v, bool)
                         and BRIGHTNESS_MIN <= v <= 100)


def clean(raw) -> tuple[dict, list[str]]:
    """Merge raw file data onto the defaults. Returns (settings, problems)."""
    data = copy.deepcopy(DEFAULTS)
    problems: list[str] = []
    if not isinstance(raw, dict):
        return data, ["the file is not a JSON object"]

    for key, value in raw.items():       # keep unknown keys as they are
        if key not in DEFAULTS:
            data[key] = value

    if "notifications" in raw:
        if isinstance(raw["notifications"], bool):
            data["notifications"] = raw["notifications"]
        else:
            problems.append("notifications must be true or false")

    b = raw.get("brightness")
    if b is not None:
        if not isinstance(b, dict):
            problems.append("brightness must be an object")
        else:
            for key, value in b.items():
                if key == "enabled":
                    if isinstance(value, bool):
                        data["brightness"]["enabled"] = value
                    else:
                        problems.append("brightness.enabled must be true or false")
                elif key in (PERFORMANCE, BATTERY):
                    if _valid_level(value):
                        data["brightness"][key] = value
                    else:
                        problems.append(f"brightness.{key} must be null or a whole number "
                                        f"{BRIGHTNESS_MIN}-100")
                else:
                    data["brightness"][key] = value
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
    def notifications(self) -> bool:
        return self.data["notifications"]

    @property
    def brightness_enabled(self) -> bool:
        return self.data["brightness"]["enabled"]

    def brightness_for(self, plan: str) -> Optional[int]:
        return self.data["brightness"].get(plan)

    # -- toggles from the Settings menu --------------------------------------
    def set_notifications(self, on: bool) -> None:
        self.data["notifications"] = bool(on)
        self.save()

    def set_brightness_enabled(self, on: bool) -> None:
        self.data["brightness"]["enabled"] = bool(on)
        self.save()
