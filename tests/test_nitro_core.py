"""Unit tests for the Auto / lock logic. No real power plans are touched.

Run:  .venv\\Scripts\\python -m unittest discover -s tests -v
"""

import guard  # noqa: F401  (must stay first: no real power-plan changes in tests)

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nitro_core import AUTO, BATTERY, PERFORMANCE, ModeController, StateStore  # noqa: E402


class FakePower:
    def __init__(self, plugged):
        self.plugged = plugged

    def __call__(self):
        return self.plugged


class FakeClock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class FakeSwitcher:
    def __init__(self):
        self.calls = []
        self.fail = False

    def __call__(self, plan):
        self.calls.append(plan)
        if self.fail:
            raise RuntimeError("powercfg failed")


class ControllerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state_path = Path(self.tmp.name) / "NitroModes" / "state.json"
        self.power = FakePower(True)
        self.clock = FakeClock()
        self.switch = FakeSwitcher()

    def tearDown(self):
        self.tmp.cleanup()

    def make(self, saved_mode=None):
        if saved_mode:
            StateStore(self.state_path).save(saved_mode)
        return ModeController(self.power, self.switch, StateStore(self.state_path),
                              clock=self.clock, debounce=10, retry=30)

    def run_for(self, ctl, seconds, step=3):
        """Tick every `step` seconds for `seconds` seconds (like the real 3 s poll)."""
        status = None
        for _ in range(int(seconds // step)):
            self.clock.t += step
            status = ctl.tick()
        return status

    # --- startup ------------------------------------------------------------
    def test_startup_auto_on_charger_applies_performance_immediately(self):
        ctl = self.make()
        self.assertEqual(ctl.tick().applied, PERFORMANCE)
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    def test_startup_auto_on_battery_applies_battery_immediately(self):
        self.power.plugged = False
        ctl = self.make()
        ctl.tick()
        self.assertEqual(self.switch.calls, [BATTERY])

    def test_no_repeat_switch_while_power_is_stable(self):
        ctl = self.make()
        ctl.tick()
        self.run_for(ctl, 60)
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    # --- debounce -------------------------------------------------------------
    def test_unplug_waits_10s_then_switches_once(self):
        ctl = self.make()
        ctl.tick()
        self.power.plugged = False
        self.clock.t += 3
        s = ctl.tick()                              # change seen at t
        self.assertEqual(s.pending, BATTERY)
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        self.run_for(ctl, 9)                        # t+9: still waiting
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        self.run_for(ctl, 3)                        # t+12: >= 10 s, switch
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])
        self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    def test_switches_exactly_at_10s(self):
        ctl = self.make()
        ctl.tick()
        self.power.plugged = False
        ctl.tick()                                  # change seen at t
        self.clock.t += 9.9
        ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        self.clock.t += 0.1
        ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    def test_replug_within_10s_never_switches(self):
        ctl = self.make()
        ctl.tick()
        self.power.plugged = False
        self.run_for(ctl, 6)
        self.power.plugged = True
        s = self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        self.assertIsNone(s.pending)

    def test_flapping_restarts_the_wait(self):
        ctl = self.make()
        ctl.tick()
        for _ in range(3):                          # unplug 6 s, plug 3 s, repeat
            self.power.plugged = False
            self.run_for(ctl, 6)
            self.power.plugged = True
            self.run_for(ctl, 3)
        self.power.plugged = False
        self.run_for(ctl, 12)                       # seen on 1st tick, 9 s elapsed by the 4th
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        self.run_for(ctl, 3)                        # 12 s elapsed
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    def test_replug_after_battery_switches_back_after_10s(self):
        self.power.plugged = False
        ctl = self.make()
        ctl.tick()
        self.power.plugged = True
        self.run_for(ctl, 12)
        self.assertEqual(self.switch.calls, [BATTERY])
        self.run_for(ctl, 3)
        self.assertEqual(self.switch.calls, [BATTERY, PERFORMANCE])

    def test_unknown_power_reading_changes_nothing(self):
        ctl = self.make()
        ctl.tick()
        self.power.plugged = None
        self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    def test_no_reading_at_startup_does_not_switch(self):
        self.power.plugged = None
        ctl = self.make()
        ctl.tick()
        self.assertEqual(self.switch.calls, [])

    def test_power_read_exception_is_survived(self):
        ctl = self.make()
        ctl.tick()

        def boom():
            raise OSError("no battery info")
        ctl._power = boom
        self.run_for(ctl, 9)
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    # --- locking --------------------------------------------------------------
    def test_lock_battery_on_charger_applies_immediately_and_ignores_power(self):
        ctl = self.make()
        ctl.tick()
        ctl.set_mode(BATTERY)
        s = ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])
        self.assertTrue(s.locked)
        self.power.plugged = False
        self.run_for(ctl, 30)
        self.power.plugged = True
        self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    def test_lock_performance_on_battery(self):
        self.power.plugged = False
        ctl = self.make()
        ctl.tick()
        ctl.set_mode(PERFORMANCE)
        ctl.tick()
        self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [BATTERY, PERFORMANCE])

    def test_lock_same_as_current_plan_does_not_switch(self):
        ctl = self.make()
        ctl.tick()
        ctl.set_mode(PERFORMANCE)
        ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    def test_back_to_auto_applies_immediately_without_debounce(self):
        ctl = self.make()
        ctl.tick()
        ctl.set_mode(PERFORMANCE)
        ctl.tick()
        self.power.plugged = False                  # unplugged while locked
        self.run_for(ctl, 3)
        ctl.set_mode(AUTO)
        s = ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])
        self.assertFalse(s.locked)

    def test_lock_during_pending_auto_switch_cancels_it(self):
        ctl = self.make()
        ctl.tick()
        self.power.plugged = False
        self.run_for(ctl, 6)                         # Auto wants Battery, waiting
        ctl.set_mode(PERFORMANCE)
        self.run_for(ctl, 30)
        self.assertEqual(self.switch.calls, [PERFORMANCE])

    # --- state file -----------------------------------------------------------
    def test_mode_is_saved_and_restored(self):
        ctl = self.make()
        ctl.set_mode(BATTERY)
        self.assertEqual(json.loads(self.state_path.read_text()), {"mode": "battery"})
        ctl2 = ModeController(self.power, self.switch, StateStore(self.state_path), clock=self.clock)
        s = ctl2.tick()
        self.assertEqual(s.mode, BATTERY)
        self.assertEqual(s.applied, BATTERY)        # locked Battery even on charger

    def test_missing_or_corrupt_state_falls_back_to_auto(self):
        self.assertEqual(StateStore(self.state_path).load(), AUTO)
        self.state_path.parent.mkdir(parents=True)
        for bad in ("not json", '{"mode": "turbo"}', "[1, 2]"):
            self.state_path.write_text(bad)
            self.assertEqual(StateStore(self.state_path).load(), AUTO, bad)

    def test_extras_and_mode_live_side_by_side(self):
        store = StateStore(self.state_path)
        store.save_extra("refresh_rate", {"before": 165, "set": 60})
        store.save(BATTERY)
        self.assertEqual(json.loads(self.state_path.read_text()),
                         {"refresh_rate": {"before": 165, "set": 60}, "mode": "battery"})
        store.save_extra("refresh_rate", None)                 # None removes the key
        self.assertEqual(json.loads(self.state_path.read_text()), {"mode": "battery"})
        self.assertIsNone(store.load_extra("refresh_rate"))

    def test_old_brightness_restore_point_is_ignored_and_dropped(self):
        self.state_path.parent.mkdir(parents=True)
        self.state_path.write_text(json.dumps({"mode": "battery", "brightness": {"before": 50, "set": 40}}))
        store = StateStore(self.state_path)
        self.assertIsNone(store.load_extra("brightness"))      # never read back
        self.assertEqual(store.load(), BATTERY)
        store.forget_obsolete()
        self.assertEqual(json.loads(self.state_path.read_text()), {"mode": "battery"})
        before = self.state_path.stat().st_mtime_ns
        store.forget_obsolete()                                # nothing left: no rewrite
        self.assertEqual(self.state_path.stat().st_mtime_ns, before)
        # any other write also drops it
        self.state_path.write_text(json.dumps({"mode": "auto", "brightness": {"before": 50, "set": 40}}))
        store.save(PERFORMANCE)
        self.assertEqual(json.loads(self.state_path.read_text()), {"mode": "performance"})

    def test_invalid_mode_rejected(self):
        ctl = self.make()
        with self.assertRaises(ValueError):
            ctl.set_mode("turbo")

    # --- failures and pause -----------------------------------------------
    def test_failed_switch_retries_after_30s_not_every_tick(self):
        self.switch.fail = True
        ctl = self.make()
        s = ctl.tick()
        self.assertIsNotNone(s.error)
        self.assertIsNone(s.applied)
        self.run_for(ctl, 27)
        self.assertEqual(len(self.switch.calls), 1)
        self.switch.fail = False
        self.run_for(ctl, 3)
        self.assertEqual(self.switch.calls, [PERFORMANCE, PERFORMANCE])
        self.assertIsNone(ctl.status().error)

    def test_user_choice_retries_immediately_after_failure(self):
        self.switch.fail = True
        ctl = self.make()
        ctl.tick()
        self.switch.fail = False
        ctl.set_mode(BATTERY)
        ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    def test_paused_never_switches(self):
        ctl = self.make()
        ctl.tick()
        ctl.set_paused(True)
        self.power.plugged = False
        ctl.set_mode(BATTERY)
        self.run_for(ctl, 60)
        self.assertEqual(self.switch.calls, [PERFORMANCE])
        ctl.set_paused(False)
        ctl.tick()
        self.assertEqual(self.switch.calls, [PERFORMANCE, BATTERY])

    # --- tooltip --------------------------------------------------------------
    def test_tooltip_texts(self):
        rule = "Auto: charger = Performance, battery = Battery"
        ctl = self.make()
        self.assertEqual(ctl.tick().tooltip(), f"Nitro Modes: Performance (Auto, on charger)\n{rule}")
        self.power.plugged = False
        self.clock.t += 3
        pending = ctl.tick().tooltip()
        self.assertEqual(pending, "Nitro Modes: Performance (Auto, on battery)\n"
                                  f"Switching to Battery in 10s\n{rule}")
        self.assertLessEqual(len(pending), 127)          # longest normal tooltip fits Windows' limit
        ctl.set_mode(BATTERY)
        self.assertEqual(ctl.tick().tooltip(), "Nitro Modes: Battery (locked)")   # no rule when locked

    def test_long_error_keeps_status_and_error_drops_rule(self):
        ctl = self.make()

        def long_fail(plan):
            raise RuntimeError("x" * 200)
        ctl._switch = long_fail
        tip = ctl.tick().tooltip()
        self.assertEqual(len(tip), 127)
        self.assertTrue(tip.startswith("Nitro Modes: no plan set (Auto, on charger)\nSwitch failed: xxx"))
        self.assertNotIn("charger = Performance", tip)


if __name__ == "__main__":
    unittest.main()
