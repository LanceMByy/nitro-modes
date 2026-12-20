"""config\\settings.json loading, defaults and saving (temp files only)."""

import guard  # noqa: F401  (must stay first: no real power-plan changes in tests)

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from nitro_core import BATTERY, PERFORMANCE  # noqa: E402
from nitro_settings import DEFAULTS, SETTINGS_PATH, Settings  # noqa: E402


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "settings.json"

    def load(self, text):
        self.path.write_text(text, encoding="utf-8")
        return Settings(self.path)

    def test_shipped_file_is_the_safe_defaults(self):
        s = Settings(SETTINGS_PATH)
        self.assertEqual(s.problems, [])
        self.assertEqual(s.data, DEFAULTS)
        self.assertNotIn("notifications", s.data)
        self.assertIsNone(s.brightness_for(PERFORMANCE))
        self.assertEqual(s.brightness_for(BATTERY), 40)

    def test_missing_file_uses_defaults(self):
        s = Settings(self.path)
        self.assertEqual((s.data, s.problems), (DEFAULTS, []))

    def test_bad_json_uses_defaults_and_reports(self):
        s = self.load("{ not json")
        self.assertEqual(s.data, DEFAULTS)
        self.assertEqual(len(s.problems), 1)

    def test_valid_values(self):
        s = self.load('{"brightness": {"enabled": false, "performance": 90, "battery": 25}}')
        self.assertEqual(s.problems, [])
        self.assertFalse(s.brightness_enabled)
        self.assertEqual((s.brightness_for(PERFORMANCE), s.brightness_for(BATTERY)), (90, 25))

    def test_bad_values_fall_back_one_by_one(self):
        for bad in ('0', '150', '"40"', 'true', '40.5'):
            s = self.load('{"brightness": {"enabled": false, "battery": %s}}' % bad)
            self.assertEqual(s.brightness_for(BATTERY), 40, bad)
            self.assertFalse(s.brightness_enabled, bad)   # the good value is still used
            self.assertEqual(len(s.problems), 1, bad)
        s = self.load('{"brightness": "dim"}')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))
        s = self.load('{"brightness": {"enabled": "yes"}}')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))
        s = self.load('[1, 2]')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))

    def test_bom_is_fine(self):
        self.path.write_text('{"brightness": {"battery": 30}}', encoding="utf-8-sig")
        self.assertEqual(Settings(self.path).brightness_for(BATTERY), 30)

    def test_old_notifications_key_is_dropped(self):
        s = self.load('{"notifications": true, "brightness": {"battery": 30}}')
        self.assertEqual(s.problems, [])
        self.assertNotIn("notifications", s.data)
        s.set_brightness_enabled(True)
        self.assertNotIn("notifications", json.loads(self.path.read_text(encoding="utf-8")))

    def test_toggle_saves_and_keeps_unknown_keys(self):
        s = self.load('{"refresh_rate": {"battery": 60}, "brightness": {"battery": 30}}')
        s.set_brightness_enabled(False)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["refresh_rate"], {"battery": 60})
        self.assertEqual(saved["brightness"], {"enabled": False, "performance": None, "battery": 30})
        self.assertFalse(Settings(self.path).brightness_enabled)


if __name__ == "__main__":
    unittest.main()
