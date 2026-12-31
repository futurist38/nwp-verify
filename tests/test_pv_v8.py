"""PV v8·v9 엔진 단위테스트 (표준 라이브러리만 사용)."""
import csv
import datetime as dt
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import build_krsi_history as kh
import energy_main as em
import train_pv_forecast as tr

TODAY = dt.date(2026, 11, 10)  # 화요일
FC_COLS = ["model", "run_utc", "valid_kst", "step_h", "city", "t2m_C", "tcc_pct", "lcc_pct", "mcc_pct",
           "hcc_pct", "dswrf_avg_Wm2", "tp_mm", "win_h"]
CLEAR = {9: 90.0, 12: 480.0, 15: 510.0, 18: 90.0, 21: 0.0}
KIM_1H_COLS = ["run_utc", "valid_kst", "step_h", "city", "dswrf_1h_Wm2"]
N = len(em.PV_FEATURES)


def head(gain: float) -> list[float]:
    return [gain / 3] * 3 + [0.0] * (N - 3)


class Archive:
    """임시 verification 폴더."""

    def __init__(self, root: Path):
        self.root = root
        self.rows: list[dict] = []

    def add_run(self, run: dt.datetime, days, hours=em.PV_END_HOURS, scale=1.0, models=em.PV_MODELS, **extra):
        for m in models:
            for day in days:
                for h in hours:
                    valid = dt.datetime.combine(day, dt.time(h))
                    if valid <= run + dt.timedelta(hours=9):
                        continue
                    for city in tr.CITY_GEO:
                        self.rows.append({
                            "model": m, "run_utc": f"{run:%Y-%m-%d %H:%M}", "valid_kst": f"{valid:%Y-%m-%d %H:%M}",
                            "city": city, "t2m_C": 12.0, "tcc_pct": 5.0, "lcc_pct": 0.0, "mcc_pct": 0.0,
                            "hcc_pct": 0.0, "dswrf_avg_Wm2": CLEAR[h] * scale, "tp_mm": 0.0, "win_h": 3.0, **extra})
        self.write("forecast/2026-11.csv", FC_COLS, self.rows)

    def write(self, name: str, cols: list[str], rows: list[dict]):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)

    def write_json(self, name: str, doc):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def write_packets(self, hours: dict[tuple[dt.date, int], float], per_hour=12):
        rows = []
        for (day, h), mw in hours.items():
            for k in range(1, per_hour + 1):
                t = dt.datetime.combine(day, dt.time(h - 1)) + dt.timedelta(minutes=5 * k)
                rows.append({"baseDateTime": f"{t:%Y%m%d%H%M%S}", "ppabtm_mw": mw,
                             "total_pv_mw": mw * 1.4, "market_pv_mw": mw * 0.4})
        self.write("ppabtm/2026-11.csv", ["baseDateTime", "ppabtm_mw", "total_pv_mw", "market_pv_mw"], rows)


    def write_kim_1h(self, runs: dict[dt.datetime, float], days, hours=range(7, 22), month="2026-11"):
        """매시 일사 = scale × 100 × 끝시각 (3시간 자료와 확실히 구분되는 값)."""
        rows = []
        for run, scale in runs.items():
            for d in days:
                for h in hours:
                    valid = dt.datetime.combine(d, dt.time(h))
                    step = int((valid - dt.timedelta(hours=9) - run).total_seconds() // 3600)
                    if step >= 1:
                        rows += [{"run_utc": f"{run:%Y-%m-%d %H:%M}", "valid_kst": f"{valid:%Y-%m-%d %H:00}", "step_h": step,
                                  "city": c, "dswrf_1h_Wm2": scale * 100.0 * h} for c in tr.CITY_GEO]
        self.write(f"kim_solar_1h/{month}.csv", KIM_1H_COLS, rows)


class PvCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.arc = Archive(self.root)
        self.days = [TODAY + dt.timedelta(days=k) for k in range(4)]
        self.model = {
            "version": 8, "city_geo": tr.CITY_GEO, "capacities_mw": tr.DEFAULT_CAPACITY_MW,
            "target_models": {t: {"capacity_mw": c, "weights": head(0.9), "weights_kma": head(0.9),
                                  "weights_nokma": head(0.9), "mean3_slope": 1.0, "residual_trees": []}
                              for t, c in tr.DEFAULT_CAPACITY_MW.items()},
        }

    def build(self, now=None, today=TODAY, **kw):
        self.arc.write_json("model.json", self.model)
        return em.build_pv_forecast(self.root, today, model_path=self.root / "model.json", now=now, **kw)

    @staticmethod
    def cf(doc, day, tgt="ppabtm", key="cf_pct"):
        return {r["hour"]: r["targets"][tgt][key] for r in doc["hourly"] if r["date"] == day.isoformat()}


class InterpolationTest(unittest.TestCase):
    def test_three_hour_energy_is_preserved_exactly(self):
        cases = [
            {9: 90, 12: 480, 15: 510, 18: 90, 21: 0},
            {9: 5, 12: 700, 15: 20, 18: 150, 21: 0},  # 급변: 배율이 클램프를 벗어나는 경우
            {9: 0, 12: 0, 15: 300, 18: 0, 21: 0},
            {9: 330, 12: 800, 15: 830, 18: 380, 21: 12},
        ]
        for day in (dt.date(2026, 6, 21), dt.date(2026, 12, 21)):
            for flux in cases:
                slots = {h: (float(v), 10.0, *[math.nan] * 5) for h, v in flux.items()}
                out = em._pv_disaggregate_3h(slots, day, 35.17, 126.85)
                for end_h, v in flux.items():
                    if day.month == 12 and end_h == 21:
                        continue  # 해가 진 뒤 블록
                    got = sum(out[h][0] for h in range(end_h - 2, end_h + 1))
                    self.assertAlmostEqual(got, 3 * v, places=6, msg=f"{day} {end_h} {flux}")
                self.assertTrue(all(r[0] >= 0 for r in out.values()))

    def test_requires_two_daylight_blocks(self):
        self.assertEqual(em._pv_disaggregate_3h({12: (400.0, 5.0, 0, 0, 0, 0, 0)}, TODAY, 36.0, 127.0), {})

    def test_training_uses_the_runtime_operator(self):
        """Open-Meteo 1시간 자료도 3시간 평균 → 같은 보간을 거친다."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            times = [f"2026-06-1{d}T{h:02d}:00" for d in (0, 1) for h in range(24)]
            sw = [max(0.0, 800 * math.sin(math.pi * (int(t[11:13]) - 5) / 15)) if 5 < int(t[11:13]) < 20 else 0.0
                  for t in times]
            hourly = {"time": times}
            for sfx in ("ecmwf_ifs025", "gfs_seamless"):
                hourly[f"shortwave_radiation_{sfx}"] = sw
                hourly[f"temperature_2m_{sfx}"] = [20.0] * 48
                for lay in ("low", "mid", "high"):
                    hourly[f"cloud_cover_{lay}_{sfx}"] = [50] * 48
            for city in tr.CITY_GEO:
                (root / f"{city}.json").write_text(json.dumps({"hourly": hourly}), encoding="utf-8")
            (root / "a.csv").write_text("date,hour,actual_ppabtm_mw,x\n" + "".join(
                f"2026-06-11,{h},9000,\n" for h in range(1, 25)), encoding="utf-8")
            got = {x["h"]: x["s"] for x in tr.load_multiyear(root / "a.csv", root)}
        noon = sum(got[h]["ghi"][0] for h in (10, 11, 12))
        self.assertAlmostEqual(noon, sum(sw[24 + h] for h in (10, 11, 12)), places=6)
        self.assertAlmostEqual(got[12]["tcc"], 0.875)
        self.assertEqual(got[12]["tp"], 0.0)


class PhysicsTest(unittest.TestCase):
    def test_poa_gain_is_seasonal_and_bounded(self):
        def ratio(day):
            _clr, ext, beam = em._pv_hour_geometry(day, 13, 36.0, 127.5)
            return em._pv_poa_eff(0.7 * ext, ext, beam, 25.0) / (0.7 * ext)
        self.assertGreater(ratio(dt.date(2026, 12, 21)), ratio(dt.date(2026, 6, 21)))
        for h in range(5, 21):
            self.assertLessEqual(em._pv_hour_geometry(dt.date(2026, 12, 21), h, 36.0, 127.5)[2], 2.6)

    def test_erbs_limits(self):
        self.assertAlmostEqual(em._pv_erbs_diffuse_fraction(0.0), 1.0)
        self.assertAlmostEqual(em._pv_erbs_diffuse_fraction(0.9), 0.165)
        self.assertGreater(em._pv_erbs_diffuse_fraction(0.3), em._pv_erbs_diffuse_fraction(0.6))


class ModelTest(PvCase):
    def state(self, **kw):
        s = {"h": 13, "lead": 1, "ghi": [600.0] * 3, "poa": [800.0] * 3, "clr": 700.0, "ext": 900.0, "sa": 0.6,
             "t2m": 20.0, "lcc": 0.2, "mcc": 0.0, "hcc": 0.0, "tcc": 0.4, "tp": 0.5, "honam": 0.0, "cc": 0.0,
             "yn": 0.0, "ks": 0.5, "kp": 0.2, "has_k": True, "ha_sin": 0.0, "sin_doy": 0.6, "cos_doy": 0.8}
        return {**s, **kw}

    def test_feature_vectors_match_names(self):
        f = dict(zip(em.PV_FEATURES, em._pv_features(self.state()), strict=True))
        self.assertEqual(len(em._pv_tree_features(self.state(), 0.5)), len(em.PV_TREE_FEATURES))
        self.assertAlmostEqual(f["poa_tcc_ecmwf"], 0.32)
        self.assertAlmostEqual(f["poa_log1p_tp"], 0.40)
        self.assertAlmostEqual(f["poa_sin_doy"], 0.48)
        self.assertAlmostEqual(f["poa_kma_sky"], 0.40)

    def test_heads_are_selected_by_kma_availability(self):
        tm = {"weights_kma": head(0.6), "weights_nokma": head(0.3), "weights": head(0.9)}
        self.assertAlmostEqual(em._pv_predict_cf(tm, self.state(), 8), 0.48)
        self.assertAlmostEqual(em._pv_predict_cf(tm, self.state(has_k=False), 8), 0.24)
        self.assertAlmostEqual(em._pv_predict_cf({"weights": head(0.9)}, self.state(), 8), 0.72)

    def test_length_mismatch_and_bad_trees_are_safe(self):
        for w in ([], [0.3], head(0.5) + [9.0, 9.0]):
            self.assertTrue(0.0 <= em._pv_predict_cf({"weights": w}, self.state(), 8) <= 1.0)
        self.assertEqual(em._pv_tree_adjust([[99, 0.0, 0.1, 0.1]], [1.0]), 0.0)
        self.assertEqual(em._pv_tree_adjust([[0, 0.5, None, None]], [1.0]), 0.0)

    def test_tree_adjustment_is_clamped(self):
        self.assertAlmostEqual(em._pv_tree_adjust([[0, 12, 0.01, [1, 0.5, 0.02, 0.03]]], [13, 0.4]), 0.02)
        self.assertEqual(em._pv_tree_adjust([0.1, 0.1], []), 0.15)
        self.assertEqual(em._pv_tree_adjust([-0.1, -0.1], []), -0.15)

    def test_legacy_model_still_runs(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        self.model["version"] = 6
        for tm in self.model["target_models"].values():
            for k in ("weights_kma", "weights_nokma", "residual_trees"):
                tm.pop(k)
            tm["weights"] = [0.3] * 3 + [0.0] * 12
        self.assertGreater(self.cf(self.build(), TODAY)[13], 30)

    def test_shipped_model_contract(self):
        path = ROOT / "models" / "pv_forecast.json"
        doc = json.loads(path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(doc["version"], 8)
        self.assertLess(path.stat().st_size, 200_000)
        self.assertEqual(tuple(doc["feature_names"]), em.PV_FEATURES)
        for key in ("benchmarks", "benchmarks_by_target", "monthly", "daily_eval_series", "peaks", "eval_slots"):
            self.assertTrue(doc[key], key)
        self.assertEqual(set(doc["benchmarks"]), set(tr.METHODS))

        def leaves(node):
            return [node] if not isinstance(node, list) else leaves(node[2]) + leaves(node[3])
        for tm in doc["target_models"].values():
            self.assertEqual(tm["weights"], tm["weights_kma"])
            self.assertEqual({len(tm["weights_kma"]), len(tm["weights_nokma"])}, {N})
            self.assertEqual([tm["weights_nokma"][i] for i in tr.KMA_IDX], [0.0, 0.0])
            self.assertTrue(all(abs(v) <= 0.15 for t in tm["residual_trees"] for v in leaves(t)))


class RuntimeTest(PvCase):
    def test_late_run_keeps_morning_slots(self):
        """00UTC 런이 도착해도 당일 09시 슬롯은 이전 런 값을 유지하고, 겹치는 슬롯은 새 런을 쓴다."""
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        before = self.cf(self.build(), TODAY)
        self.arc.add_run(dt.datetime(2026, 11, 10, 3), self.days, scale=0.5)
        samples, latest = em._pv_load_slots(self.root, set(self.days), set(tr.CITY_GEO))
        iso = TODAY.isoformat()
        self.assertEqual(samples["ECMWF"][("광주", iso, 12)][0], 480.0)
        self.assertEqual(samples["ECMWF"][("광주", iso, 15)][0], 255.0)
        self.assertEqual(latest["ECMWF"], dt.datetime(2026, 11, 10, 3))
        after = self.cf(self.build(), TODAY)
        self.assertEqual(before[8], after[8])
        self.assertGreater(after[11], 0)
        self.assertLess(after[14], before[14])

    def test_older_run_later_in_file_does_not_win(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days, scale=0.5)
        self.arc.add_run(dt.datetime(2026, 11, 9, 0), self.days)
        samples, _ = em._pv_load_slots(self.root, set(self.days), set(tr.CITY_GEO))
        self.assertEqual(samples["GFS"][("대전", TODAY.isoformat(), 12)][0], 240.0)

    def test_now_hides_future_runs(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        self.arc.add_run(dt.datetime(2026, 11, 10, 6), self.days, scale=0.1)
        doc = self.build(now=dt.datetime(2026, 11, 10, 10))
        self.assertEqual(doc["runs"]["ECMWF"], "11/09 12UTC")

    def test_output_schema(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        doc = self.build()
        self.assertEqual(len(doc["hourly"]), 96)
        for r in doc["hourly"]:
            self.assertLessEqual({"valid_kst", "date", "hour", "proposed_mw", "mean3_mw", "band_lo_mw", "band_hi_mw",
                                  "cf_pct", "targets", "regions_wm2"}, set(r))
            for t in r["targets"].values():
                self.assertEqual(set(t), {"cf_pct", "lo_cf_pct", "hi_cf_pct", "m3_cf_pct", "mw"})
                self.assertTrue(t["lo_cf_pct"] <= t["cf_pct"] <= t["hi_cf_pct"])
        json.dumps(doc, allow_nan=False)
        self.assertIsNone(doc["nowcast"])
        self.assertEqual(set(doc["capacity_scaler"].values()), {1.0})

    def test_missing_optional_weather_fields(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days, tcc_pct="", tp_mm="", lcc_pct="", t2m_C="")
        self.assertGreater(self.cf(self.build(), TODAY)[13], 0)

    def test_kma_switches_head(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        for tm in self.model["target_models"].values():
            tm["weights_nokma"] = head(0.45)
        issue = {}
        for city in tr.CITY_GEO:
            hrs = [f"20261110{h:02d}" for h in range(6, 24)]
            issue.update({city: dict.fromkeys(hrs, 12.0), f"{city}#SKY": dict.fromkeys(hrs, 1),
                          f"{city}#POP": dict.fromkeys(hrs, 0)})
        self.arc.write_json("kmafcst/20261110.json", {"2026111005": issue})
        doc = self.build()
        self.assertGreater(self.cf(doc, self.days[0])[13], 1.7 * self.cf(doc, self.days[1])[13])


class NowcastTest(PvCase):
    def setUp(self):
        super().setUp()
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        self.base = self.cf(self.build(now=dt.datetime(2026, 11, 10, 9)), TODAY)

    def actual(self, h, ratio):
        return self.base[h] / 100 * self.model["target_models"]["ppabtm"]["capacity_mw"] * ratio

    def build_nc(self, now=None):
        self.arc.write_json("model.json", self.model)
        return em.build_pv_forecast(self.root, TODAY, model_path=self.root / "model.json",
                                    now=now, enable_nowcast=True)

    def test_ratio_decays_and_past_hours_stay(self):
        self.arc.write_packets({(TODAY, h): self.actual(h, 0.8) for h in (10, 11, 12)})
        # 기본값(enable_nowcast=False)에서는 나우캐스팅 미적용
        self.assertIsNone(self.build(now=dt.datetime(2026, 11, 10, 12, 3))["nowcast"])
        doc = self.build_nc(now=dt.datetime(2026, 11, 10, 12, 3))
        got = self.cf(doc, TODAY)
        self.assertEqual(doc["nowcast"]["source"], "ppabtm")
        self.assertEqual(doc["nowcast"]["h0"], 12)
        self.assertAlmostEqual(doc["nowcast"]["ratio"]["ppabtm"], 0.8, places=2)
        for h in (9, 11, 12):
            self.assertEqual(got[h], self.base[h])
        for h in (13, 15):
            self.assertAlmostEqual(got[h] / self.base[h], 1 - 0.2 * math.exp(-(h - 12) / 4), delta=0.01)
        self.assertEqual(self.cf(doc, self.days[1]), self.cf(self.build(now=dt.datetime(2026, 11, 10, 9)), self.days[1]))

    def test_not_applied_before_11_or_with_few_packets(self):
        self.arc.write_packets({(TODAY, h): self.actual(h, 0.5) for h in (9, 10)})
        self.assertIsNone(self.build_nc(now=dt.datetime(2026, 11, 10, 10, 30))["nowcast"])
        self.arc.write_packets({(TODAY, 12): self.actual(12, 0.5)}, per_hour=5)
        self.assertIsNone(self.build_nc(now=dt.datetime(2026, 11, 10, 12, 30))["nowcast"])
        self.arc.write_packets({(TODAY, 12): self.actual(12, 0.5)})
        self.assertIsNone(self.build_nc(now=dt.datetime(2026, 11, 10, 11, 58))["nowcast"])  # 시간 미확정

    def test_ratio_is_clamped_and_zero_packets_ignored(self):
        self.arc.write_packets({(TODAY, 12): self.actual(12, 0.1)})
        self.assertEqual(self.build_nc(now=dt.datetime(2026, 11, 10, 12, 5))["nowcast"]["ratio"]["ppabtm"], 0.6)
        self.arc.write_packets({(TODAY, 12): 0.0})
        doc = self.build_nc(now=dt.datetime(2026, 11, 10, 12, 5))
        self.assertIsNone(doc["nowcast"])
        self.assertEqual(self.cf(doc, TODAY), self.base)

    def test_asos_fallback(self):
        _s, _l = em._pv_load_slots(self.root, {TODAY}, set(tr.CITY_GEO))
        hours = em._pv_day_hours(_s, tr.CITY_GEO, TODAY)
        rows = [{"TM": "2026-11-10 12:00:00", "STN": em.PV_STN[c], "SI": hours[c][("GFS", 12)][0] * 0.0036 * 0.7}
                for c in tr.CITY_GEO]
        self.arc.write("obs/2026-11.csv", ["TM", "STN", "SI"], rows)
        doc = self.build_nc(now=dt.datetime(2026, 11, 10, 12, 30))
        self.assertEqual(doc["nowcast"]["source"], "asos_si")
        self.assertAlmostEqual(doc["nowcast"]["ratio"]["ppabtm"], 0.85, places=2)

    def test_capacity_scaler(self):
        self.assertEqual(em._pv_capacity_scaler([1.05] * 7), 1.0)
        self.assertEqual(em._pv_capacity_scaler([1.05] * 8), 1.05)
        self.assertEqual(em._pv_capacity_scaler([2.0] * 8), 1.12)
        self.assertEqual(em._pv_capacity_scaler([0.2] * 8), 0.92)
        past = [TODAY - dt.timedelta(days=k) for k in range(1, 8)]  # 토·일 포함
        for d in past:
            self.arc.add_run(dt.datetime.combine(d - dt.timedelta(days=1), dt.time(12)), [d])
        self.arc.write_packets({(d, h): self.actual(h, 1.0) * (1.08 if d.weekday() < 5 else 3.0)
                                for d in past for h in (11, 12, 13, 14)})
        doc_off = self.build(now=dt.datetime(2026, 11, 10, 9))
        self.assertEqual(doc_off["capacity_scaler"]["ppabtm"], 1.0)
        doc = em.build_pv_forecast(self.root, TODAY, model_path=self.root / "model.json",
                                   now=dt.datetime(2026, 11, 10, 9), enable_capacity_scaler=True)
        self.assertAlmostEqual(doc["capacity_scaler"]["ppabtm"], 1.08, delta=0.03)
        self.assertAlmostEqual(self.cf(doc, TODAY)[13] / self.base[13], doc["capacity_scaler"]["ppabtm"], delta=0.01)


class EnsembleTest(PvCase):
    def setUp(self):
        super().setUp()
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        self.now = dt.datetime(2026, 11, 10, 9)
        self.base = self.build(now=self.now)

    def write_ens(self, run="2026110912", scale=(0.4, 0.8, 1.1), **extra):
        vk = [(d, h) for d in self.days for h in em.PV_END_HOURS]
        body = {"step": list(range(len(vk))), "valid_kst": [f"{d:%Y%m%d}{h:02d}" for d, h in vk]}
        for key, k in zip(("p10", "p50", "p90"), scale):
            body[key] = [CLEAR[h] * k for _d, h in vk]
        self.arc.write_json(f"ens/ssrd_{run}.json", {
            "run": run, "param": "ssrd_Wm2", "win_h": 3, "n_members": 50, "cities": {c: body for c in tr.CITY_GEO}, **extra})

    def test_blends_only_day2_and_day3(self):
        self.write_ens()
        doc = self.build(now=self.now)
        self.assertEqual(doc["ens_run"], "11/09 12UTC")
        for lead, day in enumerate(self.days):
            old, new = self.cf(self.base, day), self.cf(doc, day)
            if lead < 2:
                self.assertEqual(old, new)
            else:
                self.assertLess(new[13], old[13])
                self.assertLess(self.cf(doc, day, key="lo_cf_pct")[13], 0.6 * new[13])
                self.assertGreater(self.cf(doc, day, key="hi_cf_pct")[13], new[13])

    def test_missing_stale_or_broken_files_fall_back(self):
        self.write_ens(run="2026110100")
        self.write_ens(run="2026110912", param="unknown")
        (self.root / "ens" / "ssrd_2026110900.json").write_text("{", encoding="utf-8")
        doc = self.build(now=self.now)
        self.assertIsNone(doc["ens_run"])
        self.assertEqual(doc["hourly"], self.base["hourly"])

    def test_blend_also_reaches_native_kim_hours(self):
        self.arc.write_kim_1h({dt.datetime(2026, 11, 9, 12): 0.4}, self.days)
        plain = self.build(now=self.now, enable_kim_solar_1h=True)
        self.write_ens(scale=(0.0, 0.0, 1.1))
        doc = self.build(now=self.now, enable_kim_solar_1h=True)
        self.assertEqual(doc["kim_solar_1h_hours"], 60)
        for lead, blend in ((2, 0.25), (3, 0.35)):
            old, new = (self.cf(d, self.days[lead], key="m3_cf_pct")[13] for d in (plain, doc))
            self.assertAlmostEqual(new / old, 1 - blend, delta=0.01)
        self.assertEqual(self.cf(doc, self.days[1]), self.cf(plain, self.days[1]))

    def test_temperature_ensemble_ignores_ssrd(self):
        self.write_ens()
        self.arc.write_json("ens/2026110900.json", {"run": "2026110900", "param": "2t", "cities": {"서울": {"p50": [1]}}})
        self.assertEqual(em.load_latest_ens(self.root, self.now)["param"], "2t")


class KimHourlySolarTest(PvCase):
    RUN = dt.datetime(2026, 11, 9, 12)
    NOW = dt.datetime(2026, 11, 10, 10)

    def setUp(self):
        super().setUp()
        self.arc.add_run(self.RUN, self.days)

    def kim(self, now=None, day=TODAY, city="광주"):
        samples, _ = em._pv_load_slots(self.root, set(self.days), set(tr.CITY_GEO), now)
        hours = em._pv_day_hours(samples, tr.CITY_GEO, day)[city]
        return {h: hours[("KIM", h)] for h in range(7, 22)}, {h: hours[("GFS", h)] for h in range(7, 22)}

    def test_same_or_newer_run_overrides_only_kim_solar(self):
        base, gfs = self.kim()
        for run in (self.RUN, self.RUN + dt.timedelta(hours=6)):
            self.arc.write_kim_1h({run: 0.5}, self.days)
            got, got_gfs = self.kim()
            self.assertEqual([got[h][0] for h in range(7, 22)], [50.0 * h for h in range(7, 22)])
            self.assertEqual(got_gfs[12], gfs[12])
            self.assertEqual(got[12][1], base[12][1])  # 기온은 3시간 자료

    def test_older_run_does_not_override_newer_slots(self):
        base, _ = self.kim()
        self.arc.write_kim_1h({self.RUN - dt.timedelta(hours=6): 0.5}, self.days)
        self.assertEqual(self.kim()[0], base)

    def test_latest_run_at_or_before_issue_wins(self):
        # 발표 10 KST = 01 UTC. 01 UTC 런은 허용하고 그 뒤 런은 쓰지 않는다.
        self.arc.write_kim_1h({dt.datetime(2026, 11, 10, 6): 0.9, dt.datetime(2026, 11, 10, 1): 0.7,
                               dt.datetime(2026, 11, 10, 0): 0.4, self.RUN: 0.2}, self.days[1:])
        self.assertEqual(self.kim(self.NOW, self.days[1])[0][13][0], 910.0)
        self.arc.write_kim_1h({dt.datetime(2026, 11, 10, 6): 0.9}, self.days)
        self.assertEqual(self.build(now=self.NOW)["kim_solar_1h_hours"], 0)

    def test_partial_hours_and_bad_rows_fall_back_to_disaggregation(self):
        base, _ = self.kim()
        self.arc.write_kim_1h({self.RUN: 0.5}, self.days, hours=(12, 13))
        path = self.root / "kim_solar_1h" / "2026-11.csv"
        with path.open("a", encoding="utf-8") as f:
            f.write("2026-11-09 12:00,2026-11-10 14:00,17,광주,nan\nbroken,2026-11-10 15:00,18,광주,500\n")
        got, _ = self.kim()
        self.assertEqual((got[12][0], got[13][0]), (600.0, 650.0))
        self.assertEqual({h: got[h] for h in base if h not in (12, 13)}, {h: base[h] for h in base if h not in (12, 13)})

    def test_used_when_three_hour_kim_is_absent(self):
        self.arc.rows = [r for r in self.arc.rows if r["model"] != "KIM"]
        self.arc.write("forecast/2026-11.csv", FC_COLS, self.arc.rows)
        self.arc.write_kim_1h({self.RUN: 0.5}, self.days)
        self.assertEqual(self.kim()[0][12][0], 600.0)
        self.assertGreater(self.cf(self.build(now=self.NOW, enable_kim_solar_1h=True), TODAY)[13], 0)

    def test_payload_count_and_clean_noop_without_files(self):
        plain = self.build(now=self.NOW, enable_kim_solar_1h=True)
        self.assertEqual(plain["kim_solar_1h_hours"], 0)
        self.arc.write_kim_1h({self.RUN: 0.5}, self.days[:1])
        self.assertEqual(self.build(now=self.NOW)["kim_solar_1h_hours"], 0)  # 기본 OFF
        doc = self.build(now=self.NOW, enable_kim_solar_1h=True)
        self.assertEqual(doc["kim_solar_1h_hours"], 15)
        self.assertNotEqual(self.cf(doc, TODAY), self.cf(plain, TODAY))
        for d in self.days[1:]:
            self.assertEqual(self.cf(doc, d), self.cf(plain, d))
        json.dumps(doc, allow_nan=False)

    def test_ensemble_blend_keeps_the_block_mean(self):
        iso, cg = TODAY.isoformat(), tr.CITY_GEO["광주"]
        native = {("광주", iso, h): v for h, v in ((10, 300.0), (11, 420.0), (12, 510.0))}
        em._pv_blend_kim_1h(native, 200.0, 0.25, ("광주", iso, 12), cg)
        self.assertAlmostEqual(sum(native.values()) / 3, 0.75 * 410.0 + 0.25 * 200.0)
        self.assertLess(native[("광주", iso, 10)], native[("광주", iso, 12)])


class LeadShrinkTest(PvCase):
    def setUp(self):
        super().setUp()
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days)
        # 14–15시만 흐리게 해 시간별 요철을 만든다.
        for r in self.arc.rows:
            if r["valid_kst"][11:13] == "15":
                r["dswrf_avg_Wm2"] = 200.0
        self.arc.write("forecast/2026-11.csv", FC_COLS, self.arc.rows)
        self.base = self.build()

    def test_only_day2_and_day3_change_and_energy_is_kept(self):
        self.model["lead_shrink"] = {"2": 0.2, "3": 0.2}
        doc = self.build()
        for lead, day in enumerate(self.days):
            old, new = self.cf(self.base, day), self.cf(doc, day)
            if lead < 2:
                self.assertEqual(old, new)
                continue
            self.assertGreater(new[14], old[14])
            self.assertLess(new[11], old[11])
            self.assertAlmostEqual(sum(new.values()), sum(old.values()), delta=0.05 * 13 + 1e-9)
        for r in doc["hourly"]:
            for t in r["targets"].values():
                self.assertTrue(t["lo_cf_pct"] <= t["cf_pct"] <= t["hi_cf_pct"])

    def test_zero_missing_or_invalid_config_is_a_noop(self):
        for table in ({"2": 0.0, "3": 0.0}, {}, None, [0.2], {"2": "x", "3": 7}):
            self.model["lead_shrink"] = table
            self.assertEqual(self.build()["hourly"], self.base["hourly"])

    def test_shrink_formula(self):
        clr = {11: 400.0, 12: 500.0, 13: 100.0}
        cf = {11: 0.4, 12: 0.2, 13: 0.1}
        full = em._pv_shrink_day(cf, clr, 1.0)
        for h in cf:
            self.assertAlmostEqual(full[h], 0.0007 * clr[h])
            self.assertAlmostEqual(em._pv_shrink_day(cf, clr, 0.25)[h], 0.75 * cf[h] + 0.25 * full[h])
        self.assertEqual(em._pv_shrink_day(cf, clr, 0.0), cf)
        self.assertEqual(em._pv_shrink_day({}, clr, 0.5), {})

    def test_shipped_model_shrinks_only_day2_and_day3(self):
        doc = json.loads((ROOT / "models" / "pv_forecast.json").read_text(encoding="utf-8"))
        self.assertEqual(set(doc["lead_shrink"]), {"2", "3"})
        self.assertEqual([em._pv_lead_shrink(doc, k) for k in (0, 1)], [0.0, 0.0])
        self.assertTrue(all(0.0 <= v <= max(tr.SHRINK_GRID) for v in doc["lead_shrink"].values()))
        for lead in ("D+0", "D+1"):
            self.assertEqual(doc["lead_benchmarks"][lead]["proposed"], doc["lead_benchmarks"][lead]["unshrunk"])

    def test_walk_forward_choice_never_sees_its_own_block(self):
        def rows(day, obs):  # raw 10, 완전 축소 20
            return [{"date": day, "lead": lead, "obs": {"ppabtm": obs},
                     "pred": {"ppabtm": {"proposed": 10.0, "flat": {"proposed": 20.0}}}} for lead in range(4)]
        folds = [(rows(d, o), {"start": d}) for d, o in (("2026-09-17", 10.0), ("2026-10-01", 20.0), ("2026-10-14", 20.0))]
        tr.apply_nested_shrink(folds)
        self.assertEqual([f["lead_shrink"]["2"] for _r, f in folds], [0.0, 0.0, 0.0])
        folds = [(rows(d, o), {"start": d}) for d, o in (("2026-09-17", 20.0), ("2026-10-01", 10.0))]
        tr.apply_nested_shrink(folds)
        self.assertEqual(folds[1][1]["lead_shrink"], {"2": max(tr.SHRINK_GRID), "3": max(tr.SHRINK_GRID)})
        self.assertEqual([r["pred"]["ppabtm"]["proposed"] for r in folds[1][0]], [10.0, 10.0, 13.5, 13.5])


class KrsiTest(PvCase):
    CAP = 42547.06
    MON = dt.date(2026, 4, 13)  # 봄 평일

    def krsi(self, start, drops, sukub=None, anom=None, initial_streak=0):
        """drops: D+0부터의 정오대 결손율(%)."""
        days = [start + dt.timedelta(days=k) for k in range(4)]
        hourly = [{"date": d.isoformat(), "hour": h, "targets": {"total": {
            "mw": em._krsi_expected_gw(d, self.CAP) * 1000.0 * (1.0 - drop / 100.0) if 12 <= h <= 15 else 0}}}
            for d, drop in zip(days, drops) for h in range(1, 25)]
        doc = em._build_krsi(hourly, days, self.CAP, sukub, anom, initial_streak=initial_streak)
        json.dumps(doc, allow_nan=False)
        return doc["days"]

    def write_sukub(self, rows, month="2026-11"):
        cols = ["baseDateTime", "kst_iso", "supp_ability_mw", "curr_pwr_tot_mw", "forecast_load_mw", "supp_reserve_mw",
                "supp_reserve_rate", "oper_reserve_mw", "oper_reserve_rate", "fetched_utc"]
        self.arc.write(f"sukub/{month}.csv", cols, [
            {"baseDateTime": stamp, "supp_ability_mw": 90000, "curr_pwr_tot_mw": 70000, "forecast_load_mw": 75000,
             "supp_reserve_mw": reserve, "supp_reserve_rate": 28.57, "oper_reserve_mw": 12000} for stamp, reserve in rows])

    def test_expected_output_is_smooth_and_seasonal(self):
        exp = {d: em._krsi_expected_gw(d, self.CAP) for d in (dt.date(2024, 1, 1) + dt.timedelta(days=k) for k in range(732))}
        self.assertAlmostEqual(exp[dt.date(2024, 12, 15)], 14.7, places=1)
        self.assertAlmostEqual(exp[dt.date(2024, 5, 15)], 26.2, places=1)
        self.assertEqual((min(exp, key=exp.get).month, max(exp, key=exp.get).month), (12, 5))
        self.assertLess(max(abs(exp[d + dt.timedelta(days=1)] - v) for d, v in exp.items() if d + dt.timedelta(days=1) in exp), 0.2)
        mid = em._krsi_expected_gw(dt.date(2024, 12, 31), self.CAP)
        self.assertAlmostEqual(mid, (34.5 + (44.7 - 34.5) * 16 / 31) / 100 * 42.54706)

    def test_tiers_and_streak_bonus(self):
        days = self.krsi(self.MON, [0, 50, 100, 100])
        self.assertEqual([d["streak"] for d in days], [0, 1, 2, 3])
        self.assertEqual([d["p"] for d in days], [0, 0, 8, 12])
        self.assertEqual([d["score"] for d in days], [0, 48, 78, 82])
        self.assertEqual([d["tier"] for d in days], ["정상", "태양광 관심", "태양광 유의", "태양광 경고"])
        # 직전 2일 연속 저출력이 이어질 때 3일/4일/5일/6일 연속 가점 확인
        cont = self.krsi(self.MON, [50, 50, 50, 50], initial_streak=2)
        self.assertEqual([d["streak"] for d in cont], [3, 4, 5, 6])
        self.assertEqual([d["p"] for d in cont], [12, 15, 18, 18])
        self.assertEqual(self.krsi(self.MON, [80, 0, 0, 0])[0]["tier"], "태양광 유의")
        self.assertEqual([em._krsi_tier(v) for v in (39, 40, 59, 60, 79, 80)],
                         ["정상", "태양광 관심", "태양광 관심", "태양광 유의", "태양광 유의", "태양광 경고"])
        # 40% 미만인 날은 연속일수를 끊는다.
        self.assertEqual([d["p"] for d in self.krsi(self.MON, [50, 50, 39, 50])], [0, 8, 0, 0])

    def test_demand_term_by_season(self):
        def d0(day, anom, drop=100):
            return self.krsi(day, [drop, 0, 0, 0], anom={day.isoformat(): anom} if anom is not None else None)[0]["d"]
        winter, summer = dt.date(2026, 12, 14), dt.date(2026, 8, 10)
        self.assertEqual([d0(winter, a) for a in (None, 0, 4, -4, -9, 12)], [15, 15, 9, 21, 25, 0])
        self.assertEqual([d0(summer, a) for a in (None, 2, 9, -3)], [5, 11, 25, 0])
        self.assertEqual(d0(self.MON, 5), 10)
        self.assertEqual(d0(winter, -9, drop=30), 0)  # 결손 5 GW 미만

    def test_offday_and_single_day_caps(self):
        sat = self.krsi(dt.date(2026, 4, 18), [100, 100, 0, 0])
        self.assertEqual([(d["d"], d["score"], d["capped"], d["tier"]) for d in sat[:2]], [(0, 59, True, "태양광 관심")] * 2)
        new_year = self.krsi(dt.date(2027, 1, 1), [100, 0, 0, 0])[0]
        self.assertTrue(new_year["offday"])
        self.assertLessEqual(new_year["score"], 59)
        # 2월 한파 평일: 같은 하루짜리 결손도 D+2부터는 79점을 넘지 못한다.
        cold = {f"2026-02-{d}": -10.0 for d in range(23, 27)}
        near = self.krsi(dt.date(2026, 2, 23), [100, 0, 0, 0], anom=cold)[0]
        self.assertEqual((near["score"], near["tier"]), (85, "태양광 경고"))
        for lead in (2, 3):
            far = self.krsi(dt.date(2026, 2, 23), [100 if k == lead else 0 for k in range(4)], anom=cold)[lead]
            self.assertEqual((far["streak"], far["score"], far["tier"]), (1, 79, "태양광 유의"))

    def test_reserve_erosion_does_not_double_count(self):
        drops = [40, 60, 60, 0]
        plain, live = self.krsi(self.MON, drops), self.krsi(self.MON, drops, sukub={"supp_reserve_gw": 15.0})
        d0, d1 = live[0]["deficit_gw"], live[1]["deficit_gw"]
        self.assertAlmostEqual(live[0]["expected_reserve_gw"], 15.0)  # 당일은 실측 예비력 그대로
        self.assertAlmostEqual(live[1]["expected_reserve_gw"], 15.0 + d0 - d1, delta=0.02)
        for day, deficit in ((live[0], d0), (live[1], d1)):
            self.assertAlmostEqual(day["normal_sun_reserve_gw"], 15.0 + d0, delta=0.01)
            self.assertAlmostEqual(day["erosion_pct"], 100 * deficit / (15.0 + d0), delta=0.1)
        shadow = ("normal_sun_reserve_gw", "expected_reserve_gw", "erosion_pct")
        self.assertTrue(all(d[k] is None for d in [*live[2:], *plain] for k in shadow))
        for a, b in zip(plain, live):  # 참고값은 점수를 바꾸지 않는다.
            self.assertEqual({k: v for k, v in a.items() if k not in shadow}, {k: v for k, v in b.items() if k not in shadow})
        self.assertIsNone(self.krsi(self.MON, drops, sukub={"supp_reserve_gw": 0.0})[0]["erosion_pct"])

    def test_missing_midday_input_is_not_a_deficit(self):
        rows = [{"date": TODAY.isoformat(), "hour": h, "regions_wm2": {}, "targets": {"total": {"mw": 0}}} for h in range(1, 25)]
        self.assertEqual(em._build_krsi(rows, self.days, self.CAP)["days"], [])

    def test_sukub_loader_picks_latest_row_at_or_before_now(self):
        now = dt.datetime(2026, 11, 10, 14, 2)
        self.assertIsNone(em._pv_load_latest_sukub(self.root, TODAY, now))
        self.write_sukub([("20261110135500", 21000), ("20261110140000", ""), ("broken", 1), ("20261110140500", 9000)])
        got = em._pv_load_latest_sukub(self.root, TODAY, now)
        self.assertEqual((got["kst_iso"], got["supp_reserve_gw"], got["supp_ability_gw"]), ("2026-11-10 13:55", 21.0, 90.0))
        self.assertEqual(em._pv_load_latest_sukub(self.root, TODAY, now.replace(tzinfo=em.KST)), got)
        self.assertIsNone(em._pv_load_latest_sukub(self.root, TODAY, dt.datetime(2026, 11, 10, 13, 0)))
        self.assertIsNone(em._pv_load_latest_sukub(self.root, TODAY, dt.datetime(2026, 11, 11, 15, 0)))
        # 월 경계: 전날 밤 자료는 지난달 파일에서 읽는다.
        self.write_sukub([("20261130235500", 18000)])
        got = em._pv_load_latest_sukub(self.root, dt.date(2026, 12, 1), dt.datetime(2026, 12, 1, 0, 3))
        self.assertEqual(got["supp_reserve_gw"], 18.0)

    def test_temperature_anomaly_uses_latest_min_max(self):
        def issue(tmn, tmx, days):
            return {f"{c}#{k}": {f"{d:%Y%m%d}{h}": v for d in days} for c in em.CITY_ORDER
                    for k, h, v in (("TMN", "06", tmn), ("TMX", "15", tmx))}
        self.arc.write_json("kmafcst/20261109.json", {"2026110917": issue(0.0, 10.0, self.days[:3])})
        self.arc.write_json("kmafcst/20261110.json", {"2026111005": issue(2.0, 12.0, self.days[1:3]),
                                                       "2026111017": issue(30.0, 30.0, self.days)})
        norm = json.loads((ROOT / "energy_runtime" / "energy_normals.json").read_text(encoding="utf-8"))
        got = em._krsi_temp_anomalies(self.root, self.days, dt.datetime(2026, 11, 10, 9))
        self.assertEqual(list(got), [d.isoformat() for d in self.days[:3]])
        for d, mean in zip(self.days, (5.0, 7.0, 7.0)):
            n = norm[f"{d:%m-%d}"]
            self.assertAlmostEqual(got[d.isoformat()], mean - (n["min"]["mean"] + n["max"]["mean"]) / 2, delta=0.051)

    def test_payload_with_and_without_sukub(self):
        self.arc.add_run(dt.datetime(2026, 11, 9, 12), self.days, scale=0.4)
        now = dt.datetime(2026, 11, 10, 13, 0)
        plain = self.build(now=now)
        self.assertEqual((plain["krsi"]["version"], plain["krsi"]["scope"], plain["krsi"]["sukub"]), (1, "total_pv_national", None))
        self.assertEqual([d["date"] for d in plain["krsi"]["days"]], [d.isoformat() for d in self.days])
        self.assertTrue(all(0 <= d["score"] <= 100 and d["deficit_gw"] > 0 for d in plain["krsi"]["days"]))
        mw = [r["targets"]["total"]["mw"] for r in plain["hourly"] if r["date"] == TODAY.isoformat() and 12 <= r["hour"] <= 15]
        self.assertAlmostEqual(plain["krsi"]["days"][0]["output_gw"], sum(mw) / 4000, delta=0.006)
        self.write_sukub([("20261110125500", 20000)])
        live = self.build(now=now)
        self.assertEqual(live["krsi"]["sukub"]["supp_reserve_gw"], 20.0)
        self.assertGreater(live["krsi"]["days"][0]["erosion_pct"], 0)
        self.assertEqual([d["score"] for d in live["krsi"]["days"]], [d["score"] for d in plain["krsi"]["days"]])
        self.assertEqual(live["hourly"], plain["hourly"])
        for doc in (plain, live):
            json.dumps(doc, allow_nan=False)

    def test_index_reaches_day_four_without_extending_hourly(self):
        run, now = dt.datetime(2026, 11, 9, 12), dt.datetime(2026, 11, 10, 10)
        self.arc.add_run(run, self.days, scale=0.4)
        four = self.build(now=now)
        d4 = TODAY + dt.timedelta(days=4)
        self.arc.add_run(run, [d4], scale=0.2)
        five = self.build(now=now)
        self.assertEqual([d["lead"] for d in five["krsi"]["days"]], [0, 1, 2, 3, 4])
        self.assertEqual(five["krsi"]["days"][:4], four["krsi"]["days"])
        self.assertEqual([d["lead"] for d in five["kcri"]["days"]], [0, 1, 2, 3, 4])
        self.assertEqual(five["kcri"]["days"][:4], four["kcri"]["days"])
        self.assertLess(five["krsi"]["days"][4]["output_gw"], five["krsi"]["days"][3]["output_gw"])
        self.assertEqual({k: v for k, v in five.items() if k not in ("krsi", "kcri")},
                         {k: v for k, v in four.items() if k not in ("krsi", "kcri")})
        # D+4 는 같은 자료를 D+3 으로 볼 때와 같은 값이어야 한다(시간별 경로와 동일한 연산).
        later = self.build(now=now + dt.timedelta(days=1), today=TODAY + dt.timedelta(days=1))
        self.assertEqual(later["krsi"]["days"][3]["output_gw"], five["krsi"]["days"][4]["output_gw"])

    def test_past_lunar_and_substitute_holidays(self):
        off = ("2021-02-12", "2022-03-09", "2023-10-02", "2024-09-17", "2025-06-03", "2026-02-17", "2026-07-17", "2026-10-05")
        self.assertTrue(all(em._krsi_offday(dt.date.fromisoformat(d)) for d in off))
        # 제헌절은 2026년부터 공휴일이다.
        self.assertFalse(any(em._krsi_offday(dt.date.fromisoformat(d)) for d in ("2023-07-17", "2024-07-17", "2026-02-19")))

    def test_history_copy_prefers_first_valid_file(self):
        site = self.root / "site"
        self.assertFalse(em.copy_krsi_history(site, self.root / "a"))
        self.arc.write_json("a/krsi_history.json", ["broken"])
        self.arc.write_json("b/krsi_history.json", {"version": 1, "days": []})
        self.assertTrue(em.copy_krsi_history(site, self.root / "a", self.root / "b"))
        self.assertEqual(json.loads((site / "energy_main" / "krsi_history.json").read_text(encoding="utf-8")),
                         {"version": 1, "days": []})


class KrsiHistoryTest(PvCase):
    def write_obs(self, si, days, cities=kh.SOLAR_CITIES, ta=10.0):
        self.arc.write("obs/2026-11.csv", ["TM", "STN", "TA", "SI"], [
            {"TM": f"{d} {h:02d}:00:00", "STN": em.PV_STN[c], "TA": ta, "SI": si if 9 <= h <= 17 else ""}
            for d in days for h in range(24) for c in cities])

    def test_private_hourly_actuals_are_never_read(self):
        self.write_obs(1.0, self.days)
        self.arc.write_packets({(TODAY, h): 9000.0 for h in em.KRSI_HOURS})
        self.arc.write("ppabtm/kpx_hourly_2026.csv", ["date", "hour", "total_pv_mw"], [{"date": TODAY, "hour": 13, "total_pv_mw": 1}])
        with tempfile.TemporaryDirectory() as tmp:
            view = kh.public_view(self.root, "unused", Path(tmp))
            self.assertEqual([p.name for p in (view / "ppabtm").iterdir()], ["2026-11.csv"])

    def test_solar_unit_conversion_and_monotonic_output(self):
        got = []
        for si in (0.0, 0.3, 1.0, 1.8):
            self.write_obs(si, [TODAY])
            obs = kh.load_obs(self.root)
            self.assertAlmostEqual(obs[("광주", TODAY.isoformat(), 13)][0], si * 277.78, delta=0.01)
            mw = kh.obs_midday_mw(obs, self.model | {"version": 8}, TODAY)
            self.assertEqual(sorted(mw), list(em.KRSI_HOURS))
            got.append(mw[13])
        self.assertEqual(got[0], 0.0)  # 관측된 0 은 결측이 아니다.
        self.assertEqual(got, sorted(set(got)))

    def test_missing_station_uses_nearest_and_sparse_day_is_dropped(self):
        self.write_obs(1.0, [TODAY])
        full = kh.obs_midday_mw(kh.load_obs(self.root), self.model, TODAY)
        self.write_obs(1.0, [TODAY], [c for c in kh.SOLAR_CITIES if c != "광주"])
        filled = kh.obs_midday_mw(kh.load_obs(self.root), self.model, TODAY)
        for h in em.KRSI_HOURS:
            self.assertAlmostEqual(filled[h] / full[h], 1.0, delta=0.03)
        obs = kh.load_obs(self.root)  # 주변은 맑은데 0 만 적는 일사계는 결측으로 본다.
        obs.update({("광주", TODAY.isoformat(), h): (0.0, 10.0) for h in em.KRSI_HOURS})
        self.assertEqual(kh.obs_midday_mw(obs, self.model, TODAY), filled)
        self.write_obs(1.0, [TODAY], ["서울", "대전"])
        self.assertEqual(kh.obs_midday_mw(kh.load_obs(self.root), self.model, TODAY), {})

    def test_published_history_matches_locked_schema(self):
        doc = json.loads((ROOT / "verification" / "krsi_history.json").read_text(encoding="utf-8"))
        self.assertEqual(sorted(doc), ["days", "generated_utc", "range", "version", "years"])
        days = doc["days"]
        self.assertEqual(doc["range"], [days[0]["d"], days[-1]["d"]])
        self.assertEqual([d["d"] for d in days], sorted({d["d"] for d in days}))
        streaks, tiers = {}, {}
        for d in days:
            self.assertEqual(list(d), ["d", "s", "t", "st", "def", "pv", "sp", "dp", "pp", "fc", "src"])
            self.assertTrue(0 <= d["s"] <= 100 and (d["fc"] is None or 0 <= d["fc"] <= 100) and d["src"] in ("ppabtm", "obs"))
            self.assertEqual(kh.TIERS[d["t"]], em._krsi_tier(d["s"]))
            day = dt.date.fromisoformat(d["d"])
            self.assertIn(d["st"], (0, streaks.get(day - dt.timedelta(days=1), 0) + 1))
            self.assertFalse(em._krsi_offday(day) and d["s"] > 59)
            streaks[day] = d["st"]
            tiers.setdefault(d["d"][:4], []).append(d["t"])
        self.assertEqual(doc["years"], {y: {"watch": t.count(1), "warn": t.count(2), "alert": t.count(3), "days": len(t)}
                                        for y, t in tiers.items()})


class TrainerTest(unittest.TestCase):
    def test_irls_resists_outliers(self):
        X = [[1.0, i / 50] for i in range(100)]
        y = [0.2 + 0.3 * x[1] for x in X]
        for i in range(0, 100, 10):
            y[i] += 5.0
        w = tr.fit_irls(X, y, strength=1e-9, iters=60)
        self.assertAlmostEqual(w[0], 0.2, delta=0.01)
        self.assertAlmostEqual(w[1], 0.3, delta=0.01)

    def test_prior_and_frozen_columns(self):
        X, y = [[1.0, 1.0]] * 20, [0.5] * 20
        w = tr.fit_irls(X, y, prior=[0.1, 9.0], strength=1e6, frozen=[1])
        self.assertAlmostEqual(w[0], 0.1, places=3)
        self.assertEqual(w[1], 0.0)

    def test_trees_respect_min_leaf_and_match_runtime(self):
        X = [[i % 24, i / 400] for i in range(400)]
        r = [0.05 if x[1] > 0.5 else -0.05 for x in X]
        trees = tr.fit_trees(X, r, n_trees=30, depth=2, min_leaf=80, lr=0.2)
        self.assertAlmostEqual(em._pv_tree_adjust(trees, [3, 0.9]), 0.05, delta=0.005)
        self.assertAlmostEqual(em._pv_tree_adjust(trees, [3, 0.1]), -0.05, delta=0.005)
        self.assertNotIsInstance(tr.fit_trees(X[:150], r[:150], n_trees=1, min_leaf=80)[0], list)


class KcriTest(unittest.TestCase):
    def test_kcri_level_rules(self):
        # 주말·휴일: >=0.90 주의(2), >=0.80 관심(1), <0.80 보통(0) — 기온 무관
        self.assertEqual(em._kcri_level(0.799, True, True), 0)
        self.assertEqual(em._kcri_level(0.800, True, False), 1)
        self.assertEqual(em._kcri_level(0.899, True, True), 1)
        self.assertEqual(em._kcri_level(0.900, True, False), 2)
        # 평일: >=0.98 & 온화 -> 주의(2), >=0.98 & 비온화 -> 관심(1 상한), >=0.90 -> 관심(1), <0.90 -> 보통(0)
        self.assertEqual(em._kcri_level(0.899, False, True), 0)
        self.assertEqual(em._kcri_level(0.900, False, False), 1)
        self.assertEqual(em._kcri_level(0.979, False, True), 1)
        self.assertEqual(em._kcri_level(0.980, False, True), 2)
        self.assertEqual(em._kcri_level(1.050, False, False), 1)

    def test_build_kcri_mainland_and_temp_cap(self):
        # 2026-10-16(금, 평일), 2026-10-17(토, 주말), 2026-10-18(일, 주말), 2026-10-19(월, 평일 비온화)
        days = [dt.date(2026, 10, d) for d in (16, 17, 18, 19)]
        states = {
            "2026-10-16": {h: {"kc_honam": 1.02, "kc_nat": 0.98, "t2m": 20.0} for h in em.KRSI_HOURS},
            "2026-10-17": {h: {"kc_honam": 0.92, "kc_nat": 0.90, "t2m": 6.0} for h in em.KRSI_HOURS},
            "2026-10-18": {h: {"kc_honam": 0.72, "kc_nat": 0.74, "t2m": 18.0} for h in em.KRSI_HOURS},
            "2026-10-19": {h: {"kc_honam": 1.04, "kc_nat": 1.00, "t2m": 31.0} for h in em.KRSI_HOURS},
        }
        out = em._build_kcri(states, days)
        self.assertEqual(out["status"], "experimental")
        self.assertEqual(out["scope"], "mainland")
        self.assertFalse(out["jeju_enabled"])
        self.assertEqual(len(out["days"]), 4)
        # 10-16 평일 온화 kc_eff=1.00 -> 주의(2)
        self.assertEqual(out["days"][0]["level"], 2)
        self.assertEqual(out["days"][0]["tier"], "주의")
        self.assertFalse(out["days"][0]["temp_capped"])
        # 10-17 주말 비온화 kc_eff=0.91 -> 주의(2)
        self.assertEqual(out["days"][1]["level"], 2)
        self.assertTrue(out["days"][1]["offday"])
        # 10-18 주말 kc_eff=0.73 -> 보통(0)
        self.assertEqual(out["days"][2]["level"], 0)
        self.assertEqual(out["days"][2]["tier"], "보통")
        # 10-19 평일 비온화(31℃) kc_eff=1.02 -> 관심(1) + temp_capped=True
        self.assertEqual(out["days"][3]["level"], 1)
        self.assertEqual(out["days"][3]["tier"], "관심")
        self.assertTrue(out["days"][3]["temp_capped"])

    def test_build_kcri_skips_incomplete_midday(self):
        days = [dt.date(2026, 10, 16)]
        states = {"2026-10-16": {12: {"kc_honam": 0.95, "kc_nat": 0.95, "t2m": 18.0}}}
        out = em._build_kcri(states, days)
        self.assertEqual(out["days"], [])


if __name__ == "__main__":
    unittest.main()
