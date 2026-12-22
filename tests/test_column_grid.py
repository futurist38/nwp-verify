import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
import unittest.mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import column_grid as cg


def frame(model, value=1.0):
    return {(p["name"], p["level"]): np.full((p["ny"], p["nx"]), cg.STD_HEIGHT[p["level"]] if p["name"] == "gh" else value)
            for p in cg.layout(model)}


class ColumnGridTest(unittest.TestCase):
    def test_local_packed_overflow(self):
        """국지 여름 파일: 0 이 65536e-7 로 읽히는 것을 되돌리고 정상 값은 그대로 둔다."""
        a = np.array([0.0065536, 0.0065634, 0.000621, 0.0, 0.0011, 0.0065535], np.float32)
        np.testing.assert_allclose(cg.fix_packed(a), [0, 9.8e-6, 0.000621, 0, 0.0011, 0], atol=6e-8)

    def test_encoding_round_trip_and_missing(self):
        for p in cg.layout("GFS") + cg.layout("KIM") + cg.layout("KIML"):
            lo, hi = {"cc": (0, 100)}.get(
                p["name"], (p.get("offset", 0) + 1, p.get("offset", 0) + p.get("scale", 0) * 250))
            if p.get("enc") == "log":
                a = np.geomspace(2e-4, 5, p["nx"] * p["ny"]).reshape(p["ny"], p["nx"])
                back = cg.decode(p, cg.encode(p, a))
                self.assertLess(np.nanmax(abs(back / a - 1)), 0.03)
                self.assertEqual(cg.encode(p, a * 0)[0, 0], 0)
            else:
                a = np.linspace(lo, hi, p["nx"] * p["ny"]).reshape(p["ny"], p["nx"])
                self.assertLessEqual(np.nanmax(abs(cg.decode(p, cg.encode(p, a)) - a)), p["scale"] / 2 + 1e-9)
            a = a.copy()
            a[0, 0] = np.nan
            b = cg.encode(p, a)
            self.assertEqual(b[0, 0], 255)
            self.assertTrue(np.isnan(cg.decode(p, b)[0, 0]))

    def test_wrong_grid_is_rejected(self):
        with self.assertRaises(ValueError):
            cg.encode(cg.layout("KIM")[0], np.zeros((53, 61)))

    def test_run_is_written_whole_and_read_back(self):
        steps = list(range(0, 121, 3))
        with tempfile.TemporaryDirectory() as tmp:
            d = cg.write_run(tmp, "GFS", "2026122200", {s: frame("GFS") for s in steps}, "10m", steps)
            meta = cg.read_run(d)
            self.assertTrue(meta["complete"])
            raw = gzip.decompress((d / meta["steps"]["3"]["file"]).read_bytes())
            self.assertEqual(len(raw), sum(p["nx"] * p["ny"] for p in meta["planes"]))
            self.assertFalse(list(Path(tmp).glob(".*")))
            (d / meta["steps"]["3"]["file"]).unlink()
            self.assertIsNone(cg.read_run(d), "파일이 빠진 런은 발행하지 않는다")

    def test_too_few_steps_keep_previous_run(self):
        steps = list(range(0, 121, 3))
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(RuntimeError):
                cg.write_run(tmp, "KIM", "2026122200", {0: frame("KIM")}, None, steps)
            self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_retention_keeps_latest_run_of_two_days(self):
        with tempfile.TemporaryDirectory() as tmp:
            for run in ("2026122000", "2026122112", "2026122118", "2026122200"):
                cg.write_run(tmp, "GFS", run, {0: frame("GFS")}, "10m", [0])
            (Path(tmp) / "gfs_2026122206").mkdir()          # 깨진 폴더
            index = cg.refresh_index(tmp)
            self.assertEqual(index["models"], {"GFS": ["2026122200", "2026122118"]})
            self.assertEqual(sorted(p.name for p in Path(tmp).iterdir()),
                             ["gfs_2026122118", "gfs_2026122200", "index.json"])
            self.assertEqual(json.loads((Path(tmp) / "index.json").read_text())["models"], index["models"])

    def test_gfs_run_still_being_published_is_skipped(self):
        now = cg.dt.datetime(2026, 12, 22, 9, 40, tzinfo=cg.dt.timezone.utc)
        asked = []

        class Session:
            def get(self, url, timeout):
                asked.append(url)
                ready = "gfs.20261222%2F00" in url
                return type("R", (), {"status_code": 200 if ready else 404, "content": b"GRIB" if ready else b""})()

        with unittest.mock.patch.object(cg.time, "sleep"):
            self.assertEqual(cg.latest_gfs_run(Session(), now=now), ("20261222", "00"))
        self.assertIn("20261222%2F06", asked[0])
        self.assertIn("f234", asked[0])
        self.assertIn("f240", asked[1])

    def test_local_grid_matches_api_header_and_preserves_fields(self):
        # API 머리글: (300,300)=122.8E 33.6N, (305,305)=122.9E 33.7N, (300,1200)=122.4E 41.9N
        for lon, lat, i, j in ((122.833, 33.642, 300, 300), (122.886, 33.689, 305, 305)):
            x, y, _ = cg.lcc_index(lon, lat)
            self.assertAlmostEqual(float(x), i, delta=0.15)
            self.assertAlmostEqual(float(y), j, delta=0.15)
        g = cg.LocalGrid()
        b = cg.LOCAL_BOX
        self.assertTrue(g.lon.min() < b["lon0"] and g.lon.max() > b["lon1"] and g.lat.min() < b["lat1"] and g.lat.max() > b["lat0"])
        for grid in (cg.LOCAL_FINE, cg.LOCAL_COARSE):
            la = np.linspace(b["lat0"], b["lat1"], grid["ny"])[:, None]
            lo = np.linspace(b["lon0"], b["lon1"], grid["nx"])[None]
            self.assertLess(abs(g.regrid(g.lat, grid) - la)[1:-1, 1:-1].max(), 0.012)
            self.assertLess(abs(g.regrid(g.lon, grid) - lo)[1:-1, 1:-1].max(), 0.012)
        # 진북으로 부는 바람은 격자에서 기울어 보이고, 되돌리면 동서 성분이 없다
        u, v = g.to_earth(-10 * np.sin(g.th), 10 * np.cos(g.th))
        self.assertLess(abs(u).max(), 1e-9)
        self.assertLess(abs(v - 10).max(), 1e-9)

    def test_gfs_request_has_every_level_and_no_secret(self):
        url = cg.gfs_url("20261222", "00", 24)
        for lv in cg.GFS_LEVELS:
            self.assertIn(f"lev_{lv}_mb=on", url)
        for v in ("TCDC", "CLWMR", "ICMR", "HGT", "UGRD", "VGRD"):
            self.assertIn(f"var_{v}=on", url)
        self.assertIn("lev_10_m_above_ground=on", url)


if __name__ == "__main__":
    unittest.main()
