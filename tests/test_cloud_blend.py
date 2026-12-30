import json
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import cloud_blend as b  # noqa: E402
import column_grid as cg  # noqa: E402

STD = {lv: float(h) for lv, h in cg.STD_HEIGHT.items()}


def frame(model, water):
    """water(이름, 층, ny, nx) → 2D. 나머지는 표준대기."""
    out = {}
    for p in cg.layout(model):
        n, lv, s = p["name"], p["level"], (p["ny"], p["nx"])
        out[n, lv] = np.full(s, STD[lv]) if n == "gh" else np.full(s, 3.0) if n in "uv" else water(n, lv, *s)
    return out


def cloud(level, part):
    """level hPa 에만, 서쪽 part 만큼 구름물 0.1 g/kg."""
    def f(n, lv, ny, nx):
        a = np.zeros((ny, nx))
        if lv == level and n in ("clw", "cc"):
            a[:, :max(int(nx * part), 0)] = 0.1 if n == "clw" else 100
        return a
    return f


CONST = dict(base=.3, trees=[])


class CloudBlend(unittest.TestCase):
    def test_model_file(self):
        m = json.loads(b.MODEL_FILE.read_text(encoding="utf-8"))
        zero = b.predict(m["models"]["both"], np.zeros((1, 10)))[0]
        full = b.predict(m["models"]["both"], np.tile([.6, 1, .6, .6, 1], 2)[None])[0]
        self.assertLess(zero, .12)
        self.assertGreater(full, .4)
        self.assertLess(m["cv"]["both"]["rmse"], m["raw_rmse"]["GFS"])

    def test_tree(self):
        t = dict(f=[1, -1, -1], t=[.5, 0, 0], l=[1, 0, 0], r=[2, 0, 0], v=[0, .1, .4])
        np.testing.assert_allclose(b.predict(dict(base=.1, trees=[t]), [[9, .5], [9, .51]]), [.2, .5])

    def test_blend_matches_target_and_keeps_height(self):
        both = dict(both=CONST, gfs=CONST)
        gfs, kiml = frame("GFS", cloud(850, 1)), frame("KIML", cloud(850, 1))
        for k in (kiml, None):
            out, q = b.blend(both, gfs, k)
            self.assertAlmostEqual(q["got"], .3, delta=.01)
            self.assertGreater(out["ext", 850].min(), 0)
            self.assertEqual(max(out["ext", lv].max() for lv in cg.KIM_LEVELS if lv < 800 or lv > 900), 0)
            self.assertEqual({(p["name"], p["level"]) for p in cg.layout("BLEND")}, set(out))
            for p in cg.layout("BLEND"):
                cg.encode(p, out[p["name"], p["level"]])

    def test_no_cloud_is_invented_and_high_is_gfs(self):
        both = dict(both=CONST, gfs=CONST)
        west = b.blend(both, frame("GFS", cloud(850, 0)), frame("KIML", cloud(850, .4)))[0]
        self.assertEqual(west["ext", 850][:, 80:].max(), 0)      # 두 모델 모두 맑은 동쪽
        self.assertGreater(west["ext", 850][:, :50].min(), 0)
        high = b.blend(both, frame("GFS", cloud(850, 0)), frame("KIML", cloud(300, 1)))[0]
        self.assertEqual(high["ext", 300].max(), 0)              # 국지 상층은 쓰지 않는다

    def test_build(self):
        with tempfile.TemporaryDirectory() as d:
            box = cg.LOCAL_BOX
            cg.write_run(d, "GFS", "2026122200", {s: frame("GFS", cloud(850, 1)) for s in (0, 3, 6, 9, 27, 51, 54, 60)}, "10m", [0, 3, 6, 9, 27, 51, 54, 60], gate=24)
            cg.write_run(d, "KIML", "2026122206", {s: frame("KIML", cloud(850, 1)) for s in (0, 3, 21, 48)}, "10m", [0, 3, 21, 48], gate=24, box=box)
            b.build(d)
            index = cg.refresh_index(d)
            self.assertEqual(index["models"]["BLEND"], ["2026122206"])
            meta = cg.read_run(Path(d) / "blend_2026122206")
            self.assertEqual(sorted(map(int, meta["steps"])), [0, 3, 21, 48, 54])      # GFS 스텝 - 6h, 48h 안은 국지가 있을 때만
            self.assertEqual(meta["blend"], {"kiml": "2026122206", "gfs": "2026122200", "both": [0, 3, 21, 48]})


if __name__ == "__main__":
    unittest.main()
