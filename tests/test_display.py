"""Refresh rate per mode, the safe switch and the revert check, with a fake display.
The real screen is never touched (and Win32Display.apply_rate refuses in tests)."""

import guard  # noqa: F401  (must stay first: no real power-plan or screen changes in tests)

import ctypes
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import display as d  # noqa: E402
from display import (  # noqa: E402
    DisplayError, Mode, ModeRefresh, NoInternalScreen, pick_internal, resolve_rate, switch_rate,
)
from nitro_core import BATTERY, PERFORMANCE, StateStore  # noqa: E402
from refresh_check import pick_target, run_check  # noqa: E402

DEV = r"\\.\DISPLAY1"


class FakeDisplay:
    """Built-in screen at 2560x1440 with the rates Windows lists on this laptop."""

    def __init__(self, rates=(60, 165), hz=165, internal=True, test_code=0, apply_code=0,
                 ignore_applies=0):
        self.rates = list(rates)
        self.hz = hz
        self.internal = internal
        self.test_code = test_code
        self.apply_code = apply_code
        self.ignore_applies = ignore_applies      # applies that "succeed" but don't take
        self.tests, self.applies = [], []

    def find_internal(self):
        if not self.internal:
            raise NoInternalScreen("no active built-in screen")
        return DEV

    def modes(self, device):
        assert device == DEV, device
        return Mode(2560, 1440, 32, self.hz), list(self.rates)

    def test_rate(self, device, hz):
        self.tests.append(hz)
        return self.test_code

    def apply_rate(self, device, hz):
        self.applies.append(hz)
        if self.apply_code:
            code, self.apply_code = self.apply_code, 0      # fail once
            return code
        if self.ignore_applies:
            self.ignore_applies -= 1
            return 0
        self.hz = hz
        return 0


class FakeSettings:
    def __init__(self, enabled=True, rates=None):
        self.refresh_enabled = enabled
        self.rates = {PERFORMANCE: "max", BATTERY: 60} if rates is None else rates

    def refresh_for(self, plan):
        return self.rates.get(plan)


def no_sleep(_):
    pass


class PureHelpersTest(unittest.TestCase):
    def test_struct_sizes_match_windows(self):
        self.assertEqual(ctypes.sizeof(d.DISPLAYCONFIG_PATH_INFO), 72)
        self.assertEqual(ctypes.sizeof(d.DISPLAYCONFIG_SOURCE_DEVICE_NAME), 84)
        self.assertEqual(ctypes.sizeof(d.DEVMODEW), 220)

    def test_pick_internal(self):
        self.assertEqual(pick_internal([("A", 0x80000000)]), "A")
        self.assertEqual(pick_internal([("A", 11), ("B", 5)]), "A")      # eDP + HDMI monitor
        self.assertEqual(pick_internal([("B", 10), ("A", 13)]), "A")     # DisplayPort + UDI embedded

    def test_pick_internal_refuses_unsafe_layouts(self):
        with self.assertRaisesRegex(NoInternalScreen, "no active built-in"):
            pick_internal([("B", 5)])                                    # lid closed, HDMI only
        with self.assertRaisesRegex(NoInternalScreen, "no active built-in"):
            pick_internal([])
        with self.assertRaisesRegex(NoInternalScreen, "duplicated"):
            pick_internal([("A", 0x80000000), ("A", 5)])                 # clone to a monitor
        with self.assertRaisesRegex(NoInternalScreen, "more than one"):
            pick_internal([("A", 0x80000000), ("B", 11)])

    def test_resolve_rate(self):
        self.assertEqual(resolve_rate("max", [60, 165]), 165)
        self.assertEqual(resolve_rate(60, [165, 60]), 60)
        self.assertIsNone(resolve_rate(144, [60, 165]))                 # never an unlisted rate
        self.assertIsNone(resolve_rate(None, [60, 165]))
        self.assertIsNone(resolve_rate("max", []))


class SwitchRateTest(unittest.TestCase):
    def test_switch_tests_first_then_applies(self):
        f = FakeDisplay()
        self.assertEqual(switch_rate(f, DEV, 60, no_sleep), 165)
        self.assertEqual((f.tests, f.applies, f.hz), ([60], [60], 60))

    def test_unlisted_rate_is_never_tried(self):
        f = FakeDisplay()
        with self.assertRaisesRegex(DisplayError, "not supported"):
            switch_rate(f, DEV, 144, no_sleep)
        self.assertEqual((f.tests, f.applies, f.hz), ([], [], 165))

    def test_rejected_in_test_is_never_applied(self):
        f = FakeDisplay(test_code=-2)
        with self.assertRaisesRegex(DisplayError, "rejected"):
            switch_rate(f, DEV, 60, no_sleep)
        self.assertEqual((f.applies, f.hz), ([], 165))

    def test_same_rate_does_nothing(self):
        f = FakeDisplay()
        switch_rate(f, DEV, 165, no_sleep)
        self.assertEqual((f.tests, f.applies), ([], []))

    def test_readback_mismatch_puts_old_rate_back(self):
        f = FakeDisplay(ignore_applies=1)          # Windows says OK, screen stays at 165
        with self.assertRaisesRegex(DisplayError, "did not take"):
            switch_rate(f, DEV, 60, no_sleep)
        self.assertEqual(f.hz, 165)

    def test_half_applied_is_reverted(self):
        f = FakeDisplay()
        real_modes = f.modes
        calls = []

        def modes(device):                     # screen ends up at an odd rate after the apply
            calls.append(1)
            m, r = real_modes(device)
            return (Mode(2560, 1440, 32, 100), r) if f.applies == [60] else (m, r)
        f.modes = modes
        with self.assertRaisesRegex(DisplayError, "did not take"):
            switch_rate(f, DEV, 60, no_sleep)
        self.assertEqual(f.applies, [60, 165])     # the old rate was applied again

    def test_failure_code_puts_old_rate_back(self):
        f = FakeDisplay(apply_code=-1)
        with self.assertRaisesRegex(DisplayError, "did not take"):
            switch_rate(f, DEV, 60, no_sleep)
        self.assertEqual(f.hz, 165)


class ModeRefreshTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = StateStore(Path(self.tmp.name) / "state.json")
        self.store.save(BATTERY)
        self.screen = FakeDisplay()

    def refresh(self, **kw):
        return ModeRefresh(FakeSettings(**kw), self.screen, self.store, sleep=no_sleep)

    def point(self):
        return self.store.load_extra("refresh_rate")

    def test_battery_60_with_restore_point(self):
        self.refresh().on_switched(BATTERY)
        self.assertEqual(self.screen.hz, 60)
        self.assertEqual(self.point(), {"device": DEV, "before": 165, "set": 60})
        self.assertEqual(self.store.load(), BATTERY)

    def test_performance_highest_and_back(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        r.on_switched(PERFORMANCE)                # Auto on charger does the same
        self.assertEqual(self.screen.hz, 165)
        self.assertEqual(self.screen.applies, [60, 165])
        self.assertIsNone(self.point())

    def test_round_trips(self):
        r = self.refresh()
        for _ in range(3):
            r.on_switched(BATTERY)
            self.assertEqual(self.screen.hz, 60)
            r.on_switched(PERFORMANCE)
            self.assertEqual(self.screen.hz, 165)

    def test_performance_at_highest_already_does_nothing(self):
        self.refresh().on_switched(PERFORMANCE)
        self.assertEqual((self.screen.tests, self.screen.applies), ([], []))
        self.assertIsNone(self.point())

    def test_your_own_60_hz_gets_165_in_performance_and_comes_back(self):
        self.screen.hz = 60
        r = self.refresh()
        r.on_switched(PERFORMANCE)
        self.assertEqual(self.point(), {"device": DEV, "before": 60, "set": 165})
        r.put_back()                                # Quit
        self.assertEqual(self.screen.hz, 60)

    def test_unlisted_battery_rate_changes_nothing(self):
        self.screen.rates = [120, 165]
        self.refresh().on_switched(BATTERY)
        self.assertEqual((self.screen.tests, self.screen.applies, self.screen.hz), ([], [], 165))
        self.assertIsNone(self.point())

    def test_feature_off_changes_nothing(self):
        self.refresh(enabled=False).on_switched(BATTERY)
        self.assertEqual(self.screen.applies, [])

    def test_no_built_in_screen_changes_nothing(self):
        self.screen.internal = False               # lid closed / duplicated to a monitor
        self.refresh().on_switched(BATTERY)
        self.assertEqual((self.screen.tests, self.screen.applies), ([], []))

    def test_your_change_in_between_is_respected(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        self.screen.hz = 165                       # you set 165 yourself in Windows Settings
        r.on_switched(BATTERY)                     # treated as your rate: back to 60, remembers 165
        self.assertEqual(self.point(), {"device": DEV, "before": 165, "set": 60})
        self.screen.rates = [60, 120, 165]
        self.screen.hz = 120                       # you picked 120
        r.on_switched(PERFORMANCE)                 # highest is 165: goes up, remembers your 120
        self.assertEqual(self.point(), {"device": DEV, "before": 120, "set": 165})

    def test_failed_switch_keeps_screen_and_no_bogus_point(self):
        self.screen.test_code = -2
        self.refresh().on_switched(BATTERY)        # logged, not raised
        self.assertEqual(self.screen.hz, 165)
        self.assertIsNone(self.point())

    def test_failed_switch_keeps_an_existing_point(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        self.screen.rates = [60, 100, 165]
        r.settings.rates[BATTERY] = 100
        self.screen.test_code = -2
        r.on_switched(BATTERY)                     # 100 Hz rejected: still at our 60
        self.assertEqual(self.screen.hz, 60)
        self.assertEqual(self.point(), {"device": DEV, "before": 165, "set": 60})

    # --- Quit / Restore / feature off ---------------------------------------------
    def test_put_back(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        r.put_back()
        self.assertEqual(self.screen.hz, 165)
        self.assertIsNone(self.point())

    def test_put_back_leaves_your_own_change(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        self.screen.rates = [60, 120, 165]
        self.screen.hz = 120
        r.put_back()
        self.assertEqual(self.screen.hz, 120)
        self.assertIsNone(self.point())

    def test_put_back_without_point_does_nothing(self):
        self.refresh().put_back()
        self.assertEqual((self.screen.tests, self.screen.applies), ([], []))

    def test_put_back_after_restart(self):
        self.refresh().on_switched(BATTERY)
        ModeRefresh(FakeSettings(), self.screen, StateStore(self.store.path), sleep=no_sleep).put_back()
        self.assertEqual(self.screen.hz, 165)

    def test_put_back_without_screen_keeps_point_for_later(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        self.screen.internal = False
        r.put_back()
        self.assertIsNotNone(self.point())

    def test_quit_is_final_no_switch_after_it(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        r.put_back(final=True)                     # Quit / Restore
        r.on_switched(BATTERY)                     # a switch that was already under way
        self.assertEqual(self.screen.hz, 165)
        self.assertEqual(self.screen.applies, [60, 165])
        self.assertIsNone(self.point())

    def test_feature_off_is_not_final(self):
        r = self.refresh()
        r.on_switched(BATTERY)
        r.put_back()                               # unticking the checkbox
        r.on_switched(BATTERY)                     # ticked again later
        self.assertEqual(self.screen.hz, 60)

    def test_killed_app_restarted_on_charger_brings_your_rate_back(self):
        self.refresh().on_switched(BATTERY)        # then the app was killed at 60 Hz
        ModeRefresh(FakeSettings(), self.screen, StateStore(self.store.path),
                    sleep=no_sleep).on_switched(PERFORMANCE)
        self.assertEqual(self.screen.hz, 165)
        self.assertIsNone(self.point())

    def test_killed_app_restarted_then_quit_brings_your_rate_back(self):
        self.refresh().on_switched(BATTERY)        # killed at 60 Hz
        r = ModeRefresh(FakeSettings(), self.screen, StateStore(self.store.path), sleep=no_sleep)
        r.on_switched(BATTERY)                     # restarted, still locked to Battery: stays 60
        self.assertEqual(self.point(), {"device": DEV, "before": 165, "set": 60})
        r.put_back(final=True)                     # Quit
        self.assertEqual(self.screen.hz, 165)


class RevertCheckTest(unittest.TestCase):
    def test_pick_target(self):
        self.assertEqual(pick_target(165, [60, 165], None), 60)
        self.assertEqual(pick_target(60, [60, 165], None), 165)
        self.assertEqual(pick_target(165, [60, 165], 60), 60)
        for wanted in (144, 165):
            with self.assertRaises(DisplayError):
                pick_target(165, [60, 165], wanted)
        with self.assertRaises(DisplayError):
            pick_target(165, [165], None)

    def test_keep(self):
        f = FakeDisplay()
        asked = []
        msg = run_check(f, lambda t, o, s: asked.append((t, o, s)) or True, sleep=no_sleep)
        self.assertEqual(asked, [(60, 165, 15)])
        self.assertEqual(f.hz, 60)
        self.assertIn("Kept 60 Hz", msg)

    def test_go_back_or_timeout_reverts(self):
        for answer in (False, None):
            f = FakeDisplay()
            msg = run_check(f, lambda t, o, s: answer, sleep=no_sleep)
            self.assertEqual(f.hz, 165, answer)
            self.assertEqual(f.applies, [60, 165])
            self.assertIn("Back at 165 Hz", msg)

    def test_crash_or_ctrl_c_in_dialog_reverts(self):
        for exc in (RuntimeError("tk failed"), KeyboardInterrupt()):
            f = FakeDisplay()

            def ask(t, o, s):
                raise exc
            with self.assertRaises(type(exc)):
                run_check(f, ask, sleep=no_sleep)
            self.assertEqual(f.hz, 165)

    def test_switch_that_does_not_take_never_asks(self):
        f = FakeDisplay(ignore_applies=1)
        with self.assertRaises(DisplayError):
            run_check(f, lambda *a: self.fail("must not ask"), sleep=no_sleep)
        self.assertEqual(f.hz, 165)


if __name__ == "__main__":
    unittest.main()
