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
from tray_menu import build_menu, quit_question, restore_confirm_text
from nitro_core import (
    BATTERY, CREATE_NO_WINDOW, PERFORMANCE, POLL_SECONDS, PROJECT_DIR, SCRIPTS_DIR,
    ModeController, StateStore, Status, assert_writes_allowed, default_state_path,
    powershell_switcher, psutil_power_source,
)
from display import ModeRefresh, Win32Display
from nitro_settings import Settings
from power_extras import (
    BatteryHealth, battery_line, query_energy_saver,
    read_battery_info, set_energy_saver,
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
    logging.getLogger("pystray").addHandler(fh)   # pystray's own errors, e.g. in a menu click
    if sys.stderr is not None:  # python.exe, not pythonw.exe
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        log.addHandler(sh)
    log.setLevel(logging.INFO)
    # Errors that Python only prints to the console (such as "Exception ignored on calling
    # ctypes callback function: <function _dispatcher ...>") go to app.log too.
    sys.unraisablehook = _log_unraisable
    threading.excepthook = _log_thread_error


def _log_unraisable(u) -> None:
    log.error("Unhandled error in %r%s", u.object, f" ({u.err_msg})" if u.err_msg else "",
              exc_info=(u.exc_type, u.exc_value, u.exc_traceback))


def _log_thread_error(a) -> None:
    log.error("Unhandled error in thread %s", a.thread.name if a.thread else "?",
              exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


# --------------------------------------------------------------------------- Windows helpers

MB_OK, MB_YESNO, MB_ICONINFO, MB_ICONWARN, MB_ICONERROR = 0x0, 0x4, 0x40, 0x30, 0x10
MB_ICONQUESTION, MB_DEFBUTTON2 = 0x20, 0x100   # DEFBUTTON2 = "No" is the default in Yes/No
MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x40000, 0x10000, 6


# The thread that runs pystray's message loop (set in TrayApp.run). Menu clicks are handled
# on it, inside the tray menu's own message handling. A message box opened right there
# shows up but never gets mouse clicks (it froze on Quit), and blocking this thread stalls
# the tray. So every menu action that may ask something or take time goes to a worker
# thread (TrayApp._in_thread); message_box refuses this thread as a safety net.
_tray_thread: threading.Thread | None = None


def message_box(text: str, flags: int = MB_OK | MB_ICONINFO) -> int:
    """Shows a message box and waits for the answer. Returns 0 (= not Yes) without
    waiting if called on the tray thread; the box is then shown from a worker thread."""
    if _tray_thread is not None and threading.current_thread() is _tray_thread:
        log.error("message_box called on the tray thread (bug); shown from a worker thread "
                  "instead and treated as 'No': %s", text.splitlines()[0][:80])
        threading.Thread(target=message_box, args=(text, flags), daemon=True).start()
        return 0
    return user32.MessageBoxW(None, text, APP_NAME, flags | MB_TOPMOST | MB_SETFOREGROUND)


def show_message(text: str, flags: int = MB_OK | MB_ICONINFO) -> None:
    """Message box without waiting for it: for notices from code that may run on the
    tray thread."""
    threading.Thread(target=message_box, args=(text, flags), daemon=True).start()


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

# Console events (python.exe only): Ctrl+C, Ctrl+Break, closing the console window,
# log off, shut down. Handled like Quit so the refresh rate is put back first.
CTRL_EVENTS = {0: "Ctrl+C", 1: "Ctrl+Break", 2: "console window closed", 5: "log off", 6: "shut down"}
PHANDLER_ROUTINE = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
kernel32.SetConsoleCtrlHandler.argtypes = [PHANDLER_ROUTINE, wintypes.BOOL]


def run_elevated(params: str, show: int) -> int | None:
    """Run powershell.exe <params> as admin via the normal UAC prompt and wait.

    Returns the exit code, or None if the UAC prompt was declined.
    """
    assert_writes_allowed(f"start an admin PowerShell ({params[:80]})")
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
        self.store = StateStore()
        self.store.forget_obsolete()                  # e.g. the old brightness restore point
        self.settings = Settings()
        self.refresh = ModeRefresh(self.settings, Win32Display(), self.store)
        self.health = BatteryHealth(DATA_DIR / "battery-report.xml")
        self._switches: list[str] = []                # filled by _switch during tick()
        self._battery: str | None = None              # battery menu line
        self._saver: bool | None = None               # Energy saver in Battery mode (from the plan)
        self.ctl = ModeController(psutil_power_source, self._switch, self.store)
        self.wake = threading.Event()
        self.stopping = threading.Event()
        self.busy = threading.Lock()          # one Restore / Clean-up at a time
        self._asking = threading.Lock()       # one "Quit anyway?" question at a time
        self._console_handler = PHANDLER_ROUTINE(self._on_console_event)   # kept alive here
        self._shown = (None, None, None)
        self.icon = pystray.Icon("NitroModes", make_icon(self.ctl.status()), APP_NAME, build_menu(self))

    def _switch(self, plan: str) -> None:
        """Plan switcher for the controller; the refresh rate follows after tick(),
        outside the controller's lock."""
        powershell_switcher(plan)
        self._switches.append(plan)

    # -- menu actions (layout lives in tray_menu.py) --------------------------
    def status(self) -> Status:
        return self.ctl.status()

    def toggle_refresh(self) -> None:
        on = not self.settings.refresh_enabled
        if not self._save_setting(self.settings.set_refresh_enabled, on):
            return
        applied = self.ctl.status().applied
        if on and applied:
            self._in_thread(lambda: self.refresh.on_switched(applied))
        elif not on:
            self._in_thread(self.refresh.put_back)

    def _save_setting(self, setter, value) -> bool:
        try:
            setter(value)
            return True
        except OSError as e:
            log.exception("Could not save settings")
            show_message(f"Could not save {self.settings.path}:\n{e}", MB_OK | MB_ICONERROR)
            return False
        finally:
            self.icon.update_menu()

    def battery_line(self) -> str | None:
        return self._battery

    def energy_saver_enabled(self) -> bool | None:
        return self._saver

    def toggle_energy_saver(self) -> None:
        self._in_thread(self._toggle_energy_saver)

    def _toggle_energy_saver(self) -> None:
        want = self._saver is not True
        try:
            log.info("Energy saver in Battery mode -> %s: %s", want, set_energy_saver(want))
        except Exception as e:
            log.exception("Energy saver change failed")
            message_box(f"Could not change the Energy saver setting:\n{e}", MB_OK | MB_ICONERROR)
        self._load_saver()

    def _load_saver(self) -> None:
        self._saver = query_energy_saver()
        self.icon.update_menu()

    def choose(self, mode: str) -> None:
        self.ctl.set_mode(mode)
        self.wake.set()               # apply now instead of at the next 3 s poll

    def startup_enabled(self) -> bool:
        return startup_shortcut().exists()

    def open_logs(self) -> None:
        for folder in (DATA_DIR, LOG_DIR):
            folder.mkdir(parents=True, exist_ok=True)
            os.startfile(folder)

    def cleanup(self) -> None:
        self._in_thread(self._cleanup)

    def restore(self) -> None:
        self._in_thread(self._restore)

    def quit(self) -> None:
        self._in_thread(self._quit)           # never ask on the tray thread (it froze there)

    def _quit(self) -> None:
        if not self._asking.acquire(blocking=False):
            return                            # the question is already open
        try:
            question = quit_question(self.ctl.status())
            if question and message_box(question, MB_YESNO | MB_ICONQUESTION | MB_DEFBUTTON2) != IDYES:
                return
            self._stop()
        finally:
            self._asking.release()

    def toggle_startup(self) -> None:
        self._in_thread(self._toggle_startup)  # runs PowerShell, may show an error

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

    def _stop(self) -> None:
        log.info("Quit (active plan is left as it is)")
        self.stopping.set()
        self.wake.set()
        # Built-in screen's refresh rate, if Nitro Modes changed it; final: no change after this.
        self.refresh.put_back(final=True)
        self.icon.stop()

    def _on_console_event(self, event: int) -> bool:
        """Ctrl+C / closing the console window etc.: quit cleanly, putting the refresh rate
        back. Windows ends the process soon after this returns for 'closed'."""
        log.info("Stopping: %s", CTRL_EVENTS.get(event, f"console event {event}"))
        try:
            self._stop()
        except Exception:
            log.exception("Stop after console event failed")
        return True                   # handled: no KeyboardInterrupt inside the tray loop

    # -- Restore / Clean-up (admin, UAC) ---------------------------------------
    def _in_thread(self, fn) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _restore(self) -> None:
        if not self.busy.acquire(blocking=False):
            return
        try:
            original = "original"
            try:
                # PowerShell wrote it as UTF-8 with BOM, hence utf-8-sig.
                original = json.loads((PROJECT_DIR / 'backup' / 'original.json').read_text('utf-8-sig'))['Name']
            except (OSError, ValueError, KeyError):
                pass
            if message_box(restore_confirm_text(original),
                           MB_YESNO | MB_ICONWARN | MB_DEFBUTTON2) != IDYES:
                return
            self.ctl.set_paused(True)        # stop Auto from switching back to a Nitro plan
            self._refresh(self.ctl.status())
            LOG_DIR.mkdir(exist_ok=True)
            logfile = LOG_DIR / f"Restore-Original-{datetime.now():%Y%m%d-%H%M%S}.log"
            log.info("Undo all changes: starting elevated, log %s", logfile)
            code = run_elevated(ps_file_args(SCRIPTS_DIR / "Invoke-Logged.ps1", "-Script",
                                             "Restore-Original.ps1", "-LogFile", str(logfile)), SW_HIDE)
            log.info("Undo all changes: exit code %s", code)
            if code is None:
                message_box("Undo was cancelled at the admin prompt. Nothing was changed.")
            elif code == 0:
                message_box(f"Switched back to the {original} plan and deleted both Nitro plans.\n\n"
                            "Nitro Modes will now put the refresh rate back and close. To use it "
                            "again, run scripts\\New-NitroPlans.ps1 in an admin PowerShell.")
                self._stop()                 # puts the refresh rate back; no "Quit anyway?"
                return
            else:
                message_box(f"Undo all changes failed (exit code {code}). Nitro Modes keeps "
                            f"running.\nDetails: {logfile}", MB_OK | MB_ICONERROR)
            self.ctl.set_paused(False)
            self.wake.set()
        except Exception as e:
            log.exception("Undo all changes: error")
            self.ctl.set_paused(False)
            message_box(f"Undo all changes could not start: {e}", MB_OK | MB_ICONERROR)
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
        if (img, tip, self._battery) != self._shown:
            self.icon.icon = img
            self.icon.title = tip
            self.icon.update_menu()
            self._shown = (img, tip, self._battery)

    def _poll_loop(self) -> None:
        self._in_thread(self._load_saver)
        while not self.stopping.is_set():
            try:
                status = self.ctl.tick()
                switches, self._switches = self._switches, []
                for plan in switches:
                    if self.stopping.is_set():
                        break
                    self.refresh.on_switched(plan)
                if self.health.claim():
                    self._in_thread(self.health.refresh)
                self._battery = battery_line(read_battery_info(self.health.value))
                self._refresh(status)
            except Exception:
                log.exception("Poll error")
            self.wake.wait(POLL_SECONDS)
            self.wake.clear()

    def run(self) -> None:
        global _tray_thread

        def setup(icon):
            icon.visible = True
            threading.Thread(target=self._poll_loop, daemon=True).start()
        log.info("Started; saved mode: %s", self.ctl.status().mode)
        kernel32.SetConsoleCtrlHandler(self._console_handler, True)
        _tray_thread = threading.current_thread()     # icon.run() runs its loop right here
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
