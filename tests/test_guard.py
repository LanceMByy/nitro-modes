"""The read-only guard: tests can't change real power plans, the screen or Energy saver.

Each check is built so that even a broken guard would change nothing on this PC
(no real switch happens: the subprocess layer would still block it)."""

import guard  # noqa: F401  (must stay first)

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))

import nitro_modes  # noqa: E402
from nitro_core import (  # noqa: E402
    AUTO, ModeController, ReadOnlyError, StateStore, powershell_switcher,
)
from display import Mode, ModeRefresh, Win32Display  # noqa: E402
from power_extras import set_energy_saver  # noqa: E402
from refresh_check import run_check  # noqa: E402


class _Settings:
    refresh_enabled = True

    def refresh_for(self, plan):
        return {"performance": "max", "battery": 60}[plan]


class _MemoryStore:
    def __init__(self):
        self.data = {}

    def load_extra(self, key):
        return self.data.get(key)

    def save_extra(self, key, value):
        if value is None:
            self.data.pop(key, None)
        else:
            self.data[key] = value

PROJECT_MODULES = ("nitro_core", "nitro_modes", "nitro_settings", "power_extras",
                   "tray_menu", "cleanup_dialog", "display", "refresh_check")


class GuardTest(unittest.TestCase):
    def test_read_only_mode_is_on(self):
        self.assertEqual(os.environ.get("NITRO_READ_ONLY"), "1")

    def test_app_write_points_refuse(self):
        with self.assertRaises(ReadOnlyError):
            powershell_switcher("battery")
        with self.assertRaises(ReadOnlyError):
            set_energy_saver(True)
        with self.assertRaises(ReadOnlyError):
            set_energy_saver(False)
        with self.assertRaises(ReadOnlyError):
            nitro_modes.run_elevated("-File Restore-Original.ps1", 0)
        with self.assertRaises(ReadOnlyError):     # refuses before any Windows call
            Win32Display().apply_rate(r"\\.\DISPLAY1", 60)

    def test_app_and_revert_check_cannot_change_the_real_refresh_rate(self):
        app_refresh = ModeRefresh(_Settings(), Win32Display(), _MemoryStore())
        with mock.patch.object(Win32Display, "find_internal", return_value=r"\\.\DISPLAY1"), \
             mock.patch.object(Win32Display, "modes", return_value=(Mode(2560, 1440, 32, 165), [60, 165])), \
             mock.patch.object(Win32Display, "test_rate", return_value=0), \
             mock.patch.object(Win32Display, "_request", side_effect=AssertionError("no DEVMODE for writes")):
            app_refresh.on_switched("battery")         # logged, not raised: refused
            self.assertEqual(app_refresh.store.data, {})   # no restore point left behind
            with self.assertRaises(ReadOnlyError):
                run_check(Win32Display(), lambda *a: True, 60, sleep=lambda s: None)

    def test_controller_with_real_switcher_never_switches(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = StateStore(Path(tmp) / "state.json")
            store.save(AUTO)
            ctl = ModeController(lambda: True, powershell_switcher, store)
            s = ctl.tick()
            self.assertIsNone(s.applied)
            self.assertIn("Read-only mode", s.error)

    def test_power_commands_cannot_start(self):
        for cmd in (["powercfg", "/list"],                     # even reading is blocked here
                    ["powercfg.exe", "/setactive", "00000000-0000-0000-0000-000000000000"],
                    ["powershell.exe", "-File", "Set-EnergySaver.ps1"],
                    "powershell -Command Get-Date",
                    ["pwsh", "-v"],
                    ["cleanmgr", "/sagerun:77"]):
            with self.assertRaises(guard.BlockedCommand, msg=str(cmd)):
                subprocess.run(cmd, capture_output=True)
        with self.assertRaises(guard.BlockedCommand):
            subprocess.run(["anything"], executable=r"C:\Windows\System32\powercfg.exe")
        with self.assertRaises(guard.BlockedCommand):
            os.system("powercfg /list")

    def test_other_commands_still_work(self):
        r = subprocess.run([sys.executable, "-c", "print(42)"], capture_output=True, text=True)
        self.assertEqual(r.stdout.strip(), "42")

    def test_app_cannot_change_brightness_at_all(self):
        """The brightness feature was removed: no app file may call a brightness API.
        The saved display brightness setting may be named in one place only: the carry-over
        step Copy-PlanBrightness in NitroCommon.ps1, which copies the current plan's saved
        level into the plan being switched to (powercfg), so a switch keeps your brightness."""
        root = TESTS.parent
        py = list(root.glob("*.py"))
        ps = list((root / "scripts").glob("*.ps1"))
        self.assertFalse((root / "scripts" / "Brightness.ps1").exists())
        for path in py + ps:
            text = path.read_text(encoding="utf-8-sig")
            for api in ("WmiSetBrightness", "WmiMonitorBrightness", "SetMonitorBrightness"):
                self.assertNotIn(api, text, f"{path.name} mentions {api}")
            self.assertIsNone(re.search(r"(?<![\w-])Brightness\.ps1", text),   # the old script
                              f"{path.name} mentions Brightness.ps1")
        for path in py:                           # the app never touches brightness settings
            text = path.read_text(encoding="utf-8-sig")
            for name in ("VIDEONORMALLEVEL", "aded5e82", "ESBRIGHTNESS", "Sync-PlanBrightness",
                         "Sync-NitroBrightness", "Copy-PlanBrightness"):
                self.assertNotIn(name, text, f"{path.name} mentions {name}")
        hits = []
        for path in ps:                           # the setting's alias or its GUID
            text = path.read_text(encoding="utf-8-sig")
            hits += [(path.name, m.start(), text) for m in
                     re.finditer(r"VIDEONORMALLEVEL|aded5e82-b909-4619-9949-f5d71dac0bcb", text, re.I)]
        self.assertEqual(len(hits), 1, [h[:2] for h in hits])
        name, at, text = hits[0]
        self.assertEqual(name, "NitroCommon.ps1")
        start = text.index("function Copy-PlanBrightness")
        nxt = text.find("\nfunction ", start + 1)
        body = text[start:nxt if nxt != -1 else len(text)]
        self.assertTrue(start < at < start + len(body), "named outside Copy-PlanBrightness")
        # The copy step writes only what Get-BrightnessCarry returns (the source plan's own
        # levels): no number of its own, no /setactive.
        writes = re.findall(r"Invoke-Powercfg '(/\w+)' \$ToGuid \$sub \$key (\S+)", body)
        self.assertEqual(writes, [("/setacvalueindex", "$w.AC"), ("/setdcvalueindex", "$w.DC")])
        self.assertEqual(body.count("Invoke-Powercfg"), 2)

    def test_every_test_file_imports_the_guard_first(self):
        for path in sorted(TESTS.glob("test_*.py")):
            lines = path.read_text(encoding="utf-8").splitlines()
            imports = [i for i, l in enumerate(lines) if re.match(r"\s*(import|from)\s", l)]
            guard_at = next((i for i in imports if re.match(r"import guard\b", lines[i])), None)
            self.assertIsNotNone(guard_at, f"{path.name} does not import guard")
            project = [i for i in imports
                       if any(re.search(rf"\b{m}\b", lines[i]) for m in PROJECT_MODULES)]
            self.assertTrue(project, path.name)
            self.assertLess(guard_at, min(project), f"{path.name}: import guard before project modules")


if __name__ == "__main__":
    unittest.main()
