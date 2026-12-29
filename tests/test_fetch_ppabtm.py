import csv
import tempfile
import unittest
from pathlib import Path

import fetch_ppabtm
from tools import persist_verification


class TestFetchPpabtm(unittest.TestCase):
    def test_parse_item_and_upsert_dedup(self):
        item1 = {
            "baseDateTime": "20261229130000",
            "fuelPwr8": 6839.2,
            "pEsmw": 13500.5,
            "bEmsw": 4200.25,
            "fuelPwr9": 810.0,
            "fuelPwrTot": 72100.0,
        }
        item2 = {
            "baseDateTime": "20261229130000",
            "fuelPwr8": 6840.0,
            "pEsmw": 13510.0,
            "bEmsw": 4210.0,
            "fuelPwr9": 815.0,
            "fuelPwrTot": 72150.0,
        }
        r1 = fetch_ppabtm.parse_item(item1, fetched_utc="2026-12-29T04:05:00Z")
        r2 = fetch_ppabtm.parse_item(item2, fetched_utc="2026-12-29T04:10:00Z")
        self.assertEqual(r1["kst_iso"], "2026-12-29 13:00")
        self.assertEqual(r1["ppabtm_mw"], "17700.750")
        self.assertEqual(r1["total_pv_mw"], "24539.950")

        with tempfile.TemporaryDirectory() as td:
            fetch_ppabtm.upsert_rows([r1], td)
            paths = fetch_ppabtm.upsert_rows([r2], td)
            self.assertEqual(len(paths), 1)
            with paths[0].open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["ppabtm_mw"], "17720.000")

    def test_persist_verification_has_ppabtm_key(self):
        self.assertIn("ppabtm", persist_verification.KEYS)
        self.assertEqual(persist_verification.KEYS["ppabtm"], ("baseDateTime",))


if __name__ == "__main__":
    unittest.main()
