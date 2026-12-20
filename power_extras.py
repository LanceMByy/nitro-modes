"""Battery status and Energy saver.

Windows access is kept in small functions/classes so the logic can be tested with fakes:
- battery status: GetSystemPowerStatus (documented Win32 call, no admin)
- battery health: `powercfg /batteryreport /xml` (no admin), design vs full-charge capacity
- Energy saver:   scripts\\Set-EnergySaver.ps1 (the Nitro plans' own ESBATTTHRESHOLD value)
"""

from __future__ import annotations

import ctypes
import json
import logging
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from nitro_core import CREATE_NO_WINDOW, SCRIPTS_DIR, assert_writes_allowed

log = logging.getLogger("nitro")


def run_ps(script: str, *args: str, timeout: int = 60) -> str:
    """Run scripts\\<script> without a window; return stdout, raise on a nonzero exit."""
    r = subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
                        "-File", str(SCRIPTS_DIR / script), *args],
                       capture_output=True, text=True, timeout=timeout,
                       creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip()
        raise RuntimeError(err.splitlines()[0] if err else f"{script} exit code {r.returncode}")
    return r.stdout


# --------------------------------------------------------------------------- battery status

@dataclass(frozen=True)
class BatteryInfo:
    percent: int
    plugged: bool
    charging: bool
    secsleft: Optional[int]     # None = unknown (or on the charger)
    saver: bool                 # Energy saver is on right now
    health: Optional[int] = None  # full-charge capacity as % of design capacity


def fmt_time_left(secs: int) -> str:
    hours, mins = divmod(round(secs / 60), 60)
    return f"{hours} h {mins} min left" if hours else f"{mins} min left"


def battery_line(info: Optional[BatteryInfo]) -> Optional[str]:
    """Menu line like 'Battery 87% · 2 h 10 min left · health 73%'. None = no battery."""
    if info is None:
        return None
    parts = [f"Battery {info.percent}%"]
    if info.plugged:
        parts.append("charging" if info.charging else "plugged in")
    elif info.secsleft is not None:
        parts.append(fmt_time_left(info.secsleft))
    else:
        parts.append("estimating…")      # Windows has no estimate yet (just unplugged)
    if info.health is not None:
        parts.append(f"health {info.health}%")
    if info.saver:
        parts.append("Energy saver on")
    return " · ".join(parts)


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]


def battery_info_from(ac: int, flag: int, percent: int, status_flag: int, life: int,
                      health: Optional[int]) -> Optional[BatteryInfo]:
    """Turn raw SYSTEM_POWER_STATUS fields into BatteryInfo (None = no battery / unknown)."""
    ac, flag, percent, status_flag = ac & 0xFF, flag & 0xFF, percent & 0xFF, status_flag & 0xFF
    if flag == 255 or flag & 128 or percent == 255:      # unknown status / no system battery
        return None
    secsleft = None if life in (0xFFFFFFFF, -1) else life
    return BatteryInfo(percent=percent, plugged=(ac == 1), charging=bool(flag & 8),
                       secsleft=secsleft, saver=(status_flag == 1), health=health)


def read_battery_info(health: Optional[int] = None) -> Optional[BatteryInfo]:
    sps = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return None
    return battery_info_from(sps.ACLineStatus, sps.BatteryFlag, sps.BatteryLifePercent,
                             sps.SystemStatusFlag, sps.BatteryLifeTime, health)


# --------------------------------------------------------------------------- battery health

def parse_battery_report(xml_bytes: bytes) -> Optional[int]:
    """Health % from a `powercfg /batteryreport /xml` file: full-charge / design capacity."""
    root = ET.fromstring(xml_bytes)
    design = full = 0
    for b in root.iterfind(".//{*}Batteries/{*}Battery"):
        try:
            design += int(b.findtext("{*}DesignCapacity") or 0)
            full += int(b.findtext("{*}FullChargeCapacity") or 0)
        except ValueError:
            return None
    if design <= 0 or full <= 0:
        return None
    return round(100 * full / design)


def write_battery_report(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["powercfg.exe", "/batteryreport", "/xml", "/output", str(path)],
                       capture_output=True, text=True, timeout=120, creationflags=CREATE_NO_WINDOW)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"exit code {r.returncode}")


class BatteryHealth:
    """Reads health at start and then once a day (the report takes a few seconds)."""

    REFRESH_SECONDS = 24 * 3600
    RETRY_SECONDS = 3600

    def __init__(self, report_path: Path, writer: Callable[[Path], None] = write_battery_report,
                 clock: Callable[[], float] = time.monotonic):
        self.path = report_path
        self._write = writer
        self._clock = clock
        self.value: Optional[int] = None
        self._next = 0.0
        self._busy = False
        self._lock = threading.Lock()

    def claim(self) -> bool:
        """True (and marks a refresh as running) if a refresh is due and none is running."""
        with self._lock:
            if self._busy or self._clock() < self._next:
                return False
            self._busy = True
            return True

    def refresh(self) -> None:
        """Blocking; the app calls it from a background thread after claim()."""
        self._busy = True
        try:
            self._write(self.path)
            value = parse_battery_report(self.path.read_bytes())
            if value is None:
                raise ValueError("no design/full-charge capacity in the report")
            self.value = value
            self._next = self._clock() + self.REFRESH_SECONDS
            log.info("Battery health: %s%%", value)
        except Exception as e:
            self._next = self._clock() + self.RETRY_SECONDS
            log.warning("Battery health not available: %s", e)
        finally:
            self._busy = False


# --------------------------------------------------------------------------- Energy saver

def query_energy_saver() -> Optional[bool]:
    """True if the Nitro Battery plan turns Energy saver on at 100% (= always on battery)."""
    try:
        data = json.loads(run_ps("Set-EnergySaver.ps1", "-Query").strip().splitlines()[-1])
        return data.get("Battery") == 100
    except Exception as e:
        log.warning("Energy saver query failed: %s", e)
        return None


def set_energy_saver(on: bool) -> str:
    """Change the Nitro plans' Energy saver level (no admin needed here). Raises on failure."""
    assert_writes_allowed("change the Energy saver level of the Nitro plans")
    return run_ps("Set-EnergySaver.ps1", *([] if on else ["-Off"])).strip()
