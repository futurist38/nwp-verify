import csv
import importlib.util
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.persist_verification import merge_csv


COLUMNS = ["run_utc", "valid_kst", "step_h", "city", "dswrf_1h_Wm2"]
HEADER = ",".join(COLUMNS) + "\n"
HAS_GRID_LIBS = all(importlib.util.find_spec(name) for name in
                    ("numpy", "pandas", "xarray", "matplotlib"))


class SolarMergeTest(unittest.TestCase):
    def test_merge_normalizes_run_and_keeps_distinct_cities_and_hours(self):
        base = HEADER + "2026-12-01,2026-12-01 10:00,1,서울,100\n"
        local = (HEADER + "2026-12-01 00:00,2026-12-01 10:00,1,서울,101\n"
                 "2026-12-01 00:00,2026-12-01 11:00,2,서울,200\n")
        remote = (HEADER + "2026-12-01 00:00:00,2026-12-01 10:00,1,서울,102\n"
                  "2026-12-01 00:00,2026-12-01 10:00,1,부산,300\n")
        result = merge_csv("verification/kim_solar_1h/2026-12.csv",
                           base.encode(), local.encode(), remote.encode())
        rows = csv.DictReader(io.StringIO(result.decode("utf-8-sig")))
        self.assertEqual(rows.fieldnames, COLUMNS)
        self.assertCountEqual([(r["city"], r["step_h"], r["dswrf_1h_Wm2"]) for r in rows],
                              [("서울", "1", "102"), ("서울", "2", "200"), ("부산", "1", "300")])


@unittest.skipUnless(HAS_GRID_LIBS, "KIM grid and CSV integration requires the project dependencies")
class SolarPipelineTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "kim_NE57_2026123118.npz"

    def fetch(self, missing=()):
        import numpy as np
        import fetch_kim_nc as kim

        def receive(jobs, *args):
            sub = jobs[0][-1]
            self.assertEqual([job[3] for job in jobs if job[1] == "dswrsfc"], list(range(1, 7)))
            got = {}
            for job in jobs:
                _, name, _, h, _ = job
                if name == "dswrsfc" and h in missing:
                    continue
                got[job] = np.array([[1, 2], [3, 4]], np.float32) + h * h
            return got, {sub: dict(ni=2, nj=2, lat1=35, lat2=38, lon1=127, lon2=129)}

        with patch.object(kim, "_steps", return_value=[0, 3, 6]), \
                patch.object(kim, "_run_jobs", side_effect=receive), \
                patch.object(kim, "RUN_FILE", self.root / "run.txt"):
            kim.fetch_surface("2026123118", "", str(self.path), 1, 1)

    def test_hourly_grids_preserve_orientation_and_three_hour_means(self):
        import numpy as np
        self.fetch()
        with np.load(self.path) as z:
            hourly = z["dswrf_1h"]
            self.assertEqual(hourly.dtype, np.float32)
            self.assertEqual(z["dswrf_1h_steps"].dtype, np.int32)
            np.testing.assert_array_equal(z["dswrf_1h_steps"], range(1, 7))
            np.testing.assert_array_equal(hourly[0], [[4, 5], [2, 3]])
            np.testing.assert_array_equal(z["dswrf_steps"], [3, 6])
            np.testing.assert_array_equal(z["dswrf_win"], [3, 3])
            for end, mean in zip(z["dswrf_steps"], z["dswrf"]):
                np.testing.assert_array_equal(mean, hourly[end-3:end].mean(axis=0))
        self.fetch(missing={2})
        with np.load(self.path) as z:
            np.testing.assert_array_equal(z["dswrf_1h_steps"], [1, 3, 4, 5, 6])
            np.testing.assert_array_equal(z["dswrf_steps"], [6])
            np.testing.assert_array_equal(z["dswrf_1h"], hourly[[0, 2, 3, 4, 5]])

    def test_nearest_city_values_and_legacy_inputs(self):
        import numpy as np
        import plot_charts as plots
        self.fetch()
        data = plots.load_kim_nc(self.path)
        hourly = data["dswrf_1h"]
        hourly.values[:4, 0, 0] = [12.7, np.nan, np.inf, -0.01]
        cities = [("서울", 37.57, 126.97, True), ("부산", 35.1, 129.03, False)]
        with patch.object(plots, "CITIES", cities):
            df = plots.extract_kim_solar_1h(data)
            self.assertEqual(list(df.columns), COLUMNS)
            self.assertEqual(df.iloc[0].tolist(), ["2026-12-31 18:00", "2027-01-01 04:00", 1, "서울", 13.0])
            self.assertEqual(df[df.city == "서울"].step_h.tolist(), [1, 4, 5, 6])
            self.assertEqual(df.iloc[1].dswrf_1h_Wm2, 0.0)
            self.assertEqual(df[df.city == "부산"].dswrf_1h_Wm2.tolist(), [3, 6, 11, 18, 27, 38])
            with np.load(self.path) as z:
                legacy = {k: z[k] for k in z.files if not k.startswith("dswrf_1h")}
            np.savez(self.path, **legacy)
            old = plots.load_kim_nc(self.path)
            self.assertIsNone(old["dswrf_1h"])
            self.assertTrue(plots.city_series("KIM", old).equals(plots.city_series("KIM", data)))
            for source in (old, {}):
                empty = plots.extract_kim_solar_1h(source)
                self.assertTrue(empty.empty)
                self.assertEqual(list(empty.columns), COLUMNS)
        self.fetch(missing=range(1, 7))
        with np.load(self.path) as z:
            self.assertEqual(z["dswrf_1h"].shape, (0, 2, 2))
        self.assertIsNone(plots.load_kim_nc(self.path)["dswrf_1h"])

    def test_main_and_archive_keep_hourly_csv_separate(self):
        import plot_charts as plots
        import verify
        self.fetch()
        out = self.root / "output"
        verif = self.root / "verification"
        with patch.multiple(plots, DATA_DIR=self.root, OUT_DIR=out, VERIF_DIR=verif), \
                patch.object(plots, "plot_maps"), patch.object(plots, "plot_meteograms"), \
                patch("sys.argv", ["plot_charts.py", "--kim", str(self.path)]):
            plots.main()
        city = next(out.glob("*/city_forecast.csv"))
        solar = city.with_name("kim_solar_1h.csv")
        self.assertNotIn("dswrf_1h_Wm2", city.read_text(encoding="utf-8-sig"))
        self.assertTrue(solar.read_bytes().startswith(b"\xef\xbb\xbf"))
        with solar.open(encoding="utf-8-sig") as f:
            rows = csv.DictReader(f)
            self.assertEqual(rows.fieldnames, COLUMNS)
            self.assertEqual(len(list(rows)), len(plots.CITIES) * 6)
        directory = verif / "kim_solar_1h"
        with patch.multiple(verify, OUT_DIR=out, VERIF_DIR=verif, FCST_DIR=verif / "forecast"):
            verify.cmd_archive()
            forecast = verif / "forecast/2026-12.csv"
            original = forecast.read_bytes()
            solar.unlink()
            verify.cmd_archive(str(city))
            self.assertEqual(forecast.read_bytes(), original)
            solar.write_text(HEADER + "2026-12-31 18:00,2027-01-01 04:00,1,서울,51\n"
                             "2026-12-31 18:00,2027-01-01 04:00,1,서울,52\n"
                             "2027-01-01 00:00,2027-01-01 19:00,10,서울,9\n"
                             "2027-01-01 00:00,2027-01-01 11:00,2,서울,10\n", encoding="utf-8-sig")
            verify.cmd_archive()
            verify.cmd_archive()
            self.assertEqual(forecast.read_bytes(), original)
        december = directory / "2026-12.csv"
        self.assertTrue(december.read_bytes().startswith(b"\xef\xbb\xbf"))
        with december.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), len(plots.CITIES) * 6)
            self.assertEqual([float(r["dswrf_1h_Wm2"]) for r in rows
                              if r["city"] == "서울" and r["step_h"] == "1"], [52.0])
        with (directory / "2027-01.csv").open(encoding="utf-8-sig") as f:
            self.assertEqual([r["step_h"] for r in csv.DictReader(f)], ["2", "10"])
