"""Tray menu layout, Quit / Restore confirmations. No tray icon is shown, no dialog pops up,
and Restore / Clean-up never run: message_box and run_elevated are replaced with fakes."""

import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pystray  # noqa: E402

import nitro_modes  # noqa: E402
from nitro_core import AUTO, BATTERY, PERFORMANCE, Status  # noqa: E402
from tray_menu import build_menu, quit_question, restore_confirm_text, status_line  # noqa: E402

SEP = "-"


def status(mode=AUTO, applied=PERFORMANCE, plugged=True):
    return Status(mode, applied, plugged, None, 0.0, None, False)


class FakeApp:
    def __init__(self, mode=AUTO, startup=False):
        self._status = status(mode, PERFORMANCE if mode != BATTERY else BATTERY)
        self._startup = startup
        self.calls = []

    def status(self): return self._status
    def startup_enabled(self): return self._startup
    def choose(self, mode): self.calls.append(("choose", mode))
    def toggle_startup(self): self.calls.append(("toggle_startup",))
    def open_logs(self): self.calls.append(("open_logs",))
    def cleanup(self): self.calls.append(("cleanup",))
    def restore(self): self.calls.append(("restore",))
    def quit(self): self.calls.append(("quit",))


def texts(menu):
    return [SEP if item is pystray.Menu.SEPARATOR else item.text for item in menu.items]


def find(menu, text):
    return next(i for i in menu.items if i is not pystray.Menu.SEPARATOR and i.text == text)


class LayoutTest(unittest.TestCase):
    def test_main_menu_order(self):
        self.assertEqual(texts(build_menu(FakeApp())), [
            "Now: Performance (Auto, on charger)", SEP,
            "Auto", "Performance (locked)", "Battery (locked)", SEP,
            "Clean up disk...", SEP,
            "Settings", SEP,
            "Quit",
        ])

    def test_status_line_is_disabled_and_has_no_auto_rule(self):
        item = build_menu(FakeApp()).items[0]
        self.assertFalse(item.enabled)
        self.assertNotIn("charger = Performance", item.text)

    def test_settings_submenu_restore_last(self):
        settings = find(build_menu(FakeApp()), "Settings").submenu
        self.assertEqual(texts(settings), ["Start at login", "Open log folder", SEP, "Restore original plan..."])

    def test_mode_radio_checks(self):
        for mode, label in ((AUTO, "Auto"), (PERFORMANCE, "Performance (locked)"), (BATTERY, "Battery (locked)")):
            menu = build_menu(FakeApp(mode))
            checked = [i.text for i in menu.items if i is not pystray.Menu.SEPARATOR and i.checked]
            self.assertEqual(checked, [label], mode)

    def test_start_at_login_checkbox_follows_shortcut(self):
        for on in (False, True):
            settings = find(build_menu(FakeApp(startup=on)), "Settings").submenu
            self.assertEqual(find(settings, "Start at login").checked, on)

    def test_items_call_the_right_actions(self):
        app = FakeApp()
        menu = build_menu(app)
        settings = find(menu, "Settings").submenu
        find(menu, "Auto")(None)
        find(menu, "Battery (locked)")(None)
        find(menu, "Clean up disk...")(None)
        find(settings, "Start at login")(None)
        find(settings, "Open log folder")(None)
        find(settings, "Restore original plan...")(None)
        find(menu, "Quit")(None)
        self.assertEqual(app.calls, [("choose", AUTO), ("choose", BATTERY), ("cleanup",),
                                     ("toggle_startup",), ("open_logs",), ("restore",), ("quit",)])


class TextTest(unittest.TestCase):
    def test_status_line(self):
        self.assertEqual(status_line(status()), "Now: Performance (Auto, on charger)")
        self.assertEqual(status_line(status(BATTERY, BATTERY)), "Now: Battery (locked)")

    def test_quit_question(self):
        self.assertIsNone(quit_question(status(AUTO)))
        self.assertEqual(quit_question(status(PERFORMANCE)), "You're locked to Performance. Quit anyway?")
        self.assertEqual(quit_question(status(BATTERY, BATTERY)), "You're locked to Battery. Quit anyway?")

    def test_restore_text_says_exactly_what_happens(self):
        t = restore_confirm_text("Acer")
        for part in ("switch to the Acer power plan", "delete both Nitro plans",
                     "Nitro Performance and Nitro Battery", "close Nitro Modes",
                     "scripts\\New-NitroPlans.ps1"):
            self.assertIn(part, t)


class ConfirmDialogTest(unittest.TestCase):
    """Calls the real TrayApp.quit / _restore on a stand-in object."""

    def fake_self(self, mode):
        s = mock.Mock()
        s.ctl.status.return_value = status(mode, PERFORMANCE if mode != BATTERY else BATTERY)
        s.busy = threading.Lock()
        return s

    def test_quit_in_auto_does_not_ask(self):
        s = self.fake_self(AUTO)
        with mock.patch.object(nitro_modes, "message_box") as box:
            nitro_modes.TrayApp.quit(s)
        box.assert_not_called()
        s._stop.assert_called_once()

    def test_quit_locked_asks_with_no_as_default_and_no_keeps_running(self):
        s = self.fake_self(PERFORMANCE)
        with mock.patch.object(nitro_modes, "message_box", return_value=7) as box:   # 7 = IDNO
            nitro_modes.TrayApp.quit(s)
        text, flags = box.call_args.args
        self.assertEqual(text, "You're locked to Performance. Quit anyway?")
        self.assertTrue(flags & nitro_modes.MB_DEFBUTTON2)
        self.assertTrue(flags & nitro_modes.MB_YESNO)
        s._stop.assert_not_called()

    def test_quit_locked_yes_quits(self):
        s = self.fake_self(BATTERY)
        with mock.patch.object(nitro_modes, "message_box", return_value=nitro_modes.IDYES):
            nitro_modes.TrayApp.quit(s)
        s._stop.assert_called_once()

    def test_restore_confirm_defaults_to_no_and_no_runs_nothing(self):
        s = self.fake_self(AUTO)
        with mock.patch.object(nitro_modes, "message_box", return_value=7) as box, \
             mock.patch.object(nitro_modes, "run_elevated", side_effect=AssertionError("must not run")) as run:
            nitro_modes.TrayApp._restore(s)
        text, flags = box.call_args.args
        self.assertEqual(text, restore_confirm_text("Acer"))     # name read from backup\original.json
        self.assertTrue(flags & nitro_modes.MB_DEFBUTTON2)
        run.assert_not_called()
        s.ctl.set_paused.assert_not_called()
        s._stop.assert_not_called()
        self.assertFalse(s.busy.locked())


if __name__ == "__main__":
    unittest.main()
