import datetime as dt
import importlib.util
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import fetch_ens as ens


RUN = dt.datetime(2026, 12, 31, 0)
NUMPY = importlib.util.find_spec("numpy") is not None


class SsrdTest(unittest.TestCase):
    def test_daytime_steps_across_year_boundary(self):
        for hour in (0, 12):
            with self.subTest(hour=hour):
                run = RUN.replace(hour=hour)
                steps = ens.steps_for_ssrd(run)
                self.assertEqual(steps, [
                    day * 24 + h - 9 - hour
                    for day in range(1, 5) for h in (6, 9, 12, 15, 18, 21)
                ])
                self.assertEqual(len(steps), 24)

    def test_differences_match_member_ids_and_clamp_before_statistics(self):
        prev = {n: [n * 108000, n * 108000] for n in range(1, 51)}
        curr = {n: [n * 108000 + n * 10800, n * 108000 - 1] for n in range(50, 0, -1)}
        windows = ens.ssrd_windows({24: curr, 21: prev, 30: curr, 45: prev}, RUN)
        self.assertEqual(windows, {24: [[float(n), 0.0] for n in range(1, 51)]})
        curr[51] = curr.pop(1)
        with self.assertRaises(ValueError):
            ens.ssrd_windows({21: prev, 24: curr}, RUN)

    @unittest.skipUnless(NUMPY, "NumPy required for ensemble statistics")
    def test_grib_member_order_schema_and_valid_times(self):
        codes = Mock()
        messages = []
        for step in ens.steps_for_ssrd(RUN):
            members = range(1, 51) if step % 6 else range(50, 0, -1)
            for n in members:
                messages.append({
                    "dataDate": 20261231, "dataTime": 0, "shortName": "ssrd",
                    "perturbationNumber": n, "endStep": step,
                    "value": (n * 1000 + n * step // 3) * 10800.0,
                })
        codes.codes_grib_new_from_file.side_effect = [*messages, None]
        codes.codes_get.side_effect = lambda gid, key: gid[key]
        codes.codes_get_double_elements.side_effect = lambda gid, key, idx: [gid["value"]]
        with tempfile.TemporaryDirectory() as td, patch.dict(sys.modules, {"eccodes": codes}), \
                patch.object(ens, "_city_indices", return_value=[0]), \
                patch.object(ens, "CITIES", [("광주", 35, 127, True)]):
            path = Path(td) / "test.grib2"
            path.touch()
            doc = ens.summarize(str(path), "ssrd")
        self.assertEqual(codes.codes_release.call_count, 1200)
        city = doc.pop("cities")
        self.assertEqual(doc, {"run": "2026123100", "param": "ssrd_Wm2", "win_h": 3, "n_members": 50})
        self.assertEqual(city, {"광주": {
            "step": [day * 24 + h - 9 for day in range(1, 5) for h in range(9, 22, 3)],
            "valid_kst": [f"2027010{day}{h:02d}" for day in range(1, 5) for h in range(9, 22, 3)],
            "mean": [25.5] * 20, "sd": [14.43] * 20, "p10": [5.9] * 20,
            "p50": [25.5] * 20, "p90": [45.1] * 20, "min": [1.0] * 20, "max": [50.0] * 20,
        }})


class CollectionTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.temp_path = self.root / "2026123100.json"
        self.solar_path = self.root / "ssrd_2026123100.json"
        self.enterContext(patch.object(ens, "DATA_DIR", folder.name))
        self.enterContext(patch.object(ens, "OUT_DIR", folder.name))

    def test_skip_existing_per_param_and_select_only_ssrd_pf(self):
        client = Mock()
        client.latest.return_value = RUN
        client.retrieve.side_effect = lambda target, **kw: Path(target).write_bytes(b"GRIB")
        self.temp_path.write_text("{}")
        with patch.dict(sys.modules, {"ecmwf.opendata": Mock(Client=Mock(return_value=client))}):
            def fetch(param):
                return ens.fetch("aws", 0, skip_existing=True, out_dir=self.root, param=param, workers=1)

            self.assertIsNone(fetch("2t"))
            path = fetch("ssrd")
            self.assertEqual(Path(path).name, "ens_ssrd_2026123100.grib2")
            calls = client.retrieve.call_args_list
            self.assertEqual([call.kwargs["step"][0] for call in calls], ens.steps_for_ssrd(RUN))
            for call in calls:
                req = call.kwargs
                self.assertEqual(req["param"], ["ssrd"])
                self.assertEqual(req["number"], list(range(1, 51)))
                self.assertEqual((req["stream"], req["type"]), ("enfo", "pf"))
                self.assertEqual((req["date"], req["time"]), ("20261231", 0))
            self.solar_path.write_text("{}")
            self.assertIsNone(fetch("ssrd"))
            self.temp_path.unlink()
            self.assertEqual(Path(fetch("2t")).name, "ens_2t_2026123100.grib2")

    def test_default_ssrd_failure_preserves_temperature(self):
        temp = {"run": "2026123100", "param": "2t", "n_members": 50,
                "national": {}, "cities": {"서울": {"step": [21]}}}

        def fetch(source, hour, *, param, **kw):
            if param == "2t":
                return "temperature.grib2"
            self.assertEqual(json.loads(self.temp_path.read_text()), temp)
            raise TimeoutError("ssrd timeout")

        with patch.object(sys, "argv", ["fetch_ens.py"]), patch.object(ens, "fetch", side_effect=fetch), \
                patch.object(ens, "summarize", return_value=temp), patch("sys.stderr", new_callable=io.StringIO) as err:
            ens.main()
        self.assertIn("::warning::", err.getvalue())
        self.assertIn("ssrd timeout", err.getvalue())
        self.assertEqual(json.loads(self.temp_path.read_text()), temp)
        self.assertFalse(self.solar_path.exists())

    def test_build_members_doc_preserves_city_member_arrays(self):
        vals = {21: [[1.23, 2.34], [3.45, 4.56]], 24: [[5.67, 6.78], [7.89, 8.91]]}
        doc = ens.build_members_doc(vals, RUN, ["서울", "광주"], param="2t")
        self.assertEqual(doc["run"], "2026123100")
        self.assertEqual(doc["param"], "2t")
        self.assertEqual(doc["n_members"], 2)
        self.assertEqual(doc["step"], [21, 24])
        self.assertEqual(doc["cities"]["서울"], [[1.2, 3.5], [5.7, 7.9]])
        self.assertEqual(doc["cities"]["광주"], [[2.3, 4.6], [6.8, 8.9]])

    def test_partial_download_is_retried_without_deleting_user_grib(self):
        path = self.root / "ens_ssrd_2026123100.grib2"
        for local in (False, True):
            path.write_bytes(b"GRIB")
            argv = ["fetch_ens.py", "--param", "ssrd"]
            if local:
                argv.extend(["--grib", str(path)])
            with self.subTest(local=local), patch.object(sys, "argv", argv), \
                    patch.object(ens, "fetch", return_value=str(path)), \
                    patch.object(ens, "summarize", side_effect=ValueError("missing member")), \
                    patch("sys.stderr", new_callable=io.StringIO), self.assertRaises(SystemExit):
                ens.main()
            self.assertEqual(path.exists(), local)
            self.assertFalse(self.solar_path.exists())

    def test_temperature_failure_still_saves_ssrd_and_signals_error(self):
        solar = {"run": "2026123100", "param": "ssrd_Wm2", "win_h": 3, "n_members": 50,
                 "cities": {"광주": {"step": list(range(20))}}}
        with patch.object(sys, "argv", ["fetch_ens.py"]), patch("sys.stderr", new_callable=io.StringIO), \
                patch.object(ens, "fetch", side_effect=[TimeoutError(), "solar.grib2"]), \
                patch.object(ens, "summarize", return_value=solar), self.assertRaises(SystemExit) as exc:
            ens.main()
        self.assertEqual(exc.exception.code, 1)
        self.assertFalse(self.temp_path.exists())
        self.assertEqual(json.loads(self.solar_path.read_text()), solar)

    def test_single_param_errors_are_fatal(self):
        for param in ("2t", "ssrd"):
            with self.subTest(param=param), patch.object(sys, "argv", ["fetch_ens.py", "--param", param]), \
                    patch("sys.stderr", new_callable=io.StringIO), patch.object(ens, "fetch", side_effect=TimeoutError) as fetch, \
                    self.assertRaises(SystemExit) as exc:
                ens.main()
            self.assertEqual(exc.exception.code, 1)
            fetch.assert_called_once()
            self.assertEqual(fetch.call_args.kwargs["param"], param)


if __name__ == "__main__":
    unittest.main()
