"""Stage A extras with fakes: battery line, battery health, brightness restore point,
notifications. Nothing here touches the real screen, battery report or power plans."""

import guard  # noqa: F401  (must stay first: no real power-plan changes in tests)

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nitro_core import BATTERY, PERFORMANCE, StateStore, plan_changed  # noqa: E402
from power_extras import (  # noqa: E402
    BatteryHealth, BatteryInfo, ModeExtras, battery_info_from, battery_line, fmt_time_left,
    parse_battery_report,
)

REPORT = b"""<?xml version="1.0" encoding="utf-8"?>
<BatteryReport xmlns="http://schemas.microsoft.com/battery/2012">
  <Batteries>
    <Battery>
      <Id>AP18E8M</Id>
      <DesignCapacity>57488</DesignCapacity>
      <FullChargeCapacity>41965</FullChargeCapacity>
      <CycleCount>0</CycleCount>
    </Battery>
  </Batteries>
</BatteryReport>"""


def info(**kw):
    base = dict(percent=87, plugged=False, charging=False, secsleft=7800, saver=False, health=73)
    base.update(kw)
    return BatteryInfo(**base)


class BatteryLineTest(unittest.TestCase):
    def test_on_battery(self):
        self.assertEqual(battery_line(info()), "Battery 87% · 2 h 10 min left · health 73%")

    def test_short_time_and_unknown_time(self):
        self.assertEqual(battery_line(info(secsleft=2700, health=None)), "Battery 87% · 45 min left")
        self.assertEqual(battery_line(info(secsleft=None)), "Battery 87% · health 73%")

    def test_on_charger(self):
        self.assertEqual(battery_line(info(plugged=True, charging=True, secsleft=None)),
                         "Battery 87% · charging · health 73%")
        self.assertEqual(battery_line(info(percent=100, plugged=True, secsleft=None)),
                         "Battery 100% · plugged in · health 73%")

    def test_energy_saver_shown_when_on(self):
        self.assertTrue(battery_line(info(saver=True)).endswith(" · Energy saver on"))

    def test_no_battery(self):
        self.assertIsNone(battery_line(None))

    def test_fmt_time_left(self):
        self.assertEqual(fmt_time_left(7800), "2 h 10 min left")
        self.assertEqual(fmt_time_left(3600), "1 h 0 min left")
        self.assertEqual(fmt_time_left(59), "1 min left")


class SystemPowerStatusTest(unittest.TestCase):
    def test_on_battery(self):
        i = battery_info_from(ac=0, flag=0, percent=64, status_flag=0, life=5400, health=73)
        self.assertEqual(i, BatteryInfo(64, False, False, 5400, False, 73))

    def test_charging_and_saver(self):
        i = battery_info_from(ac=1, flag=8, percent=50, status_flag=1, life=0xFFFFFFFF, health=None)
        self.assertTrue(i.plugged and i.charging and i.saver)
        self.assertIsNone(i.secsleft)

    def test_no_battery_or_unknown(self):
        self.assertIsNone(battery_info_from(1, 128, 255, 0, 0xFFFFFFFF, None))   # no system battery
        self.assertIsNone(battery_info_from(1, 255, 50, 0, 0xFFFFFFFF, None))    # unknown status
        self.assertIsNone(battery_info_from(1, 0, 255, 0, 0xFFFFFFFF, None))     # unknown percent


class BatteryHealthTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "battery-report.xml"
        self.now = 0.0

    def test_parse_real_values(self):
        self.assertEqual(parse_battery_report(REPORT), 73)      # 41965 / 57488

    def test_parse_missing_or_zero(self):
        self.assertIsNone(parse_battery_report(b"<BatteryReport><Batteries/></BatteryReport>"))
        self.assertIsNone(parse_battery_report(REPORT.replace(b"57488", b"0")))

    def test_refresh_daily_and_retry_after_failure(self):
        calls = []

        def writer(path):
            calls.append(path)
            if len(calls) == 2:
                raise RuntimeError("powercfg failed")
            path.write_bytes(REPORT)

        h = BatteryHealth(self.path, writer=writer, clock=lambda: self.now)
        self.assertTrue(h.claim())
        self.assertFalse(h.claim())          # already running
        h.refresh()
        self.assertEqual(h.value, 73)
        self.now = 23 * 3600
        self.assertFalse(h.claim())          # not due yet
        self.now = 24 * 3600
        self.assertTrue(h.claim())
        h.refresh()                          # fails: keeps the old value, retries in an hour
        self.assertEqual(h.value, 73)
        self.now += 1800
        self.assertFalse(h.claim())
        self.now += 1800
        self.assertTrue(h.claim())


class FakeSettings:
    def __init__(self, notifications=True, enabled=True, levels=None):
        self.notifications = notifications
        self.brightness_enabled = enabled
        self.levels = {PERFORMANCE: None, BATTERY: 40} if levels is None else levels

    def brightness_for(self, plan):
        return self.levels.get(plan)


class FakeBrightness:
    def __init__(self, level=50, fail=False):
        self.level = level
        self.fail = fail
        self.sets = []

    def get(self):
        if self.fail:
            raise RuntimeError("WMI not available")
        return self.level

    def set(self, level):
        self.sets.append(level)
        self.level = level
        return level


class ModeExtrasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = StateStore(Path(self.tmp.name) / "state.json")
        self.store.save(BATTERY)
        self.screen = FakeBrightness(50)
        self.notes = []

    def extras(self, **kw):
        return ModeExtras(FakeSettings(**kw), self.screen, self.store, self.notes.append)

    def test_battery_switch_notifies_and_dims_with_restore_point(self):
        self.extras().on_switched(BATTERY, changed=True)
        self.assertEqual(self.notes, ["Switched to Battery mode"])
        self.assertEqual(self.screen.sets, [40])
        self.assertEqual(self.store.load_extra("brightness"), {"before": 50, "set": 40})
        self.assertEqual(self.store.load(), BATTERY)          # mode kept next to it

    def test_already_active_no_notification_but_brightness_applied(self):
        self.extras().on_switched(BATTERY, changed=False)
        self.assertEqual(self.notes, [])
        self.assertEqual(self.screen.sets, [40])

    def test_notifications_off(self):
        self.extras(notifications=False).on_switched(PERFORMANCE, changed=True)
        self.assertEqual(self.notes, [])

    def test_brightness_off_changes_nothing(self):
        self.extras(enabled=False).on_switched(BATTERY, changed=True)
        self.assertEqual(self.screen.sets, [])
        self.assertIsNone(self.store.load_extra("brightness"))

    def test_performance_leaves_brightness_and_keeps_restore_point(self):
        x = self.extras()
        x.on_switched(BATTERY, True)
        x.on_switched(PERFORMANCE, True)
        self.assertEqual(self.screen.sets, [40])
        self.assertEqual(self.notes, ["Switched to Battery mode", "Switched to Performance mode"])
        self.assertEqual(self.store.load_extra("brightness"), {"before": 50, "set": 40})

    def test_repeat_switch_keeps_the_original_level(self):
        x = self.extras()
        x.on_switched(BATTERY, True)
        x.on_switched(PERFORMANCE, True)
        x.on_switched(BATTERY, True)           # screen still at 40: "before" stays 50
        self.assertEqual(self.store.load_extra("brightness"), {"before": 50, "set": 40})
        x.put_back()
        self.assertEqual(self.screen.level, 50)

    def test_user_change_becomes_the_new_restore_point(self):
        x = self.extras()
        x.on_switched(BATTERY, True)
        self.screen.level = 70                 # you changed it
        x.on_switched(BATTERY, True)
        self.assertEqual(self.store.load_extra("brightness"), {"before": 70, "set": 40})

    def test_put_back_restores_and_clears(self):
        x = self.extras()
        x.on_switched(BATTERY, True)
        x.put_back()
        self.assertEqual(self.screen.sets, [40, 50])
        self.assertIsNone(self.store.load_extra("brightness"))
        self.assertEqual(self.store.load(), BATTERY)

    def test_put_back_leaves_your_own_level(self):
        x = self.extras()
        x.on_switched(BATTERY, True)
        self.screen.level = 80
        x.put_back()
        self.assertEqual(self.screen.level, 80)
        self.assertEqual(self.screen.sets, [40])
        self.assertIsNone(self.store.load_extra("brightness"))

    def test_put_back_without_restore_point_does_nothing(self):
        self.extras().put_back()
        self.assertEqual(self.screen.sets, [])

    def test_restore_point_survives_restart(self):
        self.extras().on_switched(BATTERY, True)
        again = ModeExtras(FakeSettings(), self.screen, StateStore(self.store.path), self.notes.append)
        again.put_back()
        self.assertEqual(self.screen.level, 50)

    def test_errors_are_not_fatal(self):
        self.screen.fail = True
        x = self.extras()
        x.on_switched(BATTERY, True)           # must not raise
        x.put_back()
        self.assertEqual(self.notes, ["Switched to Battery mode"])

        def bad_notify(text):
            raise RuntimeError("no tray")
        self.screen.fail = False
        ModeExtras(FakeSettings(), self.screen, self.store, bad_notify).on_switched(BATTERY, True)
        self.assertEqual(self.screen.sets, [40])


class PlanChangedTest(unittest.TestCase):
    def test_output_parsing(self):
        self.assertFalse(plan_changed("Already active: Nitro Battery"))
        self.assertTrue(plan_changed("Active: Nitro Battery (266b634d-0c58-4d94-960e-c66bbd35d186)"))


if __name__ == "__main__":
    unittest.main()
