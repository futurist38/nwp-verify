import csv
import datetime as dt
import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

import energy_main as em
import fetch_ens
from fetch_ens import NATIONAL_WEIGHTS, STAT_KEYS, summarize_members_by_step


class EnsembleTest(unittest.TestCase):
    def setUp(self):
        self.run = dt.datetime(2026, 6, 21)
        self.cities = list(NATIONAL_WEIGHTS)
        self.members = np.zeros((50, 8))
        self.members[:, 0] = np.arange(50)
        self.members[:, -1] = np.arange(49, -1, -1)

    def test_national_percentile_uses_aligned_members(self):
        data = summarize_members_by_step({21: list(self.members)}, self.run, self.cities)
        weighted = self.members @ list(NATIONAL_WEIGHTS.values())
        national = data["national"]
        self.assertEqual(national["step"], [21])
        self.assertEqual(national["valid_kst"], ["2026062206"])
        self.assertEqual(data["n_members"], 50)
        self.assertEqual(national["mean"], [round(float(weighted.mean()), 1)])
        self.assertEqual(national["p90"], [round(float(np.percentile(weighted, 90)), 1)])
        self.assertEqual(national["sd"], [round(float(weighted.std(ddof=0)), 2)])
        city_p90_sum = sum(
            weight * data["cities"][city]["p90"][0] for city, weight in NATIONAL_WEIGHTS.items()
        )
        self.assertNotAlmostEqual(national["p90"][0], city_p90_sum, places=1)

    def test_incomplete_national_inputs_are_null(self):
        invalid = self.members.copy()
        invalid[4, 0] = np.nan
        for members, cities in (
            (self.members[:0], self.cities),
            (self.members[:-1], self.cities),
            (np.vstack([self.members, self.members[0]]), self.cities),
            (self.members[:, :-1], self.cities[:-1]),
            (invalid, self.cities),
        ):
            with self.subTest(shape=members.shape, cities=cities):
                data = summarize_members_by_step({21: list(members)}, self.run, cities)
                self.assertTrue(all(data["national"][key] == [None] for key in STAT_KEYS))
                self.assertEqual(set(data["cities"]), set(cities))

    def test_fetch_skip_existing_avoids_retrieve(self):
        import sys, types
        called = []

        class FakeClient:
            def __init__(self, **_kw): pass
            def latest(self, **_kw): return dt.datetime(2026, 6, 21, 0)
            def retrieve(self, **_kw): called.append(True)

        fake_mod = types.SimpleNamespace(Client=FakeClient)
        prev_ecmwf = sys.modules.get("ecmwf")
        prev_od = sys.modules.get("ecmwf.opendata")
        sys.modules["ecmwf"] = types.SimpleNamespace(opendata=fake_mod)
        sys.modules["ecmwf.opendata"] = fake_mod
        try:
            with tempfile.TemporaryDirectory() as tmp:
                existing = Path(tmp) / "2026062100.json"
                existing.write_text('{"run":"2026062100"}', encoding="utf-8")
                res = fetch_ens.fetch("aws", None, skip_existing=True, out_dir=tmp)
                self.assertIsNone(res)
                self.assertEqual(called, [])
        finally:
            if prev_ecmwf is None: sys.modules.pop("ecmwf", None)
            else: sys.modules["ecmwf"] = prev_ecmwf
            if prev_od is None: sys.modules.pop("ecmwf.opendata", None)
            else: sys.modules["ecmwf.opendata"] = prev_od

    def test_fetch_uses_parallel_retrieve_with_pinned_date_and_time(self):
        import sys, types
        seen = []

        class FakeClient:
            def __init__(self, **_kw): pass
            def latest(self, **_kw): return dt.datetime(2026, 6, 21, 12)
            def retrieve(self, target, **kw):
                seen.append(kw)
                Path(target).write_bytes(b"GRIB")

        fake_mod = types.SimpleNamespace(Client=FakeClient)
        prev_ecmwf = sys.modules.get("ecmwf")
        prev_od = sys.modules.get("ecmwf.opendata")
        prev_data_dir = fetch_ens.DATA_DIR
        sys.modules["ecmwf"] = types.SimpleNamespace(opendata=fake_mod)
        sys.modules["ecmwf.opendata"] = fake_mod
        try:
            with tempfile.TemporaryDirectory() as tmp:
                fetch_ens.DATA_DIR = tmp
                target = fetch_ens.fetch("aws", None, skip_existing=False, out_dir=tmp, workers=4)
                self.assertTrue(Path(target).is_file())
                self.assertEqual(len(seen), len(fetch_ens.steps_for(dt.datetime(2026, 6, 21, 12))))
                self.assertTrue(all(kw["date"] == "20260621" and kw["time"] == 12 for kw in seen))
        finally:
            fetch_ens.DATA_DIR = prev_data_dir
            if prev_ecmwf is None: sys.modules.pop("ecmwf", None)
            else: sys.modules["ecmwf"] = prev_ecmwf
            if prev_od is None: sys.modules.pop("ecmwf.opendata", None)
            else: sys.modules["ecmwf.opendata"] = prev_od


class SolarAndBundleTest(unittest.TestCase):
    DAY = dt.date(2026, 6, 21)
    NOW = dt.datetime(2026, 6, 21, 9)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.verif = Path(tmp.name) / "verification"
        self.site = Path(tmp.name) / "site"

    def write_solar_csv(self):
        forecast = self.verif / "forecast"
        forecast.mkdir(parents=True)
        with (forecast / "2026-06.csv").open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(("run_utc", "valid_kst", "model", "city", "win_h", "dswrf_avg_Wm2"))
            for model in ("ECMWF", "GFS", "KIM"):
                for station, location in em.SOLAR_LOCATIONS.items():
                    pct = 75 if model == "KIM" or station == "대구" else 25
                    for hour in (12, 15):
                        reference = em.extraterrestrial_irradiance(self.DAY, *location, hour - 3, hour)
                        writer.writerow(("2026-06-20 12:00", f"{self.DAY} {hour}:00", model, station, 3, reference * pct / 100))
                    # These windows end in the morning but start before the daylight window.
                    writer.writerow(("2026-06-20 12:00", f"{self.DAY} 09:00", model, station, 3, 1200))
                    # A previous model run must not affect the latest model consensus.
                    writer.writerow(("2026-06-20 00:00", f"{self.DAY} 12:00", model, station, 3, 1200))

    def test_fao_solstice_ranges(self):
        location = em.SOLAR_LOCATIONS["수원"]
        summer = em.extraterrestrial_irradiance(self.DAY, *location, 9, 15)
        winter = em.extraterrestrial_irradiance(dt.date(2026, 12, 21), *location, 9, 15)
        self.assertTrue(1100 < summer < 1300, summer)
        self.assertTrue(500 < winter < 680, winter)
        self.assertEqual(em.extraterrestrial_irradiance(self.DAY, *location, 0, 2), 0)

    def test_solar_consensus_and_missing_csv(self):
        self.assertEqual(em.build_solar_outlook(self.verif, self.DAY), {})
        self.write_solar_csv()
        self.assertEqual(em.build_solar_outlook(self.verif, self.DAY), {
            str(self.DAY): {
                "transPct": 25, "modelsAgree": 2, "modelsTotal": 3, "lowStations": 4,
                "jejuLow": True, "jejuTransPct": 25,
            },
        })

    def test_solar_without_irradiance_column_stays_empty(self):
        forecast = self.verif / "forecast"
        forecast.mkdir(parents=True)
        (forecast / "2026-06.csv").write_text(
            f"run_utc,valid_kst,model,city\n2026-06-20 12:00,{self.DAY} 12:00,GFS,수원\n",
            encoding="utf-8",
        )
        self.assertEqual(em.build_solar_outlook(self.verif, self.DAY), {})

    def test_bundle_uses_fresh_ens_and_solar(self):
        ens = self.verif / "ens"
        ens.mkdir(parents=True)
        old_run, boundary, fresh_run, future_run = (
            "2026061823", "2026061900", "2026062012", "2026062101",
        )
        for run in (old_run, boundary, fresh_run, future_run):
            doc = {
                "run": run, "param": "2t", "n_members": 50, "national": {"p50": [None]},
                "cities": {"서울": {"p50": [22]}, "부산": {"p50": [23]}}, "extra": 123,
            }
            (ens / f"{run}.json").write_text(json.dumps(doc), encoding="utf-8")
        (ens / "broken.json").write_text("{", encoding="utf-8")
        self.write_solar_csv()
        bundle = em.build_bundle(self.site, self.verif, self.NOW)
        self.assertEqual(bundle["ens"], {
            "run": fresh_run, "param": "2t", "n_members": 50,
            "national": {"p50": [None]}, "cities": {"서울": {"p50": [22]}},
        })
        self.assertEqual(bundle["solar_outlook"][str(self.DAY)]["modelsAgree"], 2)
        (ens / f"{fresh_run}.json").unlink()
        self.assertEqual(em.load_latest_ens(self.verif, self.NOW)["run"], boundary)
        (ens / f"{boundary}.json").unlink()
        self.assertIsNone(em.build_bundle(self.site, self.verif, self.NOW)["ens"])

    def test_single_model_jeju_does_not_claim_jeju_low_and_n_members_uses_min(self):
        # 1) 단일 모델만 있을 때 jejuLow는 None (2모델 이상 동의 필수)
        forecast = self.verif / "forecast"
        forecast.mkdir(parents=True)
        rows = ["run_utc,valid_kst,model,city,dswrf_avg_Wm2,win_h"]
        for stn in (*em.SOLAR_LAND_STATIONS, "제주"):
            ref = em.extraterrestrial_irradiance(self.DAY, *em.SOLAR_LOCATIONS[stn], 9, 12)
            rows.append(f"2026-06-20 12:00,{self.DAY} 12:00,ECMWF,{stn},{ref * 0.2:.2f},3")
        (forecast / "2026-06.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        out = em.build_solar_outlook(self.verif, self.DAY)
        self.assertIsNone(out[str(self.DAY)]["jejuLow"])

        # 2) fetch_ens n_members는 스텝별 최솟값 사용
        import numpy as np
        import fetch_ens
        city_names = list(fetch_ens.NATIONAL_WEIGHTS.keys())
        vals = {
            21: [np.full(len(city_names), 5.0) for _ in range(49)],
            30: [np.full(len(city_names), 5.0) for _ in range(50)],
        }
        summ = fetch_ens.summarize_members_by_step(vals, dt.datetime(2026, 6, 20, 0), city_names)
        self.assertEqual(summ["n_members"], 49)
        self.assertIsNone(summ["national"]["p50"][0])
        self.assertEqual(summ["national"]["p50"][1], 5.0)


if __name__ == "__main__":
    unittest.main()
