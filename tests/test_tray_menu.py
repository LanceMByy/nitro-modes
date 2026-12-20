"""Tray menu layout, Quit / Restore confirmations. No tray icon is shown, no dialog pops up,
and Restore / Clean-up never run: message_box and run_elevated are replaced with fakes."""

import guard  # noqa: F401  (must stay first: no real power-plan changes in tests)

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pystray  # noqa: E402

import nitro_modes  # noqa: E402
from nitro_core import AUTO, BATTERY, PERFORMANCE, Status  # noqa: E402
from tray_menu import (  # noqa: E402
    build_menu, quit_question, refresh_label, restore_confirm_text, status_line,
)

SEP = "-"
BATTERY_LINE = "Battery 87% · 2 h 10 min left · health 73%"
REFRESH = "Refresh rate per mode (Performance highest, Battery 60 Hz)"


def status(mode=AUTO, applied=PERFORMANCE, plugged=True):
    return Status(mode, applied, plugged, None, 0.0, None, False)


class FakeSettings:
    def __init__(self, refresh=True, rates=None):
        self.refresh_enabled = refresh
        self.rates = {PERFORMANCE: "max", BATTERY: 60} if rates is None else rates

    def refresh_for(self, plan):
        return self.rates.get(plan)


class FakeApp:
    def __init__(self, mode=AUTO, startup=False, battery=BATTERY_LINE, saver=True, settings=None):
        self._status = status(mode, PERFORMANCE if mode != BATTERY else BATTERY)
        self._startup = startup
        self._battery = battery
        self._saver = saver
        self.settings = settings or FakeSettings()
        self.calls = []

    def status(self): return self._status
    def startup_enabled(self): return self._startup
    def battery_line(self): return self._battery
    def energy_saver_enabled(self): return self._saver
    def choose(self, mode): self.calls.append(("choose", mode))
    def toggle_startup(self): self.calls.append(("toggle_startup",))
    def toggle_energy_saver(self): self.calls.append(("toggle_energy_saver",))
    def toggle_refresh(self): self.calls.append(("toggle_refresh",))
    def open_logs(self): self.calls.append(("open_logs",))
    def cleanup(self): self.calls.append(("cleanup",))
    def restore(self): self.calls.append(("restore",))
    def quit(self): self.calls.append(("quit",))


def texts(menu):
    """Visible items only, as the tray shows them."""
    return [SEP if item is pystray.Menu.SEPARATOR else item.text
            for item in menu.items if item is pystray.Menu.SEPARATOR or item.visible]


def find(menu, text):
    return next(i for i in menu.items if i is not pystray.Menu.SEPARATOR and i.text == text)


class LayoutTest(unittest.TestCase):
    def test_main_menu_order(self):
        self.assertEqual(texts(build_menu(FakeApp())), [
            "Now: Performance (Auto, on charger)", BATTERY_LINE, SEP,
            "Auto", "Performance (locked)", "Battery (locked)", SEP,
            "Clean up disk...", SEP,
            "Settings", SEP,
            "Quit",
        ])

    def test_status_line_is_disabled_and_has_no_auto_rule(self):
        item = build_menu(FakeApp()).items[0]
        self.assertFalse(item.enabled)
        self.assertNotIn("charger = Performance", item.text)

    def test_battery_line_disabled_and_hidden_without_battery(self):
        self.assertFalse(build_menu(FakeApp()).items[1].enabled)
        self.assertNotIn(BATTERY_LINE, texts(build_menu(FakeApp(battery=None))))
        self.assertEqual(texts(build_menu(FakeApp(battery=None)))[:2], ["Now: Performance (Auto, on charger)", SEP])

    def test_settings_submenu_restore_last(self):
        settings = find(build_menu(FakeApp()), "Settings").submenu
        self.assertEqual(texts(settings), [
            "Start at login", REFRESH,
            "Energy saver in Battery mode", "Open log folder", SEP, "Undo all changes and quit..."])

    def test_settings_checkboxes_follow_state(self):
        for on in (True, False):
            settings = find(build_menu(FakeApp(saver=on, settings=FakeSettings(refresh=on))), "Settings").submenu
            self.assertEqual(find(settings, REFRESH).checked, on)
            self.assertEqual(find(settings, "Energy saver in Battery mode").checked, on)
        settings = find(build_menu(FakeApp(saver=None)), "Settings").submenu   # unknown = unchecked
        self.assertFalse(find(settings, "Energy saver in Battery mode").checked)

    def test_refresh_label(self):
        self.assertEqual(refresh_label(FakeSettings()), REFRESH)
        self.assertEqual(refresh_label(FakeSettings(rates={PERFORMANCE: 144, BATTERY: None})),
                         "Refresh rate per mode (Performance 144 Hz)")
        self.assertEqual(refresh_label(FakeSettings(rates={})), "Refresh rate per mode (none set)")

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
        find(settings, REFRESH)(None)
        find(settings, "Energy saver in Battery mode")(None)
        find(settings, "Open log folder")(None)
        find(settings, "Undo all changes and quit...")(None)
        find(menu, "Quit")(None)
        self.assertEqual(app.calls, [("choose", AUTO), ("choose", BATTERY), ("cleanup",),
                                     ("toggle_startup",), ("toggle_refresh",), ("toggle_energy_saver",),
                                     ("open_logs",), ("restore",), ("quit",)])


class TextTest(unittest.TestCase):
    def test_status_line(self):
        self.assertEqual(status_line(status()), "Now: Performance (Auto, on charger)")
        self.assertEqual(status_line(status(BATTERY, BATTERY)), "Now: Battery (locked)")

    def test_quit_question(self):
        self.assertIsNone(quit_question(status(AUTO)))
        self.assertEqual(quit_question(status(PERFORMANCE)), "You're locked to Performance. Quit anyway?")
        self.assertEqual(quit_question(status(BATTERY, BATTERY)), "You're locked to Battery. Quit anyway?")

    def test_undo_text_matches_the_menu_item_and_says_exactly_what_happens(self):
        t = restore_confirm_text("Acer")
        self.assertTrue(t.startswith("Undo all changes and quit?"))
        steps = ["1. switch back to the Acer power plan",
                 "2. delete both Nitro plans (Nitro Performance and Nitro Battery)",
                 "3. put the screen's refresh rate back",
                 "4. close"]
        positions = [t.index(s) for s in steps]               # each present, in this order
        self.assertEqual(positions, sorted(positions))
        for part in ("admin permission", "scripts\\New-NitroPlans.ps1"):
            self.assertIn(part, t)
        self.assertNotIn("Restore", t)

    def test_undo_item_is_last_in_settings_after_a_separator(self):
        items = find(build_menu(FakeApp()), "Settings").submenu.items
        self.assertEqual(items[-1].text, "Undo all changes and quit...")
        self.assertIs(items[-2], pystray.Menu.SEPARATOR)
        self.assertNotIn("Restore original plan...", texts(find(build_menu(FakeApp()), "Settings").submenu))


class ConfirmDialogTest(unittest.TestCase):
    """Calls the real TrayApp.quit / _restore on a stand-in object."""

    def fake_self(self, mode):
        s = mock.Mock()
        s.ctl.status.return_value = status(mode, PERFORMANCE if mode != BATTERY else BATTERY)
        s.busy = threading.Lock()
        s._asking = threading.Lock()
        return s

    def test_quit_click_only_hands_off_to_a_thread(self):
        s = self.fake_self(BATTERY)
        with mock.patch.object(nitro_modes, "message_box") as box:
            nitro_modes.TrayApp.quit(s)
        s._in_thread.assert_called_once_with(s._quit)
        box.assert_not_called()
        s._stop.assert_not_called()

    def test_quit_in_auto_does_not_ask(self):
        s = self.fake_self(AUTO)
        with mock.patch.object(nitro_modes, "message_box") as box:
            nitro_modes.TrayApp._quit(s)
        box.assert_not_called()
        s._stop.assert_called_once()

    def test_quit_locked_asks_with_no_as_default_and_no_keeps_running(self):
        s = self.fake_self(PERFORMANCE)
        with mock.patch.object(nitro_modes, "message_box", return_value=7) as box:   # 7 = IDNO
            nitro_modes.TrayApp._quit(s)
        text, flags = box.call_args.args
        self.assertEqual(text, "You're locked to Performance. Quit anyway?")
        self.assertTrue(flags & nitro_modes.MB_DEFBUTTON2)
        self.assertTrue(flags & nitro_modes.MB_YESNO)
        s._stop.assert_not_called()
        self.assertFalse(s._asking.locked())

    def test_quit_locked_yes_quits(self):
        s = self.fake_self(BATTERY)
        with mock.patch.object(nitro_modes, "message_box", return_value=nitro_modes.IDYES):
            nitro_modes.TrayApp._quit(s)
        s._stop.assert_called_once()

    def test_second_quit_click_while_asking_opens_no_second_question(self):
        s = self.fake_self(BATTERY)
        s._asking.acquire()                              # first question still open
        with mock.patch.object(nitro_modes, "message_box") as box:
            nitro_modes.TrayApp._quit(s)
        box.assert_not_called()
        s._stop.assert_not_called()

    def test_console_close_or_ctrl_c_quits_cleanly(self):
        for event in (0, 2):                             # Ctrl+C, console window closed
            s = self.fake_self(BATTERY)
            self.assertTrue(nitro_modes.TrayApp._on_console_event(s, event))
            s._stop.assert_called_once()

    def restore_text(self, original_json):
        """Runs the real _restore with a scratch project folder (backup\\original.json
        holding original_json, or no backup at all) and answers No."""
        with tempfile.TemporaryDirectory() as tmp:
            if original_json is not None:
                (Path(tmp) / "backup").mkdir()
                (Path(tmp) / "backup" / "original.json").write_text(original_json, encoding="utf-8-sig")
            s = self.fake_self(AUTO)
            with mock.patch.object(nitro_modes, "PROJECT_DIR", Path(tmp)), \
                 mock.patch.object(nitro_modes, "message_box", return_value=7) as box, \
                 mock.patch.object(nitro_modes, "run_elevated", side_effect=AssertionError("must not run")) as run:
                nitro_modes.TrayApp._restore(s)
        run.assert_not_called()
        s.ctl.set_paused.assert_not_called()
        s._stop.assert_not_called()
        self.assertFalse(s.busy.locked())
        return box.call_args.args

    def test_restore_confirm_defaults_to_no_and_no_runs_nothing(self):
        text, flags = self.restore_text('{"Guid": "x", "Name": "Acer"}')
        self.assertEqual(text, restore_confirm_text("Acer"))     # name read from backup\original.json
        self.assertTrue(flags & nitro_modes.MB_DEFBUTTON2)

    def test_restore_confirm_without_backup_says_original(self):
        text, _ = self.restore_text(None)                         # fresh clone: no backup\ yet
        self.assertEqual(text, restore_confirm_text("original"))

    def test_stop_puts_refresh_rate_back_before_closing(self):
        s = self.fake_self(AUTO)
        nitro_modes.TrayApp._stop(s)
        names = [c[0] for c in s.mock_calls]
        self.assertLess(names.index("refresh.put_back"), names.index("icon.stop"))
        s.refresh.put_back.assert_called_once_with(final=True)   # no rate change after Quit
        self.assertTrue(s.stopping.set.called)

    def test_refresh_toggle_off_puts_back_and_on_reapplies(self):
        for on_before, expected in ((True, "put_back"), (False, "on_switched")):
            s = self.fake_self(AUTO)
            s.settings.refresh_enabled = on_before
            s._save_setting.return_value = True
            s._in_thread.side_effect = lambda fn: fn()
            nitro_modes.TrayApp.toggle_refresh(s)
            s._save_setting.assert_called_once_with(s.settings.set_refresh_enabled, not on_before)
            if expected == "put_back":
                s.refresh.put_back.assert_called_once()
                s.refresh.on_switched.assert_not_called()
            else:
                s.refresh.on_switched.assert_called_once_with(PERFORMANCE)
                s.refresh.put_back.assert_not_called()

    def test_failed_settings_save_changes_nothing_else(self):
        s = self.fake_self(AUTO)
        s.settings.refresh_enabled = True
        s._save_setting.return_value = False
        nitro_modes.TrayApp.toggle_refresh(s)
        s._in_thread.assert_not_called()


class MenuClickThreadTest(unittest.TestCase):
    """Menu clicks run on pystray's tray thread. A message box opened there froze (Quit
    while locked to Battery). Every menu action that can show a box must return at once
    and show it from another thread. Runs the real TrayApp methods on a stand-in object;
    message_box, PowerShell and admin runs are fakes."""

    PRIVATE = ("_quit", "_toggle_startup", "_toggle_energy_saver", "_load_saver",
               "_save_setting", "_restore", "_cleanup")

    def click(self, action, prepare=lambda s: None):
        s = mock.Mock()
        s.ctl.status.return_value = status(BATTERY, BATTERY)      # locked: Quit asks
        s.busy, s._asking = threading.Lock(), threading.Lock()
        s._in_thread.side_effect = lambda fn: nitro_modes.TrayApp._in_thread(s, fn)
        for name in self.PRIVATE:
            setattr(s, name, getattr(nitro_modes.TrayApp, name).__get__(s))
        prepare(s)
        clicked_on = threading.current_thread()                  # stands in for the tray thread
        shown, done = [], threading.Event()

        def box(text, flags=0):
            shown.append((threading.current_thread(), text))
            done.set()
            return 7                                              # IDNO: nothing goes ahead

        failing = mock.Mock(returncode=1, stdout="", stderr="failed (test)")
        with mock.patch.object(nitro_modes, "message_box", side_effect=box), \
             mock.patch.object(nitro_modes.subprocess, "run", return_value=failing), \
             mock.patch.object(nitro_modes, "run_elevated", side_effect=AssertionError("must not run")), \
             mock.patch.object(nitro_modes, "set_energy_saver", side_effect=RuntimeError("test")), \
             mock.patch.object(nitro_modes, "query_energy_saver", return_value=None), \
             mock.patch.object(nitro_modes, "startup_shortcut", return_value=Path("Z:/none.lnk")), \
             mock.patch.object(nitro_modes, "log"):                   # expected errors, no noise
            getattr(nitro_modes.TrayApp, action)(s)
            self.assertTrue(done.wait(5), f"{action}: no message box was shown")
        self.assertEqual(len(shown), 1, shown)
        self.assertIsNot(shown[0][0], clicked_on, f"{action}: box opened on the clicking thread")
        return s, shown[0][1]

    def test_quit_when_locked(self):
        s, text = self.click("quit")
        self.assertEqual(text, "You're locked to Battery. Quit anyway?")
        s._stop.assert_not_called()                              # answered No

    def test_restore_confirm(self):
        s, text = self.click("restore")
        self.assertIn("delete both Nitro plans", text)

    def test_cleanup_error(self):
        _, text = self.click("cleanup")
        self.assertIn("Clean-up could not start", text)

    def test_start_at_login_error(self):
        _, text = self.click("toggle_startup")
        self.assertIn("Could not change Start at login", text)

    def test_energy_saver_error(self):
        _, text = self.click("toggle_energy_saver")
        self.assertIn("Could not change the Energy saver setting", text)

    def test_settings_save_error(self):
        def prepare(s):
            s.settings.refresh_enabled = True
            s.settings.set_refresh_enabled.side_effect = OSError("disk full (test)")
        s, text = self.click("toggle_refresh", prepare)
        self.assertIn("disk full (test)", text)
        s.refresh.put_back.assert_not_called()


class MessageBoxSafetyNetTest(unittest.TestCase):
    def test_message_box_never_opens_on_the_tray_thread(self):
        user32 = mock.Mock()
        opened_on, done = [], threading.Event()
        user32.MessageBoxW.side_effect = lambda *a: (opened_on.append(threading.current_thread()), done.set(), 6)[-1]
        with mock.patch.object(nitro_modes, "user32", user32), \
             mock.patch.object(nitro_modes, "_tray_thread", threading.current_thread()), \
             self.assertLogs("nitro", "ERROR"):
            rc = nitro_modes.message_box("Quit anyway?", nitro_modes.MB_YESNO)
            self.assertTrue(done.wait(5))
        self.assertEqual(rc, 0)                                   # not IDYES: nothing goes ahead
        self.assertIsNot(opened_on[0], threading.current_thread())

    def test_message_box_on_other_threads_waits_for_the_answer(self):
        user32 = mock.Mock()
        user32.MessageBoxW.return_value = nitro_modes.IDYES
        with mock.patch.object(nitro_modes, "user32", user32), \
             mock.patch.object(nitro_modes, "_tray_thread", None):
            self.assertEqual(nitro_modes.message_box("Quit anyway?", nitro_modes.MB_YESNO), nitro_modes.IDYES)


if __name__ == "__main__":
    unittest.main()
