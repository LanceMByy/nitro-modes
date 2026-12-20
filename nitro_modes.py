"""Nitro Modes tray app: Auto / Performance / Battery power plans for the Acer Nitro.

Run:  .venv\\Scripts\\pythonw.exe nitro_modes.py      (no console)
      .venv\\Scripts\\python.exe  nitro_modes.py      (console shows the log too)

Plan switching goes through scripts\\Set-NitroPlan.ps1 (powercfg /setactive, no admin).
Restore and Clean-up start their scripts as admin through a normal UAC prompt.
Log: %APPDATA%\\NitroModes\\app.log
"""

from __future__ import annotations

import ctypes
import json
import logging
import logging.handlers
import os
import subprocess
import sys
import threading
from ctypes import wintypes
from datetime import datetime
from pathlib import Path

import pystray
from PIL import Image, ImageDraw, ImageFont

from cleanup_dialog import format_result, show_cleanup_dialog
from nitro_core import (
    AUTO, BATTERY, CREATE_NO_WINDOW, PERFORMANCE, POLL_SECONDS, PROJECT_DIR, SCRIPTS_DIR,
    ModeController, StateStore, Status, default_state_path, powershell_switcher,
    psutil_power_source,
)

APP_NAME = "Nitro Modes"
DATA_DIR = default_state_path().parent
LOG_DIR = PROJECT_DIR / "logs"
POWERSHELL = "powershell.exe"

log = logging.getLogger("nitro")

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)


# --------------------------------------------------------------------------- logging

def setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(DATA_DIR / "app.log", maxBytes=256_000,
                                              backupCount=2, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if sys.stderr is not None:  # python.exe, not pythonw.exe
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)
    log.setLevel(logging.INFO)


# --------------------------------------------------------------------------- Windows helpers

MB_OK, MB_YESNO, MB_ICONINFO, MB_ICONWARN, MB_ICONERROR = 0x0, 0x4, 0x40, 0x30, 0x10
MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x40000, 0x10000, 6


def message_box(text: str, flags: int = MB_OK | MB_ICONINFO) -> int:
    return user32.MessageBoxW(None, text, APP_NAME, flags | MB_TOPMOST | MB_SETFOREGROUND)


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR), ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE), ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY), ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


SEE_MASK_NOCLOSEPROCESS, SEE_MASK_NOASYNC = 0x40, 0x100
SW_HIDE, SW_SHOWNORMAL = 0, 1
ERROR_CANCELLED = 1223
shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE


def run_elevated(params: str, show: int) -> int | None:
    """Run powershell.exe <params> as admin via the normal UAC prompt and wait.

    Returns the exit code, or None if the UAC prompt was declined.
    """
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC
    info.lpVerb = "runas"
    info.lpFile = POWERSHELL
    info.lpParameters = params
    info.lpDirectory = str(PROJECT_DIR)
    info.nShow = show
    if not shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.get_last_error()
        if err == ERROR_CANCELLED:
            return None
        raise ctypes.WinError(err)
    try:
        kernel32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
        return code.value
    finally:
        kernel32.CloseHandle(info.hProcess)


def ps_file_args(script: Path, *args: str) -> str:
    quoted = " ".join(f'"{a}"' if " " in a or "\\" in a else a for a in args)
    return f'-NoProfile -ExecutionPolicy Bypass -File "{script}" {quoted}'.strip()


def single_instance() -> object | None:
    """Return a mutex handle, or None if another copy is already running."""
    handle = kernel32.CreateMutexW(None, False, "Local\\NitroModesTray")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def startup_shortcut() -> Path:
    buf = ctypes.create_unicode_buffer(260)
    shell32.SHGetFolderPathW(None, 7, None, 0, buf)  # CSIDL_STARTUP
    return Path(buf.value) / f"{APP_NAME}.lnk"


# --------------------------------------------------------------------------- icon

COLORS = {PERFORMANCE: (232, 89, 12), BATTERY: (47, 158, 68), None: (134, 142, 150)}
_icon_cache: dict = {}


def _font(size: int):
    for name in ("segoeuib.ttf", "arialbd.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default(size=size)


def make_icon(status: Status) -> Image.Image:
    """Circle = Auto, rounded square = locked. P / B letter, orange / green; grey on error."""
    if status.paused:
        color, letter = None, "R"
    elif status.error and status.applied is None:
        color, letter = None, "!"
    else:
        color, letter = status.applied, {PERFORMANCE: "P", BATTERY: "B", None: "?"}[status.applied]
    key = (color, letter, status.locked)
    if key not in _icon_cache:
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        fill = COLORS[color]
        if status.locked:
            d.rounded_rectangle((2, 2, 61, 61), radius=12, fill=fill)
        else:
            d.ellipse((2, 2, 61, 61), fill=fill)
        d.text((32, 33), letter, fill="white", font=_font(42), anchor="mm")
        _icon_cache[key] = img
    return _icon_cache[key]


# --------------------------------------------------------------------------- app

class TrayApp:
    def __init__(self):
        self.ctl = ModeController(psutil_power_source, powershell_switcher, StateStore())
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.busy = threading.Lock()          # one Restore / Clean-up at a time
        self._shown = (None, None)
        self.icon = pystray.Icon("NitroModes", make_icon(self.ctl.status()), APP_NAME, self._menu())

    # -- menu ----------------------------------------------------------------
    def _menu(self) -> pystray.Menu:
        def mode_item(label, mode):
            return pystray.MenuItem(label, lambda icon, item: self._choose(mode),
                                    checked=lambda item: self.ctl.status().mode == mode, radio=True)

        return pystray.Menu(
            pystray.MenuItem(lambda item: self.ctl.status().tooltip().split("\n")[0]
                             .replace("Nitro Modes: ", "Now: "), None, enabled=False),
            pystray.Menu.SEPARATOR,
            mode_item("Auto (charger = Performance, battery = Battery)", AUTO),
            mode_item("Performance (locked)", PERFORMANCE),
            mode_item("Battery (locked)", BATTERY),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Start at login", self._toggle_startup,
                             checked=lambda item: startup_shortcut().exists()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Restore original plan...", lambda: self._in_thread(self._restore)),
            pystray.MenuItem("Clean up disk...", lambda: self._in_thread(self._cleanup)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )

    def _choose(self, mode: str) -> None:
        self.ctl.set_mode(mode)
        self.wake.set()               # apply now instead of at the next 3 s poll

    def _toggle_startup(self) -> None:
        flag = "-Disable" if startup_shortcut().exists() else "-Enable"
        r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                            str(SCRIPTS_DIR / "Set-Startup.ps1"), flag],
                           capture_output=True, text=True, timeout=60, creationflags=CREATE_NO_WINDOW)
        out = (r.stdout + r.stderr).strip()
        log.info("Set-Startup %s -> %s", flag, out)
        if r.returncode != 0:
            message_box(f"Could not change Start at login:\n{out}", MB_OK | MB_ICONERROR)
        self.icon.update_menu()

    def _quit(self) -> None:
        log.info("Quit (active plan is left as it is)")
        self.stopping.set()
        self.wake.set()
        self.icon.stop()

    # -- Restore / Clean-up (admin, UAC) ---------------------------------------
    def _in_thread(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _restore(self) -> None:
        if not self.busy.acquire(blocking=False):
            return
        try:
            original = "your original plan"
            try:
                original = f"'{json.loads((PROJECT_DIR / 'backup' / 'original.json').read_text('utf-8'))['Name']}'"
            except (OSError, ValueError, KeyError):
                pass
            if message_box(f"Switch back to {original} and delete the Nitro Performance and "
                           "Nitro Battery plans?\n\nWindows will ask for admin permission. "
                           "Nitro Modes closes when it is done.",
                           MB_YESNO | MB_ICONWARN) != IDYES:
                return
            self.ctl.set_paused(True)        # stop Auto from switching back to a Nitro plan
            self._refresh(self.ctl.status())
            LOG_DIR.mkdir(exist_ok=True)
            logfile = LOG_DIR / f"Restore-Original-{datetime.now():%Y%m%d-%H%M%S}.log"
            log.info("Restore: starting elevated, log %s", logfile)
            code = run_elevated(ps_file_args(SCRIPTS_DIR / "Invoke-Logged.ps1", "-Script",
                                             "Restore-Original.ps1", "-LogFile", str(logfile)), SW_HIDE)
            log.info("Restore: exit code %s", code)
            if code is None:
                message_box("Restore was cancelled at the UAC prompt. Nothing was changed.")
            elif code == 0:
                message_box(f"Restored {original} and deleted the Nitro plans.\n\n"
                            "Nitro Modes will now close. To use it again, recreate the plans "
                            "with scripts\\New-NitroPlans.ps1 (admin).")
                self._quit()
                return
            else:
                message_box(f"Restore failed (exit code {code}).\nDetails: {logfile}",
                            MB_OK | MB_ICONERROR)
            self.ctl.set_paused(False)
            self.wake.set()
        except Exception as e:
            log.exception("Restore error")
            self.ctl.set_paused(False)
            message_box(f"Restore could not start: {e}", MB_OK | MB_ICONERROR)
        finally:
            self.busy.release()

    def _cleanup(self) -> None:
        if not self.busy.acquire(blocking=False):
            return
        try:
            script = SCRIPTS_DIR / "Clean-Nitro.ps1"
            user_temp = str(Path(os.environ["LOCALAPPDATA"]) / "Temp")   # this user's Temp

            # 1. Measure without admin (read-only).
            self.icon.notify("Measuring what can be cleaned...", APP_NAME)
            r = subprocess.run([POWERSHELL, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                str(script), "-Measure", "-UserTemp", user_temp],
                               capture_output=True, text=True, timeout=600,
                               creationflags=CREATE_NO_WINDOW)
            if r.returncode != 0 or not r.stdout.strip():
                raise RuntimeError(f"measuring failed: {(r.stderr or r.stdout).strip()[:300]}")
            measure = json.loads(r.stdout.strip().splitlines()[-1])
            log.info("Clean-up measure: user Temp %s old bytes, Recycle Bin %s bytes, Disk Cleanup %s",
                     measure["UserTemp"]["OldBytes"], measure["RecycleBin"]["Bytes"],
                     measure["DiskCleanup"])

            # 2. Ask: one checkbox per item.
            choice = show_cleanup_dialog(measure)
            if not choice or not choice["items"]:
                log.info("Clean-up: cancelled in dialog")
                return

            # 3. Run elevated with only the chosen items.
            LOG_DIR.mkdir(exist_ok=True)
            result_file = LOG_DIR / f"Clean-Nitro-result-{datetime.now():%Y%m%d-%H%M%S}.json"
            args = ["-UserTemp", user_temp, "-Items", ",".join(choice["items"]),
                    "-ResultFile", str(result_file)]
            if choice["repick"]:
                args.append("-RepickDiskCleanup")
            log.info("Clean-up: starting elevated, items %s, repick %s", choice["items"], choice["repick"])
            code = run_elevated(ps_file_args(script, *args), SW_HIDE)
            log.info("Clean-up: exit code %s", code)
            if code is None:
                message_box("Clean-up was cancelled at the UAC prompt. Nothing was deleted.")
                return

            # 4. Report what was freed.
            try:
                res = json.loads(result_file.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                message_box(f"Clean-up ended (exit code {code}) without a result file.\n"
                            f"See the Clean-Nitro log in {LOG_DIR}", MB_OK | MB_ICONERROR)
                return
            summary = format_result(res)
            log.info("Clean-up result:\n%s", summary)
            message_box(summary, MB_OK | (MB_ICONINFO if code == 0 else MB_ICONWARN))
        except Exception as e:
            log.exception("Clean-up error")
            message_box(f"Clean-up could not start: {e}", MB_OK | MB_ICONERROR)
        finally:
            self.busy.release()

    # -- polling -------------------------------------------------------------
    def _refresh(self, status: Status) -> None:
        img, tip = make_icon(status), status.tooltip()
        if (img, tip) != self._shown:
            self.icon.icon = img
            self.icon.title = tip
            self.icon.update_menu()
            self._shown = (img, tip)

    def _poll_loop(self) -> None:
        while not self.stopping.is_set():
            try:
                self._refresh(self.ctl.tick())
            except Exception:
                log.exception("Poll error")
            self.wake.wait(POLL_SECONDS)
            self.wake.clear()

    def run(self) -> None:
        def setup(icon):
            icon.visible = True
            threading.Thread(target=self._poll_loop, daemon=True).start()
        log.info("Started; saved mode: %s", self.ctl.status().mode)
        self.icon.run(setup=setup)


def main() -> None:
    os.chdir(PROJECT_DIR)
    setup_logging()
    mutex = single_instance()
    if mutex is None:
        message_box("Nitro Modes is already running (see the tray, including hidden icons).")
        return
    try:
        TrayApp().run()
    except Exception:
        log.exception("Fatal error")
        raise


if __name__ == "__main__":
    main()
