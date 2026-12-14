# -*- coding: utf-8 -*-
import datetime as dt
from decimal import Decimal
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "energy_runtime"))
import energy_data
import plot_kmafcst
import plot_obsmap
from tools.persist_verification import merge_file
import vilage_d1


class VilageD1Tests(unittest.TestCase):
    def test_eight_city_weights_and_grids_match_existing_system(self):
        self.assertEqual(list(vilage_d1.CITY_ORDER), list(energy_data.WEIGHTS.keys()))
        self.assertEqual(sum(vilage_d1.WEIGHTS.values()), Decimal("1.0000"))
        for city, w in energy_data.WEIGHTS.items():
            self.assertEqual(vilage_d1.WEIGHTS[city], Decimal(str(w)))
            self.assertEqual(vilage_d1.CITY_GRID_8[city], plot_kmafcst.CITY_GRID[city])

    def test_weighted_8city_matches_2_decimal_and_energy_1_decimal_round_half_up(self):
        self.assertEqual(vilage_d1.weighted_8city(dict.fromkeys(vilage_d1.CITY_ORDER, 1.25), "0.1"), 1.3)
        self.assertEqual(vilage_d1.weighted_8city(dict.fromkeys(vilage_d1.CITY_ORDER, -1.25), "0.1"), -1.3)
        self.assertEqual(vilage_d1.weighted_8city(dict.fromkeys(vilage_d1.CITY_ORDER, 1.255), "0.01"), 1.26)
        sample_cities = {
            "서울": 6.0, "인천": 6.0, "수원": 7.0, "원주": 7.0,
            "대전": 8.0, "대구": 10.0, "광주": 10.0, "부산": 13.0,
        }
        self.assertEqual(vilage_d1.weighted_8city(sample_cities, "0.01"), 8.33)
        self.assertEqual(vilage_d1.weighted_8city(sample_cities, "0.1"), energy_data.weighted(sample_cities))

        partial = dict(sample_cities)
        partial["원주"] = None
        self.assertIsNone(vilage_d1.weighted_8city(partial))
        missing = dict(sample_cities)
        missing.pop("부산")
        self.assertIsNone(vilage_d1.weighted_8city(missing))

    def test_city_feel_temp_matches_plot_obsmap_formula_and_never_invents_missing(self):
        cases = [
            (-5.0, 50.0, 3.5),   # 겨울 풍속냉각
            (-5.0, 50.0, 1.0),   # 겨울 약풍 (<1.3 m/s) -> 기온 그대로
            (10.0, 60.0, 2.0),   # 경계 Ta == 10.0
            (15.0, 60.0, 4.0),   # 중간 구간 (10 < Ta < 20) -> 기온 그대로
            (20.0, 75.0, 2.5),   # 경계 Ta == 20.0 여름형
            (31.0, 80.0, 1.5),   # 여름 폭염·고습도
        ]
        for ta, reh, wsd in cases:
            expected = float(plot_obsmap.feel_temp([ta], [reh], [wsd])[0])
            got = vilage_d1.city_feel_temp(ta, reh, wsd)
            self.assertIsNotNone(got)
            self.assertAlmostEqual(got, expected, places=9)

        self.assertIsNone(vilage_d1.city_feel_temp(-2.0, 55.0, None))
        self.assertIsNone(vilage_d1.city_feel_temp(26.0, None, 2.0))
        self.assertEqual(vilage_d1.city_feel_temp(14.5, None, None), 14.5)

    def test_candidate_issues_cover_all_eight_daily_announcements_with_15min_grace(self):
        now = dt.datetime(2026, 12, 14, 14, 20)
        got = vilage_d1.candidate_issues(now=now, lookback_days=1)
        self.assertEqual(
            got,
            [
                "2026121302", "2026121305", "2026121308", "2026121311",
                "2026121314", "2026121317", "2026121320", "2026121323",
                "2026121402", "2026121405", "2026121408", "2026121411",
                "2026121414",
            ],
        )
        before_grace = vilage_d1.candidate_issues(now=dt.datetime(2026, 12, 14, 14, 10), lookback_days=0)
        self.assertEqual(before_grace, ["2026121402", "2026121405", "2026121408", "2026121411"])

    def test_d1_hours_00_23_and_01_24_modes_and_xlsx_export(self):
        issue = "2026121414"
        target = "20261215"
        fake_responses = {}
        for idx, city in enumerate(vilage_d1.CITY_ORDER):
            nx, ny = vilage_d1.CITY_GRID_8[city]
            tmp = {f"20261214{h:02d}": 99.0 for h in range(15, 24)}
            tmp.update({f"{target}{h:02d}": float(h - 5 + idx * 0.5) for h in range(24)})
            tmp["2026121600"] = float(24 - 5 + idx * 0.5)  # 익일 00:00 (24시 전환용)
            tmp["2026121601"] = -99.0
            wsd = {f"{target}{h:02d}": 2.0 for h in range(24)}
            wsd["2026121600"] = 2.0
            reh = {f"{target}{h:02d}": 60.0 for h in range(24)}
            reh["2026121600"] = 60.0
            fake_responses[(nx, ny)] = {"TMP": tmp, "WSD": wsd, "REH": reh}

        calls = []

        def fake_fetch(nx, ny, bdt, key, cats=vilage_d1.CATS, retries=2):
            calls.append((nx, ny, bdt))
            return fake_responses[(nx, ny)]

        with tempfile.TemporaryDirectory() as tmp:
            verif = Path(tmp) / "verif"
            site = Path(tmp) / "site"
            orig_fetch = vilage_d1.fetch
            vilage_d1.fetch = fake_fetch
            try:
                status = vilage_d1.collect(verif, issues=[issue], key="dummy-key")
                self.assertEqual(status[issue], "fetched")
                self.assertEqual(len(calls), 8)
                status2 = vilage_d1.collect(verif, issues=[issue], key="dummy-key")
                self.assertEqual(status2[issue], "cached")
                self.assertEqual(len(calls), 8)
            finally:
                vilage_d1.fetch = orig_fetch

            idx_doc = vilage_d1.export(site, verif)
            self.assertEqual(len(idx_doc["days"]), 1)
            day_doc = json.loads((site / "vilage_d1/days/20261214.json").read_text(encoding="utf-8"))
            rec = day_doc["issues"][issue]
            self.assertEqual(rec["hours"], list(range(1, 25)))
            self.assertEqual(rec["fcst_times"][0], "00:00")
            self.assertEqual(rec["fcst_times"][23], "23:00")
            self.assertEqual(rec["seoul_temp"][0], -5.0)
            self.assertEqual(rec["seoul_temp"][23], 18.0)
            self.assertEqual(rec["next_00"]["seoul_temp"], 19.0)

            shifted = vilage_d1.slice_issue_for_mode(rec, "01_24")
            self.assertEqual(shifted["fcst_times"][0], "01:00")
            self.assertEqual(shifted["fcst_times"][23], "24:00(익일00:00)")
            self.assertEqual(shifted["seoul_temp"][0], -4.0)
            self.assertEqual(shifted["seoul_temp"][23], 19.0)

            for mode in ("00_23", "01_24"):
                xlsx_bytes = vilage_d1.build_issue_xlsx(rec, mode)
                with zipfile.ZipFile(io.BytesIO(xlsx_bytes), "r") as zf:
                    wb = ET.fromstring(zf.read("xl/workbook.xml"))
                    sheet_names = [el.attrib["name"] for el in wb.iter() if el.tag.endswith("sheet")]
                    self.assertEqual(sheet_names, ["D+1_요약(1-24시)", "8대도시_상세"])

    def test_persist_verification_three_way_json_merge_preserves_concurrent_issues(self):
        base = json.dumps({"2026121402": {"서울": {"TMP": {"00": -1.0}}}}).encode("utf-8")
        local = json.dumps({
            "2026121402": {"서울": {"TMP": {"00": -1.0}}},
            "2026121405": {"서울": {"TMP": {"00": -2.0}}},
        }).encode("utf-8")
        remote = json.dumps({
            "2026121402": {"서울": {"TMP": {"00": -1.0}}, "부산": {"TMP": {"00": 4.0}}},
        }).encode("utf-8")
        merged = json.loads(merge_file("verification/vilage_d1/20261214.json", base, local, remote).decode("utf-8"))
        self.assertEqual(merged["2026121402"]["부산"]["TMP"]["00"], 4.0)
        self.assertEqual(merged["2026121405"]["서울"]["TMP"]["00"], -2.0)


if __name__ == "__main__":
    unittest.main()
