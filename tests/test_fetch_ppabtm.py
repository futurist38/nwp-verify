import csv
import datetime as dt
import io
import json
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import fetch_ppabtm
from tools import persist_verification


class TestFetchPpabtm(unittest.TestCase):
    def test_hourly_fetch_covers_overlapping_five_minute_packets(self):
        start = dt.datetime(2026, 12, 29, 9)
        times = [(start + dt.timedelta(minutes=5 * i)).strftime("%Y%m%d%H%M%S")
                 for i in range(48)]

        def response(keys):
            items = [{"baseDateTime": key, "pEsmw": 10} for key in reversed(keys)]
            items.append({"baseDateTime": keys[-1], "pEsmw": 20})
            body = {"items": {"item": items}}
            return io.BytesIO(json.dumps({"response": {"body": body}}).encode())

        with tempfile.TemporaryDirectory() as td, patch(
            "fetch_ppabtm.urllib.request.urlopen", side_effect=[response(times[:35]), response(times[13:])]
        ) as urlopen:
            for keys in (times[:35], times[13:]):
                rows = fetch_ppabtm.fetch_latest("test")
                query = parse_qs(urlsplit(urlopen.call_args.args[0].full_url).query)
                self.assertEqual(query["numOfRows"], ["36"])
                self.assertEqual([row["baseDateTime"] for row in rows], keys)
                self.assertEqual(rows[-1]["ppa_mw"], "20.000")
                paths = fetch_ppabtm.upsert_rows(rows, td)
            with paths[0].open(encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                self.assertEqual(reader.fieldnames, fetch_ppabtm.FIELDNAMES)
                self.assertEqual([row["baseDateTime"] for row in reader], times)

    def test_invalid_time_and_non_finite_power(self):
        self.assertIsNone(fetch_ppabtm.parse_item({"baseDateTime": "20260230120000"}))
        row = fetch_ppabtm.parse_item({
            "baseDateTime": "20261229130000", "pEsmw": "nan", "bEmsw": "inf",
            "fuelPwr8": "bad", "fuelPwr9": "-inf",
        })
        for key in ("ppa_mw", "btm_mw", "total_pv_mw", "wind_mw"):
            self.assertEqual(row[key], "0.000")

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
        keys = ["20261229090000", "20261229090500", "20261229091000"]
        rows = [fetch_ppabtm.parse_item({"baseDateTime": key}) for key in keys]
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as remote:
            left = fetch_ppabtm.upsert_rows(rows[:2], local)[0].read_bytes()
            right = fetch_ppabtm.upsert_rows(rows[1:], remote)[0].read_bytes()
        merged = persist_verification.merge_file("verification/ppabtm/2026-12.csv", None, left, right)
        reader = csv.DictReader(io.StringIO(merged.decode("utf-8-sig")))
        self.assertEqual(reader.fieldnames, fetch_ppabtm.FIELDNAMES)
        self.assertEqual([row["baseDateTime"] for row in reader], keys)


if __name__ == "__main__":
    unittest.main()
