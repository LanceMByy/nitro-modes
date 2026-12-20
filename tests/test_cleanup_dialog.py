"""Tests for the clean-up dialog and result text. Nothing is deleted or launched.

The last tests open the real Tk window for a moment and press its buttons automatically.
"""

import guard  # noqa: F401  (must stay first: no real power-plan changes in tests)

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from cleanup_dialog import describe_items, fmt_size, format_result, show_cleanup_dialog  # noqa: E402

GB = 1024 ** 3


def measure(configured=True, selected=("Temporary Files", "Thumbnail Cache"), blocked=(), win_readable=False):
    return {
        "UserTemp": {"Path": r"C:\Users\x\AppData\Local\Temp", "OldBytes": int(1.5 * GB), "OldFiles": 1200,
                     "TotalBytes": 2 * GB},
        "WindowsTemp": ({"Path": r"C:\Windows\Temp", "Readable": True, "OldBytes": 5 * 1024 ** 2, "OldFiles": 3}
                        if win_readable else {"Path": r"C:\Windows\Temp", "Readable": False}),
        "RecycleBin": {"Bytes": 3 * GB, "Items": 259},
        "DiskCleanup": {"Configured": configured, "Selected": list(selected), "Blocked": list(blocked)},
        "FreeBytes": 80 * GB,
        "IsAdmin": False,
    }


class DescribeTest(unittest.TestCase):
    def test_four_items_in_order_recycle_bin_unchecked(self):
        rows = describe_items(measure())
        self.assertEqual([r["key"] for r in rows], ["UserTemp", "WindowsTemp", "DiskCleanup", "RecycleBin"])
        self.assertEqual([r["default"] for r in rows], [True, True, True, False])

    def test_sizes_shown(self):
        rows = {r["key"]: r for r in describe_items(measure(win_readable=True))}
        self.assertIn("1.50 GB older than 1 day", rows["UserTemp"]["title"])
        self.assertIn("5.0 MB", rows["WindowsTemp"]["title"])
        self.assertIn("3.00 GB, 259 items", rows["RecycleBin"]["title"])
        self.assertIn("Permanent", rows["RecycleBin"]["detail"])

    def test_windows_temp_unreadable_says_needs_admin(self):
        rows = {r["key"]: r for r in describe_items(measure())}
        self.assertIn("needs admin", rows["WindowsTemp"]["title"])

    def test_disk_cleanup_first_run_and_blocked(self):
        first = {r["key"]: r for r in describe_items(measure(configured=False, selected=()))}
        self.assertIn("first run", first["DiskCleanup"]["title"])
        blocked = {r["key"]: r for r in describe_items(measure(blocked=["Update Cleanup (cleans WinSxS)"]))}
        self.assertIn("SKIPPED", blocked["DiskCleanup"]["detail"])

    def test_fmt_size(self):
        self.assertEqual(fmt_size(None), "unknown size")
        self.assertEqual(fmt_size(-1), "unknown size")
        self.assertEqual(fmt_size(2048), "2 KB")
        self.assertEqual(fmt_size(3 * 1024 ** 2), "3.0 MB")

    def test_format_result(self):
        text = format_result({
            "Items": {"UserTemp": {"FreedBytes": GB, "Note": "10 files deleted, 2 in use/skipped"},
                      "RecycleBin": {"FreedBytes": 0, "Note": "0 items removed"}},
            "TotalFreedBytes": GB, "FreeBefore": 80 * GB, "FreeAfter": 81 * GB, "LogFile": r"C:\l.log"})
        self.assertIn("Your Temp: 1.00 GB freed (10 files deleted, 2 in use/skipped)", text)
        self.assertIn("Total freed: 1.00 GB", text)
        self.assertIn("80.00 GB -> 81.00 GB", text)


class BigNumbersTest(unittest.TestCase):
    """Byte counts over 2 GB, as written by Clean-Nitro.ps1 (PowerShell UTF-8 JSON with BOM)."""

    BIG = 3_090_201_405
    FIVE = 5 * GB

    def test_format_result_over_2gb(self):
        text = format_result({
            "Items": {"RecycleBin": {"FreedBytes": self.BIG, "Note": "259 items removed"},
                      "UserTemp": {"FreedBytes": self.FIVE, "Note": ""}},
            "TotalFreedBytes": self.BIG + self.FIVE,
            "FreeBefore": 80 * GB, "FreeAfter": 80 * GB + self.BIG + self.FIVE})
        self.assertIn("Recycle Bin: 2.88 GB freed (259 items removed)", text)
        self.assertIn("Your Temp: 5.00 GB freed", text)
        self.assertIn("Total freed: 7.88 GB", text)
        self.assertIn("80.00 GB -> 87.88 GB", text)

    def test_result_file_with_bom_and_big_numbers_parses(self):
        import json
        import tempfile
        raw = ('\ufeff{"Items":{"RecycleBin":{"FreedBytes":3090201405,"Note":"259 items removed"}},'
               '"TotalFreedBytes":3090201405,"FreeBefore":85899345920,"FreeAfter":88989547325,'
               '"LogFile":"C:\\\\x.log"}')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.json"
            p.write_text(raw, encoding="utf-8")
            res = json.loads(p.read_text(encoding="utf-8-sig"))   # as nitro_modes.py reads it
        self.assertEqual(res["Items"]["RecycleBin"]["FreedBytes"], self.BIG)
        self.assertIn("Recycle Bin: 2.88 GB freed", format_result(res))


class DialogTest(unittest.TestCase):
    def test_cancel_returns_none(self):
        self.assertIsNone(show_cleanup_dialog(measure(), _auto=lambda root, *a: root.destroy()))

    def test_ok_with_defaults_excludes_recycle_bin(self):
        res = show_cleanup_dialog(measure(), _auto=lambda root, v, rp, btn, ok: ok())
        self.assertEqual(res, {"items": ["UserTemp", "WindowsTemp", "DiskCleanup"], "repick": False})

    def test_nothing_ticked_disables_ok_and_repick_preset_when_blocked(self):
        seen = {}

        def auto(root, vars_, repick, ok_btn, ok):
            seen["repick"] = repick.get()
            for v in vars_.values():
                v.set(False)
            seen["disabled"] = ok_btn.instate(["disabled"])
            vars_["RecycleBin"].set(True)
            seen["enabled_again"] = not ok_btn.instate(["disabled"])
            ok()

        res = show_cleanup_dialog(measure(blocked=["Update Cleanup (cleans WinSxS)"]), _auto=auto)
        self.assertTrue(seen["repick"])
        self.assertTrue(seen["disabled"])
        self.assertTrue(seen["enabled_again"])
        self.assertEqual(res, {"items": ["RecycleBin"], "repick": True})


if __name__ == "__main__":
    unittest.main()
