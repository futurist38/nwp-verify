"""Train & walk-forward backtest 1-hour regional market PV generation forecast (MW).

Interpolates 3-hour NWP solar radiation via clear-sky index (kt = dswrf / I_ext_3h)
to continuous 1-hour irradiance (07~19 KST), then trains per-region Ridge directly
against KPX 1-hour market PV actuals (08~18 KST).

Compares against (Walk-Forward CV, 1-hour resolution):
  1) Persistence (yesterday same-hour actual)
  2) Single NWP models (KIM, GFS, ECMWF)
  3) 3-model simple mean
  4) 3-model weighted mean
  5) + temperature & solar elevation (POA)
  6) Proposed model: + L/M/H cloud layers + AM/PM solar azimuth asymmetry

Outputs: models/pv_forecast.json (per-region 1-hour Ridge weights + verified backtest metrics)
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

CITY_LON = {
    "서울": 126.97, "인천": 126.70, "수원": 127.01, "원주": 127.95,
    "대전": 127.38, "전주": 127.15, "광주": 126.85, "대구": 128.60,
    "부산": 129.07, "제주": 126.53,
}


def extraterrestrial_irradiance(day: dt.date, lat_deg: float, lon_deg: float, start_hour: float, end_hour: float) -> float:
    doy = day.timetuple().tm_yday
    lat = math.radians(lat_deg)
    distance = 1 + 0.033 * math.cos(2 * math.pi * doy / 365)
    declination = 0.409 * math.sin(2 * math.pi * doy / 365 - 1.39)
    b = 2 * math.pi * (doy - 81) / 364
    seasonal_correction = 0.1645 * math.sin(2 * b) - 0.1255 * math.cos(b) - 0.025 * math.sin(b)
    solar_time = (lon_deg - 135) / 15 + seasonal_correction
    sunset = math.acos(max(-1.0, min(1.0, -math.tan(lat) * math.tan(declination))))
    start = max(-sunset, math.pi / 12 * (start_hour + solar_time - 12))
    end = min(sunset, math.pi / 12 * (end_hour + solar_time - 12))
    if start >= end:
        return 0.0
    energy = (720 / math.pi) * 0.0820 * distance * (
        (end - start) * math.sin(lat) * math.sin(declination)
        + math.cos(lat) * math.cos(declination) * (math.sin(end) - math.sin(start))
    )
    return energy * 1e6 / (3600 * (end_hour - start_hour))


def solar_sin_alt_1h(iso_date: str, hour: int, lat_deg: float) -> float:
    doy = dt.datetime.strptime(iso_date, "%Y-%m-%d").timetuple().tm_yday
    hr_mid = hour - 0.5
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    ha = math.radians(15.0 * (hr_mid - 12.5))
    lat_r = math.radians(lat_deg)
    val = math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha)
    return max(0.28, val)


def solar_ha_sin_1h(hour: int) -> float:
    return math.sin(math.radians(15.0 * ((hour - 0.5) - 12.5)))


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
        ens * s["ha_sin"],
    ]


def solve_ridge(X: list[list[float]], y: list[float], l2: float = 150.0) -> list[float]:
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
                if vk[:10] > max_date:
                    continue
                hm = vk[11:16]
                if hm not in ("09:00", "12:00", "15:00", "18:00", "21:00"):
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
                key = (m, r["city"].strip(), vk[:10], int(hm[:2]))
                prev = fcst.get(key)
                if prev is None or abs(step - 24) < abs(prev[0] - 24):
                    fcst[key] = (step, dswrf, t2m, lcc, mcc, hcc)
    return fcst


def _interp_opt(a: float, b: float, f: float) -> float:
    fa, fb = math.isfinite(a), math.isfinite(b)
    if fa and fb:
        return a * (1.0 - f) + b * f
    return a if fa else (b if fb else math.nan)


def build_hourly_nwp(fcst: dict, city: str, iso: str) -> dict[tuple[str, int], tuple[float, float, float, float, float]] | None:
    """Interpolate 3h clear-sky index kt across 09..21 KST blocks to hourly 07..19 KST."""
    day = dt.date.fromisoformat(iso)
    lat, lon = CITY_LAT[city], CITY_LON[city]
    out: dict[tuple[str, int], tuple[float, float, float, float, float]] = {}
    for m in ("ECMWF", "GFS", "KIM"):
        pts = []
        for end_h in (9, 12, 15, 18, 21):
            row = fcst.get((m, city, iso, end_h))
            if row is None:
                continue
            ext3 = extraterrestrial_irradiance(day, lat, lon, end_h - 3, end_h)
            if ext3 > 20.0:
                kt = min(1.05, max(0.0, row[1] / ext3))
                pts.append((end_h - 1.5, kt, row[2], row[3], row[4], row[5]))
        if len(pts) < 2:
            return None
        for h in range(7, 20):
            ext1 = extraterrestrial_irradiance(day, lat, lon, h - 1, h)
            if ext1 <= 0.0:
                out[(m, h)] = (0.0, pts[0][2], math.nan, math.nan, math.nan)
                continue
            x = h - 0.5
            if x <= pts[0][0]:
                _, kt, t2, lc, mc, hc = pts[0]
            elif x >= pts[-1][0]:
                _, kt, t2, lc, mc, hc = pts[-1]
            else:
                kt = t2 = lc = mc = hc = 0.0
                for i in range(len(pts) - 1):
                    if pts[i][0] <= x <= pts[i + 1][0]:
                        f = (x - pts[i][0]) / (pts[i + 1][0] - pts[i][0])
                        kt = pts[i][1] * (1.0 - f) + pts[i + 1][1] * f
                        t2 = pts[i][2] * (1.0 - f) + pts[i + 1][2] * f
                        lc = _interp_opt(pts[i][3], pts[i + 1][3], f)
                        mc = _interp_opt(pts[i][4], pts[i + 1][4], f)
                        hc = _interp_opt(pts[i][5], pts[i + 1][5], f)
                        break
            out[(m, h)] = (kt * ext1, t2, lc, mc, hc)
    return out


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
    all_pv_dates = sorted({d for (_, d, _) in pv_city_hr})
    max_date = all_pv_dates[-1]
    fcst = load_forecasts(max_date)

    all_dates = sorted({d for (_, _, d, _) in fcst})
    samples_by_city: dict[str, list[dict]] = defaultdict(list)
    for iso in all_dates:
        prev_iso = (dt.date.fromisoformat(iso) - dt.timedelta(days=1)).isoformat()
        for city in sorted(city_peak):
            hn = build_hourly_nwp(fcst, city, iso)
            if not hn:
                continue
            for h in range(8, 19):
                y = pv_city_hr.get((city, iso, h))
                if y is None:
                    continue
                e, g, k = hn[("ECMWF", h)], hn[("GFS", h)], hn[("KIM", h)]
                ens = (e[0] + g[0] + k[0]) / 3.0
                t2m = (e[1] + g[1] + k[1]) / 3.0
                lccs = [r[2] for r in (e, g, k) if math.isfinite(r[2])]
                mccs = [r[3] for r in (e, g, k) if math.isfinite(r[3])]
                hccs = [r[4] for r in (e, g, k) if math.isfinite(r[4])]
                samples_by_city[city].append({
                    "vk": f"{iso} {h:02d}:00",
                    "date": iso,
                    "h": h,
                    "y": y,
                    "prev_y": pv_city_hr.get((city, prev_iso, h)),
                    "e": e[0], "g": g[0], "k": k[0], "ens": ens,
                    "t2m": t2m,
                    "lcc": (sum(lccs) / len(lccs) if lccs else 0.0) / 100.0,
                    "mcc": (sum(mccs) / len(mccs) if mccs else 0.0) / 100.0,
                    "hcc": (sum(hccs) / len(hccs) if hccs else 0.0) / 100.0,
                    "sin_alt": solar_sin_alt_1h(iso, h, CITY_LAT.get(city, 36.0)),
                    "ha_sin": solar_ha_sin_1h(h),
                })

    eval_start = "2026-09-28"
    eval_cities = [
        c for c, rows in sorted(samples_by_city.items())
        if sum(1 for r in rows if r["date"] < eval_start) >= 200
        and sum(1 for r in rows if r["date"] >= eval_start) >= 200
    ]
    eval_dates = sorted({r["date"] for c in eval_cities for r in samples_by_city[c] if r["date"] >= eval_start})
    block_size = max(7, len(eval_dates) // 5)
    blocks = [eval_dates[i:i + block_size] for i in range(0, len(eval_dates), block_size)]

    methods = ("persistence", "kim", "gfs", "ecmwf", "mean3", "weighted3", "poa_temp", "proposed")
    nat_pred: dict[str, dict[str, float]] = {m: defaultdict(float) for m in methods}
    nat_obs: dict[str, float] = defaultdict(float)
    nat_cnt: dict[str, int] = defaultdict(int)
    reg_pairs: dict[str, dict[str, list[tuple[float, float]]]] = {
        c: {"mean3": [], "proposed": []} for c in eval_cities
    }

    for blk in blocks:
        b_start = blk[0]
        b_set = set(blk)
        for city in eval_cities:
            tr = [s for s in samples_by_city[city] if s["date"] < b_start and s["ens"] > 0]
            te = [s for s in samples_by_city[city] if s["date"] in b_set]
            if not tr or not te:
                continue
            y_tr = [s["y"] for s in tr]
            w_k = solve_ridge([[s["k"]] for s in tr], y_tr, l2=150.0)
            w_g = solve_ridge([[s["g"]] for s in tr], y_tr, l2=150.0)
            w_e = solve_ridge([[s["e"]] for s in tr], y_tr, l2=150.0)
            w_m3 = solve_ridge([[s["ens"]] for s in tr], y_tr, l2=150.0)
            w_w3 = solve_ridge([[s["e"], s["g"], s["k"]] for s in tr], y_tr, l2=150.0)
            w_pt = solve_ridge([features_of(s)[:5] for s in tr], y_tr, l2=150.0)
            w_full = solve_ridge([features_of(s) for s in tr], y_tr, l2=150.0)
            cap = city_peak[city] * 1.15
            clamp = lambda v: max(0.0, min(cap, v))

            for s in te:
                vk = s["vk"]
                nat_obs[vk] += s["y"]
                nat_cnt[vk] += 1
                f = features_of(s)
                preds = {
                    "persistence": s["prev_y"] if s["prev_y"] is not None else s["y"],
                    "kim": clamp(dot(w_k, [s["k"]])),
                    "gfs": clamp(dot(w_g, [s["g"]])),
                    "ecmwf": clamp(dot(w_e, [s["e"]])),
                    "mean3": clamp(dot(w_m3, [s["ens"]])),
                    "weighted3": clamp(dot(w_w3, f[:3])),
                    "poa_temp": clamp(dot(w_pt, f[:5])),
                    "proposed": clamp(dot(w_full, f)),
                }
                for m, pv_val in preds.items():
                    nat_pred[m][vk] += pv_val
                reg_pairs[city]["mean3"].append((preds["mean3"], s["y"]))
                reg_pairs[city]["proposed"].append((preds["proposed"], s["y"]))

    valid_vks = sorted(vk for vk, cnt in nat_cnt.items() if cnt == len(eval_cities))
    eval_peak_mw = round(sum(city_peak[c] for c in eval_cities), 1)
    benchmarks = {
        m: eval_metrics([(nat_pred[m][vk], nat_obs[vk]) for vk in valid_vks], eval_peak_mw)
        for m in methods
    }

    regions_out = {}
    for city in sorted(eval_cities, key=lambda c: -city_peak[c]):
        m3 = eval_metrics(reg_pairs[city]["mean3"], city_peak[city])
        pr = eval_metrics(reg_pairs[city]["proposed"], city_peak[city])
        imp = round((pr["mae"] - m3["mae"]) / m3["mae"] * 100.0, 1) if m3["mae"] > 0 else 0.0
        regions_out[city] = {
            "label": REGION_LABELS.get(city, city),
            "peak_mw": city_peak[city],
            "mean3_mae": m3["mae"],
            "proposed_mae": pr["mae"],
            "mean3_nmae_pct": m3["nmae_pct"],
            "proposed_nmae_pct": pr["nmae_pct"],
            "improve_pct": imp,
        }

    # Daily 13:00 KST (noon peak) evaluation series
    daily_eval = []
    for vk in valid_vks:
        if not vk.endswith(" 13:00"):
            continue
        daily_eval.append({
            "date": vk[:10],
            "actual_mw": round(nat_obs[vk], 1),
            "mean3_mw": round(nat_pred["mean3"][vk], 1),
            "ecmwf_mw": round(nat_pred["ecmwf"][vk], 1),
            "proposed_mw": round(nat_pred["proposed"][vk], 1),
        })

    # Train final production weights on ALL available 1-hour data (including 원주)
    final_models = {}
    for city, rows in sorted(samples_by_city.items()):
        tr = [s for s in rows if s["ens"] > 0]
        if len(tr) < 50:
            continue
        y_tr = [s["y"] for s in tr]
        w_full = solve_ridge([features_of(s) for s in tr], y_tr, l2=150.0)
        w_m3 = solve_ridge([[s["ens"]] for s in tr], y_tr, l2=150.0)
        final_models[city] = {
            "label": REGION_LABELS.get(city, city),
            "lat": CITY_LAT.get(city, 36.0),
            "lon": CITY_LON.get(city, 127.5),
            "peak_mw": city_peak[city],
            "weights": [round(v, 6) for v in w_full],
            "mean3_slope": round(w_m3[0], 6),
            "n_train": len(tr),
        }

    payload = {
        "version": 2,
        "resolution": "1h",
        "trained_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_range": [all_pv_dates[0], max_date],
        "eval_range": [eval_dates[0], eval_dates[-1]],
        "eval_slots": len(valid_vks),
        "peak_mw": eval_peak_mw,
        "total_market_peak_mw": round(sum(city_peak.values()), 1),
        "benchmarks": benchmarks,
        "regions": regions_out,
        "daily_eval_series": daily_eval,
        "models": final_models,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"1-Hour Walk-Forward CV ({eval_dates[0]} ~ {eval_dates[-1]}, n={len(valid_vks)} hourly slots, peak={eval_peak_mw:.0f} MW):")
    for m in methods:
        b = benchmarks[m]
        print(f"  {m:12s}: MAE={b['mae']:6.1f} MW ({b['nmae_pct']:5.2f}%p) | RMSE={b['rmse']:6.1f} MW | Bias={b['bias']:+6.1f} MW")
    print(f"Saved 1-hour model & backtest to {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
