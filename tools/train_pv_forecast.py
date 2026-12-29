"""Train & walk-forward backtest regional market PV generation forecast (MW).

Compares against:
  1) Persistence (yesterday same-hour actual)
  2) Single NWP models (KIM, GFS, ECMWF)
  3) 3-model simple mean
  4) Proposed model: weighted 3-model dswrf + t2m/solar-elevation POA + L/M/H cloud layers

Outputs: models/pv_forecast.json (lightweight per-region Ridge weights + verified backtest metrics)
"""
from __future__ import annotations

import csv
import datetime as dt
import glob
import json
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIF = ROOT / "verification"
OUT_PATH = ROOT / "models" / "pv_forecast.json"

REG_TO_CITY = {
    "서울시": "서울", "인천시": "인천", "경기도": "수원",
    "강원도": "원주",
    "대전시": "대전", "세종시": "대전", "충청남도": "대전", "충청북도": "대전",
    "전라북도": "전주",
    "전라남도": "광주", "광주시": "광주", "전남광주통합특별시": "광주",
    "대구시": "대구", "경상북도": "대구",
    "부산시": "부산", "울산시": "부산", "경상남도": "부산",
    "제주도": "제주",
}

REGION_LABELS = {
    "광주": "전남·광주", "대전": "충청권", "대구": "대구·경북",
    "전주": "전북", "부산": "부울경", "수원": "경기",
    "제주": "제주", "원주": "강원", "인천": "인천", "서울": "서울",
}

CITY_LAT = {
    "서울": 37.57, "인천": 37.48, "수원": 37.27, "원주": 37.34,
    "대전": 36.37, "전주": 35.82, "광주": 35.17, "대구": 35.88,
    "부산": 35.10, "제주": 33.51,
}


def solar_sin_alt(iso_date: str, end_hour: int, lat_deg: float) -> float:
    doy = dt.datetime.strptime(iso_date, "%Y-%m-%d").timetuple().tm_yday
    hr_mid = end_hour - 1.5
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    ha = math.radians(15.0 * (hr_mid - 12.5))
    lat_r = math.radians(lat_deg)
    val = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    return max(0.28, val)


def features_of(s: dict) -> list[float]:
    ens = s["ens"]
    return [
        s["e"],
        s["g"],
        s["k"],
        ens * (s["t2m"] - 20.0) / 100.0,
        ens / s["sin_alt"] * 0.1,
        ens * s["lcc"],
        ens * s["mcc"],
        ens * s["hcc"],
    ]


def solve_ridge(X: list[list[float]], y: list[float], l2: float = 50.0) -> list[float]:
    d = len(X[0])
    A = [[(l2 if i == j else 0.0) for j in range(d)] for i in range(d)]
    b = [0.0] * d
    for row, yi in zip(X, y):
        for i in range(d):
            b[i] += row[i] * yi
            for j in range(d):
                A[i][j] += row[i] * row[j]
    for i in range(d):
        piv = A[i][i]
        for j in range(i, d):
            A[i][j] /= piv
        b[i] /= piv
        for k in range(d):
            if k == i:
                continue
            f = A[k][i]
            for j in range(i, d):
                A[k][j] -= f * A[i][j]
            b[k] -= f * b[i]
    return b


def dot(w: list[float], x: list[float]) -> float:
    return sum(a * b for a, b in zip(w, x))


def load_pv() -> tuple[dict, dict]:
    pv_city_hr: dict[tuple[str, str, int], float] = defaultdict(float)
    for path in sorted(glob.glob(str(VERIF / "pv" / "????.csv"))):
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                ymd = r["tradeYmd"].strip()
                iso = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
                hr = int(r["tradeNo"])
                city = REG_TO_CITY.get(r["regionNm"].strip())
                if not city:
                    continue
                try:
                    pv_city_hr[(city, iso, hr)] += float(r["amgo"])
                except (ValueError, TypeError):
                    continue
    city_peak: dict[str, float] = {}
    for city in sorted(set(REG_TO_CITY.values())):
        vals = sorted(v for (c, _d, h), v in pv_city_hr.items() if c == city and 11 <= h <= 14)
        if vals:
            city_peak[city] = round(vals[int(len(vals) * 0.98)], 1)
    return pv_city_hr, city_peak


def load_forecasts(max_date: str) -> dict:
    fcst = {}
    for path in sorted(glob.glob(str(VERIF / "forecast" / "2026-*.csv"))):
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                m = r["model"]
                if m not in ("ECMWF", "GFS", "KIM"):
                    continue
                vk = r["valid_kst"].strip()
                if not (vk.endswith(" 12:00") or vk.endswith(" 15:00") or vk.endswith(" 18:00")):
                    continue
                if vk[:10] > max_date:
                    continue
                try:
                    step = int(float(r["step_h"]))
                    if not (12 <= step <= 36):
                        continue
                    if r.get("win_h", "").strip() not in ("3", "3.0"):
                        continue
                    dswrf = float(r["dswrf_avg_Wm2"])
                    t2m = float(r["t2m_C"]) if r.get("t2m_C", "").strip() else 20.0
                    lcc = float(r["lcc_pct"]) if r.get("lcc_pct", "").strip() else math.nan
                    mcc = float(r["mcc_pct"]) if r.get("mcc_pct", "").strip() else math.nan
                    hcc = float(r["hcc_pct"]) if r.get("hcc_pct", "").strip() else math.nan
                except (ValueError, KeyError):
                    continue
                key = (m, r["city"].strip(), vk)
                prev = fcst.get(key)
                if prev is None or abs(step - 24) < abs(prev[0] - 24):
                    fcst[key] = (step, dswrf, t2m, lcc, mcc, hcc)
    return fcst


def eval_metrics(pairs: list[tuple[float, float]], peak: float) -> dict:
    n = len(pairs)
    if not n:
        return {"n": 0, "mae": 0.0, "rmse": 0.0, "bias": 0.0, "nmae_pct": 0.0}
    mae = sum(abs(p - o) for p, o in pairs) / n
    rmse = math.sqrt(sum((p - o) ** 2 for p, o in pairs) / n)
    bias = sum(p - o for p, o in pairs) / n
    return {
        "n": n,
        "mae": round(mae, 1),
        "rmse": round(rmse, 1),
        "bias": round(bias, 1),
        "nmae_pct": round(mae / peak * 100.0, 2) if peak > 0 else 0.0,
    }


def main() -> None:
    pv_city_hr, city_peak = load_pv()
    pv_dates = sorted({d for (_c, d, _h) in pv_city_hr})
    max_date = pv_dates[-1]
    fcst = load_forecasts(max_date)

    def pv_3h(city: str, vk: str) -> float | None:
        iso, hm = vk.split(" ")
        end_h = int(hm[:2])
        vals = [pv_city_hr.get((city, iso, h)) for h in (end_h - 2, end_h - 1, end_h)]
        return None if any(v is None for v in vals) else sum(vals) / 3.0

    def pv_prev_day_3h(city: str, vk: str) -> float | None:
        iso, hm = vk.split(" ")
        prev_iso = (dt.date.fromisoformat(iso) - dt.timedelta(days=1)).isoformat()
        return pv_3h(city, f"{prev_iso} {hm}")

    all_vks = sorted({vk for (_, _, vk) in fcst})
    samples_by_city: dict[str, list[dict]] = defaultdict(list)
    for vk in all_vks:
        iso, hm = vk.split(" ")
        end_h = int(hm[:2])
        for city in sorted(city_peak):
            y = pv_3h(city, vk)
            if y is None:
                continue
            ms = [fcst.get((m, city, vk)) for m in ("ECMWF", "GFS", "KIM")]
            if any(x is None for x in ms):
                continue
            e, g, k = ms
            lccs = [x[3] for x in ms if math.isfinite(x[3])]
            mccs = [x[4] for x in ms if math.isfinite(x[4])]
            hccs = [x[5] for x in ms if math.isfinite(x[5])]
            samples_by_city[city].append({
                "vk": vk, "date": iso, "y": y, "prev_y": pv_prev_day_3h(city, vk),
                "e": e[1], "g": g[1], "k": k[1],
                "ens": (e[1] + g[1] + k[1]) / 3.0,
                "t2m": (e[2] + g[2] + k[2]) / 3.0,
                "lcc": (sum(lccs) / len(lccs) if lccs else 0.0) / 100.0,
                "mcc": (sum(mccs) / len(mccs) if mccs else 0.0) / 100.0,
                "hcc": (sum(hccs) / len(hccs) if hccs else 0.0) / 100.0,
                "sin_alt": solar_sin_alt(iso, end_h, CITY_LAT.get(city, 36.0)),
            })

    valid_cities = [c for c in sorted(city_peak) if len(samples_by_city[c]) >= 120]
    sub_peak = sum(city_peak[c] for c in valid_cities)

    # Expanding-window walk-forward CV: 4 weekly/biweekly blocks across matched dates
    matched_dates = sorted({s["date"] for c in valid_cities for s in samples_by_city[c]})
    # Start evaluating after first 35% of dates (warm-up) in 5 expanding blocks
    n_dates = len(matched_dates)
    warmup = max(20, int(n_dates * 0.35))
    eval_dates = matched_dates[warmup:]
    blocks = [eval_dates[i:i + max(1, len(eval_dates) // 5)] for i in range(0, len(eval_dates), max(1, len(eval_dates) // 5))]

    models_def = {
        "persistence": None,
        "kim": lambda s: [s["k"]],
        "gfs": lambda s: [s["g"]],
        "ecmwf": lambda s: [s["e"]],
        "mean3": lambda s: [s["ens"]],
        "weighted3": lambda s: [s["e"], s["g"], s["k"]],
        "poa_temp": lambda s: [s["e"], s["g"], s["k"], s["ens"] * (s["t2m"] - 20.0) / 100.0, s["ens"] / s["sin_alt"] * 0.1],
        "proposed": features_of,
    }

    nat_actual: dict[str, float] = defaultdict(float)
    nat_pred: dict[str, dict[str, float]] = {m: defaultdict(float) for m in models_def}
    city_cnt: dict[str, int] = defaultdict(int)
    reg_pairs: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: defaultdict(list))

    for blk in blocks:
        if not blk:
            continue
        blk_set = set(blk)
        cut = blk[0]
        for city in valid_cities:
            tr = [s for s in samples_by_city[city] if s["date"] < cut]
            te = [s for s in samples_by_city[city] if s["date"] in blk_set]
            if len(tr) < 30 or not te:
                continue
            ws = {
                name: solve_ridge([fn(s) for s in tr], [s["y"] for s in tr], l2=50.0)
                for name, fn in models_def.items() if fn is not None
            }
            for s in te:
                vk = s["vk"]
                nat_actual[vk] += s["y"]
                city_cnt[vk] += 1
                if s["prev_y"] is not None:
                    nat_pred["persistence"][vk] += s["prev_y"]
                for name, fn in models_def.items():
                    if fn is None:
                        continue
                    p = max(0.0, dot(ws[name], fn(s)))
                    nat_pred[name][vk] += p
                    reg_pairs[name][city].append((p, s["y"]))

    eval_vks = sorted(vk for vk, cnt in city_cnt.items() if cnt == len(valid_cities))
    benchmarks = {}
    for name in models_def:
        pairs = [
            (nat_pred[name][vk], nat_actual[vk])
            for vk in eval_vks
            if name != "persistence" or nat_pred[name][vk] > 0
        ]
        benchmarks[name] = eval_metrics(pairs, sub_peak)

    # Fit final production weights on ALL available matched data per city
    final_models = {}
    for city in sorted(city_peak):
        rows = samples_by_city[city]
        if len(rows) >= 30:
            w = solve_ridge([features_of(s) for s in rows], [s["y"] for s in rows], l2=50.0)
            w_mean = solve_ridge([[s["ens"]] for s in rows], [s["y"] for s in rows], l2=50.0)
            final_models[city] = {
                "label": REGION_LABELS.get(city, city),
                "lat": CITY_LAT.get(city, 36.0),
                "peak_mw": city_peak[city],
                "weights": [round(x, 6) for x in w],
                "mean3_slope": round(w_mean[0], 6),
                "n_train": len(rows),
            }

    # Daily midday (12:00 & 15:00 avg) series for chart display
    daily_cmp = defaultdict(lambda: {"actual": [], "mean3": [], "proposed": [], "ecmwf": []})
    for vk in eval_vks:
        if vk.endswith(" 12:00") or vk.endswith(" 15:00"):
            d = vk[:10]
            daily_cmp[d]["actual"].append(nat_actual[vk])
            daily_cmp[d]["mean3"].append(nat_pred["mean3"][vk])
            daily_cmp[d]["proposed"].append(nat_pred["proposed"][vk])
            daily_cmp[d]["ecmwf"].append(nat_pred["ecmwf"][vk])

    series = [
        {
            "date": d,
            "actual_mw": round(sum(v["actual"]) / len(v["actual"]), 1),
            "mean3_mw": round(sum(v["mean3"]) / len(v["mean3"]), 1),
            "ecmwf_mw": round(sum(v["ecmwf"]) / len(v["ecmwf"]), 1),
            "proposed_mw": round(sum(v["proposed"]) / len(v["proposed"]), 1),
        }
        for d, v in sorted(daily_cmp.items())
    ]

    reg_summary = {}
    for c in sorted(valid_cities, key=lambda x: -city_peak[x]):
        m_base = eval_metrics(reg_pairs["mean3"][c], city_peak[c])
        m_prop = eval_metrics(reg_pairs["proposed"][c], city_peak[c])
        reg_summary[c] = {
            "label": REGION_LABELS.get(c, c),
            "peak_mw": city_peak[c],
            "mean3_mae": m_base["mae"],
            "proposed_mae": m_prop["mae"],
            "mean3_nmae_pct": m_base["nmae_pct"],
            "proposed_nmae_pct": m_prop["nmae_pct"],
            "improve_pct": round((m_prop["mae"] - m_base["mae"]) / m_base["mae"] * 100.0, 1) if m_base["mae"] else 0.0,
        }

    artifact = {
        "version": 1,
        "trained_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_range": [pv_dates[0], pv_dates[-1]],
        "eval_range": [eval_dates[0], eval_dates[-1]],
        "eval_slots": len(eval_vks),
        "peak_mw": round(sub_peak, 1),
        "total_market_peak_mw": round(sum(city_peak.values()), 1),
        "benchmarks": benchmarks,
        "regions": reg_summary,
        "daily_eval_series": series,
        "models": final_models,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(artifact, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Walk-Forward CV ({eval_dates[0]} ~ {eval_dates[-1]}, n={len(eval_vks)} 3h slots, peak={sub_peak:.0f} MW):")
    for k, m in benchmarks.items():
        print(f"  {k:12s}: MAE={m['mae']:6.1f} MW ({m['nmae_pct']:5.2f}%p) | RMSE={m['rmse']:6.1f} MW | Bias={m['bias']:+6.1f} MW")
    print(f"Saved model & backtest to {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
