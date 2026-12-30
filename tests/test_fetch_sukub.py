import codecs
from contextlib import redirect_stderr, redirect_stdout
import csv
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.error import URLError

import fetch_sukub
from tools import persist_verification


STAMP = "20261229130500"
FETCHED = "2026-12-29T04:06:00Z"


def response(items, code="00"):
    data = {"header": {"resultCode": code, "resultMsg": "test"},
            "body": {"items": {"item": items}}}
    return io.BytesIO(json.dumps({"response": data}).encode())


def reading(stamp, reserve=None):
    return fetch_sukub.parse_item({"baseDatetime": stamp, "suppReservePwr": reserve}, FETCHED)


class TestParseItem(unittest.TestCase):
    def test_canonical_fields_and_precision(self):
        row = fetch_sukub.parse_item({
            "baseDatetime": STAMP, "suppAbility": 82000, "currPwrTot": "73123.4567",
            "forecastLoad": 75100.25, "suppReservePwr": 8876.5433,
            "suppReserveRate": "12.139", "operReservePwr": 5200.5, "operReserveRate": 7.1,
        }, FETCHED)
        self.assertEqual(row, {
            "baseDateTime": STAMP, "kst_iso": "2026-12-29 13:05",
            "supp_ability_mw": "82000.000", "curr_pwr_tot_mw": "73123.457",
            "forecast_load_mw": "75100.250", "supp_reserve_mw": "8876.543",
            "supp_reserve_rate": "12.14", "oper_reserve_mw": "5200.500",
            "oper_reserve_rate": "7.10", "fetched_utc": FETCHED,
        })

    def test_gateway_aliases(self):
        row = fetch_sukub.parse_item({
            "baseDateTime": STAMP, "supplyCapac": 1, "presentLoad": 2,
            "maxForecastDemand": 3, "supplyRese": 4, "supplyReseRate": 5,
            "operRese": 6, "operReseRate": 7,
        })
        self.assertEqual(row["baseDateTime"], STAMP)
        self.assertEqual(row["supp_ability_mw"], "1.000")
        self.assertEqual(row["curr_pwr_tot_mw"], "2.000")
        self.assertEqual(row["forecast_load_mw"], "3.000")
        self.assertEqual(row["supp_reserve_mw"], "4.000")
        self.assertEqual(row["supp_reserve_rate"], "5.00")
        self.assertEqual(row["oper_reserve_mw"], "6.000")
        self.assertEqual(row["oper_reserve_rate"], "7.00")
        self.assertRegex(row["fetched_utc"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")

        row = fetch_sukub.parse_item({
            "baseDatetime": "", "stdHour": int(STAMP), "currPwrTot": " ",
            "currPwr": 8, "maxPredDemnd": 9,
        })
        self.assertEqual(row["baseDateTime"], STAMP)
        self.assertEqual(row["curr_pwr_tot_mw"], "8.000")
        self.assertEqual(row["forecast_load_mw"], "9.000")

    def test_missing_invalid_and_non_finite_are_blank(self):
        row = fetch_sukub.parse_item({
            "baseDatetime": STAMP, "suppAbility": None, "currPwrTot": " ",
            "forecastLoad": "bad", "suppReserveRate": "NaN",
            "operReservePwr": float("inf"), "operReserveRate": "-inf",
        })
        for field in fetch_sukub.NUMERIC_FIELDS:
            self.assertEqual(row[field], "", field)
        for reserve in (None, "", " ", False, "bad", "NaN", "inf", "-inf"):
            with self.subTest(reserve=reserve):
                self.assertEqual(reading(STAMP, reserve)["supp_reserve_mw"], "")

    def test_reported_zero_takes_precedence_over_alias(self):
        row = fetch_sukub.parse_item({
            "baseDatetime": STAMP, "suppReservePwr": 0, "supplyRese": 57,
            "suppReserveRate": "0", "supplyReseRate": 1,
        })
        self.assertEqual(row["supp_reserve_mw"], "0.000")
        self.assertEqual(row["supp_reserve_rate"], "0.00")

    def test_invalid_timestamp_rejected(self):
        self.assertIsNone(fetch_sukub.parse_item({}))
        for stamp in ("", "202612291305", "2026122913050a", "20260229130500",
                      "20261229240000", "20261229130560", STAMP + "0"):
            with self.subTest(stamp=stamp):
                self.assertIsNone(fetch_sukub.parse_item({"baseDatetime": stamp}))


class TestFetchLatest(unittest.TestCase):
    @patch("fetch_sukub.urllib.request.urlopen")
    def test_single_item_and_raw_key(self, urlopen):
        urlopen.return_value = response({"baseDatetime": STAMP, "suppReservePwr": 0})
        rows = fetch_sukub.fetch_latest("a+b/c=")
        self.assertEqual([r["supp_reserve_mw"] for r in rows], ["0.000"])
        self.assertEqual(urlopen.call_args.args[0].full_url,
                         "https://apis.data.go.kr/B552115/Sukub5mToday/getSukub5mToday"
                         "?serviceKey=a%2Bb%2Fc%3D&pageNo=1&numOfRows=36&dataType=json")

    @patch("fetch_sukub.urllib.request.urlopen")
    def test_list_sorted_deduped_and_pre_encoded_key(self, urlopen):
        earlier = "20261229130000"
        urlopen.return_value = response([
            {"stdHour": STAMP, "currPwr": 1}, None, {"stdHour": "invalid"},
            {"baseDateTime": earlier}, {"baseDatetime": STAMP, "currPwrTot": 2},
        ])
        rows = fetch_sukub.fetch_latest("a%2Bb%3D", rows=288)
        self.assertEqual([r["baseDateTime"] for r in rows], [earlier, STAMP])
        self.assertEqual(rows[-1]["curr_pwr_tot_mw"], "2.000")
        self.assertIn("?serviceKey=a%2Bb%3D&pageNo=1&numOfRows=288&dataType=json",
                      urlopen.call_args.args[0].full_url)

    @patch("fetch_sukub.urllib.request.urlopen")
    def test_empty_items(self, urlopen):
        urlopen.return_value = response(None)
        self.assertEqual(fetch_sukub.fetch_latest("key"), [])

    @patch("fetch_sukub.time.sleep")
    @patch("fetch_sukub.urllib.request.urlopen")
    def test_api_error_code_rejected_after_retries(self, urlopen, sleep):
        urlopen.side_effect = [response({"baseDatetime": STAMP}, "30") for _ in range(2)]
        with self.assertRaisesRegex(RuntimeError, "Sukub5mToday") as error:
            fetch_sukub.fetch_latest("key", retries=2)
        self.assertIn("30", str(error.exception.__cause__))
        self.assertEqual(urlopen.call_count, 2)
        sleep.assert_called_once_with(2)

    @patch("fetch_sukub.time.sleep")
    @patch("fetch_sukub.urllib.request.urlopen")
    def test_transient_network_and_json_errors_recover(self, urlopen, sleep):
        urlopen.side_effect = [URLError("timeout"), io.BytesIO(b"<html>"),
                               response([{"stdHour": STAMP}])]
        rows = fetch_sukub.fetch_latest("key")
        self.assertEqual([r["baseDateTime"] for r in rows], [STAMP])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4])


class TestStorage(unittest.TestCase):
    def test_overlap_and_month_boundary(self):
        previous = reading("20261231234500", 2)
        first = reading("20261231235000", 1)
        last = reading("20261231235500", 0)
        midnight = reading("20270101000000")
        with tempfile.TemporaryDirectory() as td:
            fetch_sukub.upsert_rows([previous, reading(last["baseDateTime"], 12)], td)
            paths = fetch_sukub.upsert_rows([midnight, first, first, last], td)
            directory = Path(td) / "sukub"
            self.assertEqual(paths, [directory / "2026-12.csv", directory / "2027-01.csv"])
            for path, expected in zip(paths, ([previous, first, last], [midnight])):
                self.assertTrue(path.read_bytes().startswith(codecs.BOM_UTF8))
                with path.open(encoding="utf-8-sig", newline="") as f:
                    reader = csv.DictReader(f)
                    self.assertEqual(reader.fieldnames, fetch_sukub.FIELDNAMES)
                    self.assertEqual(list(reader), expected)

    def test_failed_replace_leaves_original_intact(self):
        with tempfile.TemporaryDirectory() as td:
            path = fetch_sukub.upsert_rows([reading(STAMP, 10)], td)[0]
            original = path.read_bytes()
            with patch("fetch_sukub.os.replace", side_effect=OSError), self.assertRaises(OSError):
                fetch_sukub.upsert_rows([reading(STAMP, 0)], td)
            self.assertEqual(path.read_bytes(), original)
            self.assertFalse(path.with_suffix(".csv.tmp").exists())

    def test_merge_csv_keeps_concurrent_rows_and_complete_reserve(self):
        self.assertEqual(persist_verification.KEYS["sukub"], ("baseDateTime",))
        first = reading("20261229130000", 6)
        middle = reading(STAMP, 0)
        last = reading("20261229131000", 8)
        with tempfile.TemporaryDirectory() as local, tempfile.TemporaryDirectory() as remote:
            left = fetch_sukub.upsert_rows([first, middle], local)[0].read_bytes()
            right = fetch_sukub.upsert_rows([reading(STAMP), last], remote)[0].read_bytes()
        merged = persist_verification.merge_csv("verification/sukub/2026-12.csv", None, left, right)
        reader = csv.DictReader(io.StringIO(merged.decode("utf-8-sig")))
        self.assertEqual(reader.fieldnames, fetch_sukub.FIELDNAMES)
        self.assertEqual(list(reader), [first, middle, last])


class TestMain(unittest.TestCase):
    @patch.dict(os.environ, {}, clear=True)
    @patch("sys.argv", ["fetch_sukub.py"])
    @patch("fetch_sukub.fetch_latest")
    def test_missing_key_skips_collection(self, fetch):
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(fetch_sukub.main(), 0)
        self.assertIn("KPX_API_KEY", output.getvalue())
        fetch.assert_not_called()

    @patch.dict(os.environ, {"KPX_API_KEY": " test-key "})
    @patch("fetch_sukub.fetch_latest", return_value=[reading(STAMP, 0)])
    def test_full_day_cli(self, fetch):
        with tempfile.TemporaryDirectory() as td, redirect_stdout(io.StringIO()), patch(
            "sys.argv", ["fetch_sukub.py", "--rows", "288", "--verif-dir", td]
        ):
            self.assertEqual(fetch_sukub.main(), 0)
            fetch.assert_called_once_with("test-key", rows=288)
            self.assertTrue((Path(td) / "sukub" / "2026-12.csv").is_file())

    def test_out_of_range_rows(self):
        for count in ("0", "289"):
            with self.subTest(count=count), redirect_stderr(io.StringIO()), patch(
                "sys.argv", ["fetch_sukub.py", "--rows", count]
            ), self.assertRaises(SystemExit) as error:
                fetch_sukub.main()
            self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
