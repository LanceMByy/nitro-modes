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
        for gone in ("notifications", "brightness"):
            self.assertNotIn(gone, s.data)
        self.assertTrue(s.refresh_enabled)
        self.assertEqual((s.refresh_for(PERFORMANCE), s.refresh_for(BATTERY)), ("max", 60))

    def test_refresh_rate_values(self):
        s = self.load('{"refresh_rate": {"enabled": false, "performance": 144, "battery": null}}')
        self.assertEqual(s.problems, [])
        self.assertFalse(s.refresh_enabled)
        self.assertEqual((s.refresh_for(PERFORMANCE), s.refresh_for(BATTERY)), (144, None))

    def test_bad_refresh_rates_fall_back_one_by_one(self):
        for bad in ('0', '"60"', '"highest"', 'true', '59.9', '5000'):
            s = self.load('{"refresh_rate": {"enabled": false, "battery": %s}}' % bad)
            self.assertEqual(s.refresh_for(BATTERY), 60, bad)
            self.assertFalse(s.refresh_enabled, bad)       # the good value is still used
            self.assertEqual(len(s.problems), 1, bad)
        s = self.load('{"refresh_rate": "fast"}')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))
        s = self.load('{"refresh_rate": {"enabled": 1}}')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))

    def test_refresh_toggle_saves(self):
        s = self.load('{"refresh_rate": {"battery": 60}, "future": 1}')
        s.set_refresh_enabled(False)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"refresh_rate": {"enabled": False, "performance": "max", "battery": 60},
                                 "future": 1})
        self.assertFalse(Settings(self.path).refresh_enabled)

    def test_missing_file_uses_defaults(self):
        s = Settings(self.path)
        self.assertEqual((s.data, s.problems), (DEFAULTS, []))

    def test_bad_json_uses_defaults_and_reports(self):
        s = self.load("{ not json")
        self.assertEqual(s.data, DEFAULTS)
        self.assertEqual(len(s.problems), 1)
        s = self.load('[1, 2]')
        self.assertEqual((s.data, len(s.problems)), (DEFAULTS, 1))

    def test_bom_is_fine(self):
        self.path.write_text('{"future": 1}', encoding="utf-8-sig")
        s = Settings(self.path)
        self.assertEqual((s.data.get("future"), s.problems), (1, []))

    def test_old_feature_keys_are_dropped_on_save(self):
        s = self.load('{"notifications": true, "brightness": {"enabled": true, "battery": 40}, '
                      '"future": {"x": 1}}')
        self.assertEqual(s.problems, [])
        self.assertNotIn("notifications", s.data)
        self.assertNotIn("brightness", s.data)
        s.save()
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved, {"refresh_rate": DEFAULTS["refresh_rate"],
                                 "future": {"x": 1}})       # unknown keys are kept


if __name__ == "__main__":
    unittest.main()
