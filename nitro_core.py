"""Nitro Modes core logic: mode selection, Auto debounce, state file, plan switching.

No UI here. The power source, clock and plan switcher are injected so the
logic can be unit-tested without touching real power plans.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

log = logging.getLogger("nitro")

AUTO = "auto"
PERFORMANCE = "performance"
BATTERY = "battery"
MODES = (AUTO, PERFORMANCE, BATTERY)

AUTO_RULE = "Auto: charger = Performance, battery = Battery"

POLL_SECONDS = 3.0
DEBOUNCE_SECONDS = 10.0
RETRY_SECONDS = 30.0

PROJECT_DIR = Path(__file__).resolve().parent
SCRIPTS_DIR = PROJECT_DIR / "scripts"


# --------------------------------------------------------------------------- state

def default_state_path() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "NitroModes" / "state.json"


class StateStore:
    """Remembers the last chosen mode (auto / performance / battery) between restarts,
    plus small extras such as restore points ({"mode": ..., "refresh_rate": {...}})."""

    # Keys of removed features: never read back, dropped from the file on the next write.
    OBSOLETE_KEYS = ("brightness",)

    def __init__(self, path: Optional[Path] = None):
        self.path = path or default_state_path()
        self._lock = threading.Lock()

    def _read_raw(self) -> dict:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
            log.warning("Ignoring %s: not a JSON object", self.path)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            log.warning("Could not read %s (%s)", self.path, e)
        return {}

    def _read(self) -> dict:
        return {k: v for k, v in self._read_raw().items() if k not in self.OBSOLETE_KEYS}

    def forget_obsolete(self) -> None:
        """Rewrite the file without keys of removed features (called once at app start)."""
        with self._lock:
            raw = self._read_raw()
            if any(k in raw for k in self.OBSOLETE_KEYS):
                self._write(self._read())
                log.info("Dropped old keys from %s: %s", self.path,
                         [k for k in self.OBSOLETE_KEYS if k in raw])

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def load(self) -> str:
        mode = self._read().get("mode", AUTO)
        if mode in MODES:
            return mode
        log.warning("Ignoring unknown mode %r in %s; using Auto", mode, self.path)
        return AUTO

    def save(self, mode: str) -> None:
        self.save_extra("mode", mode)

    def load_extra(self, key: str):
        return self._read().get(key)

    def save_extra(self, key: str, value) -> None:
        """Store one key, keeping the others. None removes the key."""
        with self._lock:
            data = self._read()
            if value is None:
                data.pop(key, None)
            else:
                data[key] = value
            self._write(data)


# --------------------------------------------------------------------------- power + switching

def psutil_power_source() -> Optional[bool]:
    """True = on charger, False = on battery, None = unknown.

    A machine with no battery reports as plugged in.
    """
    import psutil

    batt = psutil.sensors_battery()
    if batt is None:
        return True
    return batt.power_plugged


CREATE_NO_WINDOW = 0x08000000

# Read-only mode: every test run sets NITRO_READ_ONLY=1 (tests\guard.py). Each place that
# could change the real system checks it first, and child PowerShell scripts inherit it.
READ_ONLY_ENV = "NITRO_READ_ONLY"


class ReadOnlyError(RuntimeError):
    pass


def assert_writes_allowed(what: str) -> None:
    if os.environ.get(READ_ONLY_ENV) == "1":
        raise ReadOnlyError(f"Read-only mode ({READ_ONLY_ENV}=1): refused to {what}")


def powershell_switcher(plan: str) -> None:
    """Activate 'performance' or 'battery' via scripts\\Set-NitroPlan.ps1 (powercfg /setactive)."""
    assert_writes_allowed(f"switch the power plan to {plan}")
    script = SCRIPTS_DIR / "Set-NitroPlan.ps1"
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(script), "-Mode", plan.capitalize()],
        capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW,
    )
    out = (result.stdout + result.stderr).strip()
    if result.returncode != 0:
        # Keep the first line of PowerShell's error; that is the useful part.
        raise RuntimeError(out.splitlines()[0] if out else f"exit code {result.returncode}")
    log.info("Set-NitroPlan %s: %s", plan, out)


# --------------------------------------------------------------------------- controller

@dataclass(frozen=True)
class Status:
    mode: str                     # auto / performance / battery (what the user chose)
    applied: Optional[str]        # performance / battery, the plan we last activated; None = none yet
    plugged: Optional[bool]       # last power reading
    pending: Optional[str]        # plan Auto will switch to once the debounce ends
    pending_in: float             # seconds until that switch
    error: Optional[str]          # last switch error, if the last attempt failed
    paused: bool                  # True while Restore runs: no switching at all

    @property
    def locked(self) -> bool:
        return self.mode != AUTO

    def tooltip(self) -> str:
        names = {PERFORMANCE: "Performance", BATTERY: "Battery", None: "no plan set"}
        if self.paused:
            return "Nitro Modes: paused (restoring original plan)"
        head = f"Nitro Modes: {names[self.applied]}"
        if self.locked:
            lines = [f"{head} (locked)"]
        else:
            power = {True: "on charger", False: "on battery", None: "power unknown"}[self.plugged]
            lines = [f"{head} (Auto, {power})"]
        if self.error:
            lines.append(f"Switch failed: {self.error}")
        elif self.pending:
            lines.append(f"Switching to {names[self.pending]} in {max(0, round(self.pending_in))}s")
        if not self.locked:
            lines.append(AUTO_RULE)   # last, so the 127-char cut drops it before anything important
        return "\n".join(lines)[:127]  # Windows tray tooltip limit


class ModeController:
    """Decides which plan should be active and switches only when needed.

    - Auto: charger -> Performance, battery -> Battery, after the power state
      has been stable for `debounce` seconds. No wait at startup or when the
      user picks Auto.
    - Performance / Battery: locked; applied immediately, charger ignored.
    - The switcher is called only when the wanted plan differs from the one
      last applied. After a failed switch it waits `retry` seconds.
    """

    def __init__(
        self,
        power_source: Callable[[], Optional[bool]],
        switcher: Callable[[str], None],
        store: StateStore,
        clock: Callable[[], float] = time.monotonic,
        debounce: float = DEBOUNCE_SECONDS,
        retry: float = RETRY_SECONDS,
    ):
        self._power = power_source
        self._switch = switcher
        self._store = store
        self._clock = clock
        self._debounce = debounce
        self._retry = retry
        self._lock = threading.RLock()

        self._mode = store.load()
        self._applied: Optional[str] = None
        self._plugged: Optional[bool] = None
        self._changed_at: Optional[float] = None   # when the last power change was seen
        self._retry_at: Optional[float] = None
        self._error: Optional[str] = None
        self._paused = False

    # -- user actions ------------------------------------------------------
    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(mode)
        with self._lock:
            self._mode = mode
            self._changed_at = None   # a user choice applies now, no debounce
            self._retry_at = None
            self._store.save(mode)
            log.info("Mode set to %s", mode)

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused

    # -- polling -------------------------------------------------------------
    def tick(self) -> Status:
        """Read power, decide, switch if needed. Call every POLL_SECONDS."""
        with self._lock:
            now = self._clock()
            try:
                plugged = self._power()
            except Exception as e:  # a bad reading must not kill the loop
                log.warning("Power read failed: %s", e)
                plugged = None

            if plugged is not None and plugged != self._plugged:
                if self._plugged is not None:      # a real change, not the first reading
                    self._changed_at = now
                    log.info("Power changed: %s", "charger" if plugged else "battery")
                self._plugged = plugged

            wanted = self._wanted()
            if self._paused or wanted is None or wanted == self._applied:
                return self._status(now, wanted)

            if self._mode == AUTO and self._changed_at is not None \
                    and now - self._changed_at < self._debounce:
                return self._status(now, wanted)       # still settling

            if self._retry_at is not None and now < self._retry_at:
                return self._status(now, wanted)       # back off after a failure

            try:
                self._switch(wanted)
            except Exception as e:
                self._error = str(e) or e.__class__.__name__
                self._retry_at = now + self._retry
                log.error("Switch to %s failed: %s", wanted, self._error)
            else:
                log.info("Switched to %s (mode %s)", wanted, self._mode)
                self._applied = wanted
                self._error = None
                self._retry_at = None
                self._changed_at = None
            return self._status(now, wanted)

    def status(self) -> Status:
        with self._lock:
            return self._status(self._clock(), self._wanted())

    # -- helpers -------------------------------------------------------------
    def _wanted(self) -> Optional[str]:
        if self._mode != AUTO:
            return self._mode
        if self._plugged is None:
            return None            # no reading yet: do nothing
        return PERFORMANCE if self._plugged else BATTERY

    def _status(self, now: float, wanted: Optional[str]) -> Status:
        pending, pending_in = None, 0.0
        if (not self._paused and self._mode == AUTO and wanted and wanted != self._applied
                and self._changed_at is not None and self._error is None):
            pending = wanted
            pending_in = self._debounce - (now - self._changed_at)
        return Status(self._mode, self._applied, self._plugged, pending, pending_in,
                      self._error, self._paused)
