"""Refresh rate per mode for the BUILT-IN screen only.

Safety rules (each one is tested with a fake display):
- The built-in screen is found with QueryDisplayConfig (documented): the active path whose
  output technology is internal / embedded DisplayPort (eDP) / embedded UDI. External
  monitors are never touched; if the built-in screen is duplicated to another display
  (one source driving both), nothing is changed either.
- Only rates that EnumDisplaySettings lists for the current resolution and colour depth are
  used, and Windows must accept the mode in a test (CDS_TEST) before it is applied.
- Changes are dynamic (ChangeDisplaySettingsEx without CDS_UPDATEREGISTRY): nothing is
  saved, so a restart always brings back your own Windows setting.
- After each change the rate is read back; if it isn't the new rate, the old one is put back.
- Restore point in state.json ("refresh_rate"): your rate before Nitro Modes changed it.
  Quit, Restore and turning the feature off put it back, unless you changed the rate since.
"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

from nitro_core import assert_writes_allowed

log = logging.getLogger("nitro")


class DisplayError(RuntimeError):
    pass


class NoInternalScreen(DisplayError):
    pass


@dataclass(frozen=True)
class Mode:
    width: int
    height: int
    bpp: int
    hz: int


# --------------------------------------------------------------------------- pure helpers

# DISPLAYCONFIG_VIDEO_OUTPUT_TECHNOLOGY values that mean "the laptop's own panel".
INTERNAL_TECH = {
    0x80000000: "internal",
    11: "embedded DisplayPort (eDP)",
    13: "embedded UDI",
}

DISP_CHANGE = {0: "successful", 1: "needs a restart", -1: "failed", -2: "bad mode",
               -3: "not updated", -4: "bad flags", -5: "bad parameter", -6: "bad dual view"}


def pick_internal(paths: Iterable[tuple[object, int]]):
    """paths: (source key, output technology) per active display path.

    Returns the source key of the built-in screen, or raises NoInternalScreen.
    """
    paths = list(paths)
    internal = [src for src, tech in paths if tech in INTERNAL_TECH]
    if not internal:
        raise NoInternalScreen("no active built-in screen (lid closed, or external screen only)")
    if len(set(internal)) > 1:
        raise NoInternalScreen("more than one built-in screen found")
    src = internal[0]
    if sum(1 for s, _ in paths if s == src) > 1:
        raise NoInternalScreen("the built-in screen is duplicated to another display")
    return src


def resolve_rate(want, rates: Iterable[int]) -> Optional[int]:
    """'max' -> highest supported rate; a number -> itself if supported; else None."""
    rates = sorted(set(rates))
    if not rates or want is None:
        return None
    if want == "max":
        return rates[-1]
    return want if want in rates else None


# --------------------------------------------------------------------------- Windows API

class LUID(ctypes.Structure):
    _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]


class DISPLAYCONFIG_RATIONAL(ctypes.Structure):
    _fields_ = [("Numerator", ctypes.c_uint32), ("Denominator", ctypes.c_uint32)]


class DISPLAYCONFIG_PATH_SOURCE_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("statusFlags", ctypes.c_uint32)]


class DISPLAYCONFIG_PATH_TARGET_INFO(ctypes.Structure):
    _fields_ = [("adapterId", LUID), ("id", ctypes.c_uint32), ("modeInfoIdx", ctypes.c_uint32),
                ("outputTechnology", ctypes.c_uint32), ("rotation", ctypes.c_uint32),
                ("scaling", ctypes.c_uint32), ("refreshRate", DISPLAYCONFIG_RATIONAL),
                ("scanLineOrdering", ctypes.c_uint32), ("targetAvailable", wintypes.BOOL),
                ("statusFlags", ctypes.c_uint32)]


class DISPLAYCONFIG_PATH_INFO(ctypes.Structure):
    _fields_ = [("sourceInfo", DISPLAYCONFIG_PATH_SOURCE_INFO),
                ("targetInfo", DISPLAYCONFIG_PATH_TARGET_INFO), ("flags", ctypes.c_uint32)]


MODE_INFO_SIZE = 64   # sizeof(DISPLAYCONFIG_MODE_INFO); only the buffer is needed


class DISPLAYCONFIG_DEVICE_INFO_HEADER(ctypes.Structure):
    _fields_ = [("type", ctypes.c_uint32), ("size", ctypes.c_uint32), ("adapterId", LUID),
                ("id", ctypes.c_uint32)]


class DISPLAYCONFIG_SOURCE_DEVICE_NAME(ctypes.Structure):
    _fields_ = [("header", DISPLAYCONFIG_DEVICE_INFO_HEADER),
                ("viewGdiDeviceName", wintypes.WCHAR * 32)]


class DEVMODEW(ctypes.Structure):
    _fields_ = [("dmDeviceName", wintypes.WCHAR * 32), ("dmSpecVersion", wintypes.WORD),
                ("dmDriverVersion", wintypes.WORD), ("dmSize", wintypes.WORD),
                ("dmDriverExtra", wintypes.WORD), ("dmFields", wintypes.DWORD),
                ("dmPositionX", wintypes.LONG), ("dmPositionY", wintypes.LONG),
                ("dmDisplayOrientation", wintypes.DWORD), ("dmDisplayFixedOutput", wintypes.DWORD),
                ("dmColor", ctypes.c_short), ("dmDuplex", ctypes.c_short),
                ("dmYResolution", ctypes.c_short), ("dmTTOption", ctypes.c_short),
                ("dmCollate", ctypes.c_short), ("dmFormName", wintypes.WCHAR * 32),
                ("dmLogPixels", wintypes.WORD), ("dmBitsPerPel", wintypes.DWORD),
                ("dmPelsWidth", wintypes.DWORD), ("dmPelsHeight", wintypes.DWORD),
                ("dmDisplayFlags", wintypes.DWORD), ("dmDisplayFrequency", wintypes.DWORD),
                ("dmICMMethod", wintypes.DWORD), ("dmICMIntent", wintypes.DWORD),
                ("dmMediaType", wintypes.DWORD), ("dmDitherType", wintypes.DWORD),
                ("dmReserved1", wintypes.DWORD), ("dmReserved2", wintypes.DWORD),
                ("dmPanningWidth", wintypes.DWORD), ("dmPanningHeight", wintypes.DWORD)]


QDC_ONLY_ACTIVE_PATHS = 0x2
DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME = 1
ERROR_INSUFFICIENT_BUFFER = 122
ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
DM_BITSPERPEL, DM_PELSWIDTH, DM_PELSHEIGHT, DM_DISPLAYFREQUENCY = 0x40000, 0x80000, 0x100000, 0x400000
DM_INTERLACED = 0x2
CDS_TEST = 0x2


class Win32Display:
    """The real screen. find_internal/modes/test_rate only read; apply_rate changes the rate."""

    def __init__(self):
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetDisplayConfigBufferSizes.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                                  ctypes.POINTER(ctypes.c_uint32)]
        u.GetDisplayConfigBufferSizes.restype = wintypes.LONG
        u.QueryDisplayConfig.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint32),
                                         ctypes.POINTER(DISPLAYCONFIG_PATH_INFO),
                                         ctypes.POINTER(ctypes.c_uint32), ctypes.c_void_p,
                                         ctypes.c_void_p]
        u.QueryDisplayConfig.restype = wintypes.LONG
        u.DisplayConfigGetDeviceInfo.argtypes = [ctypes.POINTER(DISPLAYCONFIG_DEVICE_INFO_HEADER)]
        u.DisplayConfigGetDeviceInfo.restype = wintypes.LONG
        u.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW)]
        u.EnumDisplaySettingsW.restype = wintypes.BOOL
        u.ChangeDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW),
                                               wintypes.HWND, wintypes.DWORD, ctypes.c_void_p]
        u.ChangeDisplaySettingsExW.restype = wintypes.LONG
        self._u = u

    # -- reading -------------------------------------------------------------
    def _active_paths(self) -> list:
        u = self._u
        for _ in range(5):            # the layout can change between the two calls
            n_paths, n_modes = ctypes.c_uint32(), ctypes.c_uint32()
            rc = u.GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths),
                                               ctypes.byref(n_modes))
            if rc != 0:
                raise DisplayError(f"GetDisplayConfigBufferSizes failed ({rc})")
            paths = (DISPLAYCONFIG_PATH_INFO * max(1, n_paths.value))()
            modes = (ctypes.c_ubyte * (MODE_INFO_SIZE * max(1, n_modes.value)))()
            rc = u.QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, ctypes.byref(n_paths), paths,
                                      ctypes.byref(n_modes), modes, None)
            if rc == 0:
                return list(paths[:n_paths.value])
            if rc != ERROR_INSUFFICIENT_BUFFER:
                raise DisplayError(f"QueryDisplayConfig failed ({rc})")
        raise DisplayError("QueryDisplayConfig kept changing")

    def find_internal(self) -> str:
        """GDI device name of the built-in screen, e.g. \\\\.\\DISPLAY1."""
        paths = self._active_paths()

        def key(p):
            s = p.sourceInfo
            return (s.adapterId.LowPart, s.adapterId.HighPart, s.id)

        src = pick_internal((key(p), p.targetInfo.outputTechnology) for p in paths)
        path = next(p for p in paths if key(p) == src)
        name = DISPLAYCONFIG_SOURCE_DEVICE_NAME()
        name.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME
        name.header.size = ctypes.sizeof(name)
        name.header.adapterId = path.sourceInfo.adapterId
        name.header.id = path.sourceInfo.id
        rc = self._u.DisplayConfigGetDeviceInfo(ctypes.byref(name.header))
        if rc != 0 or not name.viewGdiDeviceName:
            raise DisplayError(f"DisplayConfigGetDeviceInfo failed ({rc})")
        return name.viewGdiDeviceName

    def _devmode(self, device: str, index: int) -> Optional[DEVMODEW]:
        dm = DEVMODEW()
        dm.dmSize = ctypes.sizeof(dm)
        return dm if self._u.EnumDisplaySettingsW(device, index, ctypes.byref(dm)) else None

    def modes(self, device: str) -> tuple[Mode, list[int]]:
        """Current mode and the rates listed for the current resolution and colour depth."""
        cur = self._devmode(device, ENUM_CURRENT_SETTINGS)
        if cur is None:
            raise DisplayError(f"cannot read the current mode of {device}")
        current = Mode(cur.dmPelsWidth, cur.dmPelsHeight, cur.dmBitsPerPel, cur.dmDisplayFrequency)
        rates, i = set(), 0
        while (dm := self._devmode(device, i)) is not None:
            i += 1
            if (dm.dmPelsWidth, dm.dmPelsHeight, dm.dmBitsPerPel) == \
                    (current.width, current.height, current.bpp) and not dm.dmDisplayFlags & DM_INTERLACED \
                    and dm.dmDisplayFrequency > 1:          # 0/1 = "hardware default"
                rates.add(dm.dmDisplayFrequency)
        return current, sorted(rates)

    def _request(self, device: str, hz: int) -> DEVMODEW:
        dm = self._devmode(device, ENUM_CURRENT_SETTINGS)
        if dm is None:
            raise DisplayError(f"cannot read the current mode of {device}")
        dm.dmDisplayFrequency = hz
        dm.dmFields = DM_BITSPERPEL | DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
        return dm

    def test_rate(self, device: str, hz: int) -> int:
        """Ask Windows whether the mode would work (CDS_TEST). Changes nothing."""
        return self._u.ChangeDisplaySettingsExW(device, ctypes.byref(self._request(device, hz)),
                                                None, CDS_TEST, None)

    # -- the only write ----------------------------------------------------------
    def apply_rate(self, device: str, hz: int) -> int:
        """Dynamic change (flags 0: not saved, a restart undoes it). Returns DISP_CHANGE code."""
        assert_writes_allowed(f"change the refresh rate of {device} to {hz} Hz")
        return self._u.ChangeDisplaySettingsExW(device, ctypes.byref(self._request(device, hz)),
                                                None, 0, None)


# --------------------------------------------------------------------------- safe switch

def switch_rate(display, device: str, hz: int, sleep: Callable[[float], None] = time.sleep,
                checks: int = 3) -> int:
    """Switch the built-in screen to hz with every safety check. Returns the old rate.

    Raises DisplayError if the rate isn't listed, Windows rejects it in a test, or it
    doesn't read back afterwards; in the last case the old rate is put back first.
    """
    current, rates = display.modes(device)
    old = current.hz
    if hz not in rates:
        raise DisplayError(f"{hz} Hz is not supported by the built-in screen (supported: "
                           f"{', '.join(map(str, rates)) or 'none'} Hz)")
    if hz == old:
        return old
    code = display.test_rate(device, hz)
    if code != 0:
        raise DisplayError(f"Windows rejected {hz} Hz in a test ({DISP_CHANGE.get(code, code)})")
    code = display.apply_rate(device, hz)
    now = None
    for _ in range(checks if code == 0 else 1):
        now = display.modes(device)[0].hz
        if code == 0 and now == hz:
            log.info("Refresh rate %s: %s Hz -> %s Hz", device, old, hz)
            return old
        sleep(0.3)
    # Didn't take: put the old rate back right away.
    try:
        if display.modes(device)[0].hz != old:
            display.apply_rate(device, old)
    except Exception as e:
        log.error("Could not put %s Hz back: %s", old, e)
    raise DisplayError(f"switch to {hz} Hz did not take ({DISP_CHANGE.get(code, code)}, "
                       f"screen reports {now} Hz); {old} Hz was put back")


# --------------------------------------------------------------------------- per mode

class ModeRefresh:
    """Refresh rate next to a plan switch, with a restore point in state.json:
        "refresh_rate": {"device": "\\\\.\\DISPLAY1", "before": <your rate>, "set": <ours>}
    The screen counts as "still ours" while it shows exactly "set"; then "before" is your
    rate. If you changed the rate since, what's on screen is your rate.
    """

    KEY = "refresh_rate"

    def __init__(self, settings, display, store, sleep: Callable[[float], None] = time.sleep):
        self.settings = settings
        self.display = display
        self.store = store
        self.sleep = sleep
        self._lock = threading.Lock()
        self._closed = False                     # set by put_back(final=True) on Quit / Restore

    def on_switched(self, plan: str) -> None:
        if not self.settings.refresh_enabled:
            return
        with self._lock:
            if self._closed:                     # quitting: never change the rate again
                return
            try:
                self._apply(self.settings.refresh_for(plan))
            except NoInternalScreen as e:
                log.info("Refresh rate left alone: %s", e)
            except Exception as e:
                log.warning("Refresh rate change failed: %s", e)

    def _apply(self, want) -> None:
        device = self.display.find_internal()
        current, rates = self.display.modes(device)
        saved = self.store.load_extra(self.KEY)
        ours = (isinstance(saved, dict) and saved.get("device") == device
                and saved.get("set") == current.hz and isinstance(saved.get("before"), int))
        yours = saved["before"] if ours else current.hz

        if want is None:
            target = yours
        else:
            target = resolve_rate(want, rates)
            if target is None:
                log.warning("Refresh rate %r is not supported by the built-in screen "
                            "(supported: %s Hz); left at %s Hz", want, rates, current.hz)
                return

        if target == yours:                      # back to your own rate
            if ours and current.hz != yours:
                switch_rate(self.display, device, yours, self.sleep)
            if saved is not None:
                self.store.save_extra(self.KEY, None)
            return

        self.store.save_extra(self.KEY, {"device": device, "before": yours, "set": target})
        try:
            switch_rate(self.display, device, target, self.sleep)
        except Exception:
            self.store.save_extra(self.KEY, saved if ours else None)
            raise

    def put_back(self, final: bool = False) -> None:
        """For Quit, Restore and turning the feature off. final=True (Quit / Restore): later
        on_switched calls do nothing, so a switch that was already under way can't undo this."""
        with self._lock:
            if final:
                self._closed = True
            saved = self.store.load_extra(self.KEY)
            if not isinstance(saved, dict):
                return
            try:
                device = self.display.find_internal()
                current, rates = self.display.modes(device)
                before = saved.get("before")
                if (saved.get("device") == device and current.hz == saved.get("set")
                        and isinstance(before, int) and before != current.hz):
                    if before in rates:
                        switch_rate(self.display, device, before, self.sleep)
                        log.info("Refresh rate put back to %s Hz", before)
                    else:
                        log.warning("Refresh rate %s Hz is no longer listed; left at %s Hz",
                                    before, current.hz)
                else:
                    log.info("Refresh rate left at %s Hz (changed since Nitro Modes set it)",
                             current.hz)
                self.store.save_extra(self.KEY, None)
            except Exception as e:
                log.warning("Could not put the refresh rate back: %s", e)
