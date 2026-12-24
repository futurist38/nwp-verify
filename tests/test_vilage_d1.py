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
            tmp = {f"20261214{h:02d}": 3.0 for h in range(15, 24)}
            tmp.update({f"{target}{h:02d}": float(h - 5 + idx * 0.5) for h in range(24)})
            tmp["2026121600"] = float(24 - 5 + idx * 0.5)  # 익일 00:00 (24시 전환용)
            tmp["2026121601"] = -99.0
            wsd = {f"{target}{h:02d}": 2.0 for h in range(24)}
            wsd["2026121600"] = 2.0
            reh = {f"{target}{h:02d}": 60.0 for h in range(24)}
            reh["2026121600"] = 60.0
            for h in range(15, 24):
                wsd[f"20261214{h:02d}"] = 2.0
                reh[f"20261214{h:02d}"] = 60.0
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
            rows = rec["rows48"]
            self.assertEqual(len(rows), 48)
            self.assertEqual(rows[13], [None] * 3)
            self.assertEqual(rows[14][0], 3.0)
            self.assertEqual([rows[h][2] for h in (23, 24, 47)], [-5.0, -4.0, 19.0])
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

    def test_observation_cutoff_rounding_and_late_arrival(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "obs").mkdir()
            path = root / "obs" / "2026-12.csv"
            lines = ["TM,STN,TA,WS,HM"]
            for city in vilage_d1.CITY_ORDER:
                stn = vilage_d1.CITY_OBS_STN[city]
                for h in (2, 3):
                    lines.append(f"2026-12-24 {h:02d}:00:00,{stn},5.0,1.0,60")
            path.write_text("\n".join(lines), encoding="utf-8-sig")
            obs = vilage_d1._observations(root, {"20261224"})
            issue = "2026122402"
            raw = {c: {"TMP": {"D03": 6.7 if c == "서울" else 5.1 if c == "원주" else 5.0}} for c in vilage_d1.CITY_ORDER}
            empty = vilage_d1.hourly_rows(issue, raw, {})
            self.assertIsNone(empty[1][0])
            filled = vilage_d1.hourly_rows(issue, raw, obs, empty)
            self.assertEqual(filled[1], [5.0, 5.0, 5.0])
            self.assertEqual(filled[2], [5.7, None, 6.7])  # 5.74698
            self.assertEqual(vilage_d1.hourly_rows(issue, {}, {}, filled), filled)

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

    def test_fast_grace_minutes_and_wait_latest_sec_retry_on_nodata(self):
        at_12 = dt.datetime(2026, 12, 14, 17, 12)
        self.assertNotIn("2026121417", vilage_d1.candidate_issues(now=at_12, lookback_days=0, grace_minutes=15))
        self.assertIn("2026121417", vilage_d1.candidate_issues(now=at_12, lookback_days=0, grace_minutes=10))

        issue = "2026121417"
        target = "20261215"
        payload = {
            "TMP": {f"{target}{h:02d}": 3.0 for h in range(24)} | {"2026121600": 2.0},
            "WSD": {f"{target}{h:02d}": 1.5 for h in range(24)} | {"2026121600": 1.5},
            "REH": {f"{target}{h:02d}": 55.0 for h in range(24)} | {"2026121600": 55.0},
        }
        for series in payload.values():
            series.update({f"20261214{h:02d}": series["2026121500"] for h in range(18, 24)})
        attempts = {"count": 0}
        slept = []

        def fake_fetch(nx, ny, bdt, key, cats=vilage_d1.CATS, retries=2):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("KMA API error: {'resultCode': '03', 'resultMsg': 'NODATA_ERROR'}")
            return payload

        with tempfile.TemporaryDirectory() as tmp:
            orig_fetch = vilage_d1.fetch
            orig_sleep = vilage_d1.time.sleep
            vilage_d1.fetch = fake_fetch
            vilage_d1.time.sleep = lambda s: slept.append(s)
            try:
                status = vilage_d1.collect(Path(tmp), issues=[issue], key="dummy-key", wait_latest_sec=45)
            finally:
                vilage_d1.fetch = orig_fetch
                vilage_d1.time.sleep = orig_sleep

            self.assertEqual(status[issue], "fetched")
            self.assertEqual(slept, [15])
            self.assertEqual(attempts["count"], 1 + 8)

    def test_publish_site_data_updates_only_vilage_d1_and_preserves_existing_site_tree(self):
        import os
        import subprocess

        def make_raw(temp_base: float) -> dict:
            out = {}
            for city in vilage_d1.CITY_ORDER:
                out[city] = {
                    "TMP": {f"{h:02d}": temp_base for h in range(25)},
                    "WSD": {f"{h:02d}": 2.0 for h in range(25)},
                    "REH": {f"{h:02d}": 50.0 for h in range(25)},
                }
            return out

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            remote = root / "remote.git"
            seed = root / "seed"
            work = root / "work"
            subprocess.run(["git", "init", "--bare", "-q", str(remote)], check=True)

            # Seed origin/site-data with unrelated site files + older vilage_d1 day file
            subprocess.run(["git", "init", "-q", str(seed)], check=True)
            subprocess.run(["git", "-C", str(seed), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(seed), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(seed), "checkout", "-q", "-b", "site-data"], check=True)
            (seed / "manifest.json").write_text('{"keep":true}\n', encoding="utf-8")
            (seed / "archive/20261213").mkdir(parents=True)
            (seed / "archive/20261213/sample.txt").write_text("untouched-asset", encoding="utf-8")
            verif_old = root / "verif_old" / "vilage_d1"
            verif_old.mkdir(parents=True)
            (verif_old / "20261213.json").write_text(
                json.dumps({"2026121323": make_raw(1.0)}), encoding="utf-8"
            )
            vilage_d1.export(seed, root / "verif_old", kmafcst_fallback_days=0)
            subprocess.run(["git", "-C", str(seed), "add", "."], check=True)
            subprocess.run(["git", "-C", str(seed), "commit", "-q", "-m", "seed site-data"], check=True)
            subprocess.run(["git", "-C", str(seed), "remote", "add", "origin", str(remote)], check=True)
            subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "site-data"], check=True)

            # Clone main-like working repo and run partial publish for a new day 20261214
            subprocess.run(["git", "init", "-q", str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.name", "test"], check=True)
            subprocess.run(["git", "-C", str(work), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(work), "remote", "add", "origin", str(remote)], check=True)
            verif_new = work / "verification" / "vilage_d1"
            verif_new.mkdir(parents=True)
            (verif_new / "20261214.json").write_text(
                json.dumps({"2026121417": make_raw(4.0)}), encoding="utf-8"
            )

            old_cwd = os.getcwd()
            saved_env = {
                k: os.environ.pop(k)
                for k in ("PAGES_DEPLOY_KEY", "PAGES_DEPLOY_TOKEN", "PAGES_TARGET_URL")
                if k in os.environ
            }
            os.chdir(work)
            try:
                changed = vilage_d1.publish_site_data(work / "verification")
                self.assertTrue(changed)
                head1 = subprocess.check_output(
                    ["git", "--git-dir", str(remote), "rev-parse", "refs/heads/site-data"], text=True
                ).strip()
                # Orphan single-commit snapshot rule (0 parents)
                commit_raw = subprocess.check_output(
                    ["git", "--git-dir", str(remote), "cat-file", "-p", head1], text=True
                )
                self.assertNotIn("\nparent ", commit_raw)

                # Unrelated files and older published vilage_d1 day remain intact
                manifest = subprocess.check_output(
                    ["git", "--git-dir", str(remote), "show", "refs/heads/site-data:manifest.json"], text=True
                )
                self.assertEqual(json.loads(manifest), {"keep": True})
                asset = subprocess.check_output(
                    ["git", "--git-dir", str(remote), "show", "refs/heads/site-data:archive/20261213/sample.txt"],
                    text=True,
                )
                self.assertEqual(asset, "untouched-asset")
                idx = json.loads(
                    subprocess.check_output(
                        ["git", "--git-dir", str(remote), "show", "refs/heads/site-data:vilage_d1/index.json"],
                        text=True,
                    )
                )
                self.assertEqual([d["base_date"] for d in idx["days"]], ["20261213", "20261214"])
                self.assertEqual(idx["days"][1]["issues"], ["2026121417"])

                # Second call with no changes is a no-op
                changed2 = vilage_d1.publish_site_data(work / "verification")
                self.assertFalse(changed2)
                head2 = subprocess.check_output(
                    ["git", "--git-dir", str(remote), "rev-parse", "refs/heads/site-data"], text=True
                ).strip()
                self.assertEqual(head1, head2)
            finally:
                os.chdir(old_cwd)
                os.environ.update(saved_env)


if __name__ == "__main__":
    unittest.main()

