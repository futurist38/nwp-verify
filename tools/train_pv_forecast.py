"""Train & walk-forward backtest direct Capacity-Factor (CF %) 1-hour PV models (v5).

Locks directly onto KPX official hourly PPABTM (KEPCO PPA + BTM) & Market dataset:
  verification/ppabtm/kpx_hourly_2026.csv (2026-08-01 to 2026-12-28, 150 days incl. winter)

ZERO ratio multiplication between market and PPABTM:
  Each target ('ppabtm', 'total', 'market') independently predicts dimensionless
  Capacity Factor CF in [0, 1] (0-100%), which is multiplied by latest installed
  capacity (MW) at inference time:  MW = CF * capacity_mw.

Outputs: models/pv_forecast.json
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import subprocess
import tarfile
import tempfile
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERIF = ROOT / "verification"
KPX_CSV = VERIF / "ppabtm" / "kpx_hourly_2026.csv"
OUT_PATH = ROOT / "models" / "pv_forecast.json"

# 2026 reference nominal installed capacity (MW) — editable at runtime without retraining
DEFAULT_CAPACITY_MW = {
    "ppabtm": 26000.0,
    "total": 36500.0,
    "market": 10500.0,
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

CITY_SHARE = {
    "광주": 0.310, "대전": 0.217, "대구": 0.109, "전주": 0.096,
    "부산": 0.095, "원주": 0.070, "수원": 0.051, "제주": 0.044,
    "인천": 0.006, "서울": 0.002,
}

REGION_LABELS = {
    "광주": "전남·광주", "대전": "충청권", "대구": "대구·경북",
    "전주": "전북", "부산": "부울경", "수원": "경기",
    "제주": "제주", "원주": "강원", "인천": "인천", "서울": "서울",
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


def solar_sin_alt_1h(day: dt.date, hour: int, lat_deg: float) -> float:
    doy = day.timetuple().tm_yday
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    ha = math.radians(15.0 * ((hour - 0.5) - 12.5))
    lat_r = math.radians(lat_deg)
    return max(0.28, math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha))


def solve_ridge(X: list[list[float]], y: list[float], l2: float = 0.5) -> list[float]:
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


def _interp_opt(a: float, b: float, f: float) -> float:
    fa, fb = math.isfinite(a), math.isfinite(b)
    if fa and fb:
        return a * (1.0 - f) + b * f
    return a if fa else (b if fb else math.nan)


def load_kpx_hourly(csv_path: Path) -> dict[tuple[str, int], dict[str, float]]:
    out: dict[tuple[str, int], dict[str, float]] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            iso = r["date"].strip()
            h = int(r["hour"])
            out[(iso, h)] = {
                "market": float(r["market_mw"]),
                "ppa": float(r["ppa_mw"]),
                "btm": float(r["btm_mw"]),
                "ppabtm": float(r["ppabtm_mw"]),
                "total": float(r["total_pv_mw"]),
            }
    return out


def _prepare_fresh_verif_dir() -> tuple[Path, tempfile.TemporaryDirectory | None]:
    try:
        tmp = tempfile.TemporaryDirectory(prefix="pv-train-verif-")
        tar_p = Path(tmp.name) / "v.tar"
        res = subprocess.run(
            ["git", "archive", "--format=tar", "-o", str(tar_p), "origin/main", "verification/forecast", "verification/kmafcst"],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
        )
        if res.returncode == 0 and tar_p.is_file():
            with tarfile.open(tar_p) as tf:
                tf.extractall(Path(tmp.name), filter="data")
            return Path(tmp.name) / "verification", tmp
        tmp.cleanup()
    except Exception:
        pass
    return VERIF, None


def load_forecasts(verif_p: Path, max_date: str) -> dict:
    fcst = {}
    for path in sorted((verif_p / "forecast").glob("2026-*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as f:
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


def load_kma_sky(verif_p: Path, max_ymd: str) -> dict[tuple[str, str, int], tuple[float, float, float]]:
    """Load KMA 1-hour short-term forecast (TMP, SKY_norm, POP_norm)."""
    kma_sky: dict[tuple[str, str, int], tuple[float, float, float]] = {}
    for p in sorted((verif_p / "kmafcst").glob("2026*.json")):
        d_stem = p.stem
        if d_stem > max_ymd:
            continue
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(doc, dict) or not doc:
            continue
        iss = doc[sorted(doc.keys())[-1]]
        if not isinstance(iss, dict):
            continue
        for city in CITY_LAT:
            tmp_m = iss.get(city) or {}
            sky_m = iss.get(f"{city}#SKY") or {}
            pop_m = iss.get(f"{city}#POP") or {}
            for ymdh, sv in sky_m.items():
                if len(ymdh) != 10:
                    continue
                iso = f"{ymdh[:4]}-{ymdh[4:6]}-{ymdh[6:8]}"
                hh = int(ymdh[8:10])
                if 7 <= hh <= 19 and (d_stem < ymdh[:8] or (city, iso, hh) not in kma_sky):
                    try:
                        tv = tmp_m.get(ymdh)
                        t_val = float(tv) if tv is not None else math.nan
                        kma_sky[(city, iso, hh)] = (t_val, (float(sv) - 1.0) / 3.0, float(pop_m.get(ymdh, 0.0) or 0.0) / 100.0)
                    except (TypeError, ValueError):
                        continue
    return kma_sky


def build_hourly_nwp(fcst: dict, city: str, iso: str) -> dict[tuple[str, int], tuple[float, float, float, float, float]] | None:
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


def eval_metrics(pairs: list[tuple[float, float]], denom: float) -> dict:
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
        "nmae_pct": round(mae / denom * 100.0, 2) if denom > 0 else 0.0,
    }


def main() -> None:
    kpx = load_kpx_hourly(KPX_CSV)
    all_kpx_dates = sorted({d for (d, _h) in kpx})
    max_date = all_kpx_dates[-1]

    verif_p, tmp_guard = _prepare_fresh_verif_dir()
    try:
        fcst = load_forecasts(verif_p, max_date)
        kma_sky = load_kma_sky(verif_p, max_date.replace("-", ""))
    finally:
        if tmp_guard is not None:
            tmp_guard.cleanup()

    samples: list[dict] = []
    for iso in all_kpx_dates:
        day = dt.date.fromisoformat(iso)
        prev_iso = (day - dt.timedelta(days=1)).isoformat()
        city_hn = {c: build_hourly_nwp(fcst, c, iso) for c in CITY_SHARE}
        city_hn = {c: v for c, v in city_hn.items() if v}
        if sum(CITY_SHARE[c] for c in city_hn) < 0.70:
            continue

        for h in range(8, 19):
            obs = kpx.get((iso, h))
            if not obs:
                continue
            prev_obs = kpx.get((prev_iso, h))
            w_sum = 0.0
            e_s = g_s = k_s = t_s = l_s = m_s = hc_s = sa_s = ext_s = 0.0
            ks_s = kp_s = kw = 0.0
            belt: dict[str, list[tuple[float, float]]] = defaultdict(list)

            for c, hn in city_hn.items():
                sh = CITY_SHARE[c]
                e, g, k = hn[("ECMWF", h)], hn[("GFS", h)], hn[("KIM", h)]
                ens = (e[0] + g[0] + k[0]) / 3.0
                t_vals = [e[1], g[1], k[1]]
                if (c, iso, h) in kma_sky:
                    ktmp, ks, kp = kma_sky[(c, iso, h)]
                    if math.isfinite(ktmp):
                        t_vals.append(ktmp)
                    ks_s += sh * ks
                    kp_s += sh * kp
                    kw += sh
                t2m = sum(t_vals) / len(t_vals)
                sa = solar_sin_alt_1h(day, h, CITY_LAT[c])
                ext1 = extraterrestrial_irradiance(day, CITY_LAT[c], CITY_LON[c], h - 1, h)
                w_sum += sh
                e_s += sh * e[0]
                g_s += sh * g[0]
                k_s += sh * k[0]
                t_s += sh * t2m
                sa_s += sh * sa
                ext_s += sh * ext1
                lccs = [r[2] for r in (e, g, k) if math.isfinite(r[2])]
                mccs = [r[3] for r in (e, g, k) if math.isfinite(r[3])]
                hccs = [r[4] for r in (e, g, k) if math.isfinite(r[4])]
                l_s += sh * ((sum(lccs) / len(lccs) if lccs else 0.0) / 100.0)
                m_s += sh * ((sum(mccs) / len(mccs) if mccs else 0.0) / 100.0)
                hc_s += sh * ((sum(hccs) / len(hccs) if hccs else 0.0) / 100.0)
                if c in ("광주", "전주"):
                    belt["honam"].append((sh, ens))
                elif c == "대전":
                    belt["cc"].append((sh, ens))
                elif c in ("대구", "부산"):
                    belt["yn"].append((sh, ens))

            e_v, g_v, k_v = e_s / w_sum, g_s / w_sum, k_s / w_sum
            ens = (e_v + g_v + k_v) / 3.0
            if ens < 10.0:
                continue
            t2m = t_s / w_sum
            sa = sa_s / w_sum
            ext_v = max(20.0, ext_s / w_sum)
            kt_clr = min(1.0, max(0.0, ens / (ext_v * 0.78)))
            lcc, mcc, hcc = l_s / w_sum, m_s / w_sum, hc_s / w_sum
            has_k = 1.0 if kw >= 0.4 else 0.0
            ks = (ks_s / kw) if kw > 0 else 0.0
            kp = (kp_s / kw) if kw > 0 else 0.0
            ha_sin = math.sin(math.radians(15.0 * ((h - 0.5) - 12.5)))

            def _bv(name: str) -> float:
                pts = belt.get(name)
                if not pts:
                    return ens
                sw = sum(w for w, _ in pts)
                return sum(w * v for w, v in pts) / sw if sw > 0 else ens

            e1, g1, k1, en1 = e_v / 1000.0, g_v / 1000.0, k_v / 1000.0, ens / 1000.0
            clear_beam = en1 * (kt_clr ** 2) * max(0.0, 1.0 / sa - 1.0) * 0.5
            samples.append({
                "vk": f"{iso} {h:02d}:00",
                "date": iso,
                "month": iso[:7],
                "h": h,
                "y": obs,
                "prev_y": prev_obs,
                "e1": e1, "g1": g1, "k1": k1, "en1": en1,
                "x_w3": [e1, g1, k1],
                "x_pt": [e1, g1, k1, en1 * (t2m - 20.0) / 30.0, en1 / sa * 0.25],
                "x_full": [
                    e1, g1, k1,
                    en1 * (t2m - 20.0) / 30.0,
                    en1 / sa * 0.25,
                    (_bv("honam") - ens) / 1000.0,
                    (_bv("cc") - ens) / 1000.0,
                    (_bv("yn") - ens) / 1000.0,
                    en1 * lcc, en1 * mcc, en1 * hcc,
                    en1 * ha_sin,
                    en1 * ks * has_k, en1 * kp * has_k,
                    clear_beam,
                ],
            })

    peaks = {}
    for tgt in ("ppabtm", "total", "market"):
        vals = sorted(s["y"][tgt] for s in samples if 11 <= s["h"] <= 14)
        peaks[tgt] = round(vals[int(len(vals) * 0.98)], 1)

    # Walk-Forward CV: 2026-10-01 to 2026-12-28 (Oct + Nov + Dec winter)
    eval_start = "2026-10-01"
    eval_dates = sorted({s["date"] for s in samples if s["date"] >= eval_start})
    block_size = max(10, len(eval_dates) // 6)
    blocks = [eval_dates[i:i + block_size] for i in range(0, len(eval_dates), block_size)]

    methods = ("persistence", "kim", "gfs", "ecmwf", "mean3", "weighted3", "poa_temp", "proposed")
    eval_pairs: dict[str, dict[str, list[tuple[float, float]]]] = {
        tgt: {m: [] for m in methods} for tgt in ("ppabtm", "total", "market")
    }
    monthly_pairs: dict[str, dict[str, list[tuple[float, float]]]] = defaultdict(lambda: {"mean3": [], "proposed": []})
    daily_eval: list[dict] = []

    for blk in blocks:
        b_start = blk[0]
        b_set = set(blk)
        tr = [s for s in samples if s["date"] < b_start]
        te = [s for s in samples if s["date"] in b_set]
        if len(tr) < 150 or not te:
            continue

        fitted = {}
        for tgt in ("ppabtm", "total", "market"):
            cap = DEFAULT_CAPACITY_MW[tgt]
            y_cf = [s["y"][tgt] / cap for s in tr]
            fitted[tgt] = {
                "wk": solve_ridge([[s["k1"]] for s in tr], y_cf, l2=0.5),
                "wg": solve_ridge([[s["g1"]] for s in tr], y_cf, l2=0.5),
                "we": solve_ridge([[s["e1"]] for s in tr], y_cf, l2=0.5),
                "wm3": solve_ridge([[s["en1"]] for s in tr], y_cf, l2=0.5),
                "ww3": solve_ridge([s["x_w3"] for s in tr], y_cf, l2=0.5),
                "wpt": solve_ridge([s["x_pt"] for s in tr], y_cf, l2=0.5),
                "wfull": solve_ridge([s["x_full"] for s in tr], y_cf, l2=0.5),
            }

        for s in te:
            for tgt in ("ppabtm", "total", "market"):
                cap = DEFAULT_CAPACITY_MW[tgt]
                ft = fitted[tgt]
                obs_v = s["y"][tgt]
                prev_v = s["prev_y"][tgt] if s["prev_y"] else obs_v
                to_mw = lambda cf: max(0.0, min(1.0, cf)) * cap
                preds = {
                    "persistence": prev_v,
                    "kim": to_mw(dot(ft["wk"], [s["k1"]])),
                    "gfs": to_mw(dot(ft["wg"], [s["g1"]])),
                    "ecmwf": to_mw(dot(ft["we"], [s["e1"]])),
                    "mean3": to_mw(dot(ft["wm3"], [s["en1"]])),
                    "weighted3": to_mw(dot(ft["ww3"], s["x_w3"])),
                    "poa_temp": to_mw(dot(ft["wpt"], s["x_pt"])),
                    "proposed": to_mw(dot(ft["wfull"], s["x_full"])),
                }
                for m, pv_val in preds.items():
                    eval_pairs[tgt][m].append((pv_val, obs_v))
                if tgt == "ppabtm":
                    monthly_pairs[s["month"]]["mean3"].append((preds["mean3"], obs_v))
                    monthly_pairs[s["month"]]["proposed"].append((preds["proposed"], obs_v))
                    if s["h"] == 13:
                        daily_eval.append({
                            "date": s["date"],
                            "actual_mw": round(obs_v, 1),
                            "mean3_mw": round(preds["mean3"], 1),
                            "ecmwf_mw": round(preds["ecmwf"], 1),
                            "proposed_mw": round(preds["proposed"], 1),
                        })

    # KPX standard nMAE = MAE / installed capacity (also store peak-normalized for transparency)
    benchmarks_by_target = {
        tgt: {m: eval_metrics(eval_pairs[tgt][m], DEFAULT_CAPACITY_MW[tgt]) for m in methods}
        for tgt in ("ppabtm", "total", "market")
    }

    monthly_out = {}
    for ym in sorted(monthly_pairs):
        m3 = eval_metrics(monthly_pairs[ym]["mean3"], DEFAULT_CAPACITY_MW["ppabtm"])
        pr = eval_metrics(monthly_pairs[ym]["proposed"], DEFAULT_CAPACITY_MW["ppabtm"])
        imp = round((pr["mae"] - m3["mae"]) / m3["mae"] * 100.0, 1) if m3["mae"] > 0 else 0.0
        monthly_out[ym] = {
            "label": f"{int(ym[5:7])}월",
            "n": pr["n"],
            "mean3_mae": m3["mae"],
            "proposed_mae": pr["mae"],
            "mean3_nmae_pct": m3["nmae_pct"],
            "proposed_nmae_pct": pr["nmae_pct"],
            "improve_pct": imp,
        }

    # Final production CF models trained on ALL 150 days (Aug-Dec 28)
    target_models = {}
    for tgt in ("ppabtm", "total", "market"):
        cap = DEFAULT_CAPACITY_MW[tgt]
        y_cf = [s["y"][tgt] / cap for s in samples]
        w_full = solve_ridge([s["x_full"] for s in samples], y_cf, l2=0.5)
        w_m3 = solve_ridge([[s["en1"]] for s in samples], y_cf, l2=0.5)
        target_models[tgt] = {
            "capacity_mw": cap,
            "peak_mw": peaks[tgt],
            "weights": [round(v, 6) for v in w_full],
            "mean3_slope": round(w_m3[0], 6),
            "n_train": len(samples),
        }

    payload = {
        "version": 5,
        "architecture": "direct_cf_1h_kpx_ppabtm",
        "resolution": "1h",
        "trained_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_source": "kpx_suncontrol_hourly",
        "data_range": [all_kpx_dates[0], max_date],
        "eval_range": [eval_dates[0], eval_dates[-1]],
        "eval_slots": len(eval_pairs["ppabtm"]["proposed"]),
        "capacities_mw": DEFAULT_CAPACITY_MW,
        "peaks": peaks,
        "peak_mw": peaks["ppabtm"],
        "benchmarks": benchmarks_by_target["ppabtm"],
        "benchmarks_by_target": benchmarks_by_target,
        "monthly": monthly_out,
        "daily_eval_series": daily_eval,
        "target_models": target_models,
        "city_geo": {c: {"label": REGION_LABELS[c], "lat": CITY_LAT[c], "lon": CITY_LON[c], "share": CITY_SHARE[c]} for c in CITY_SHARE},
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Direct CF 1h Walk-Forward CV — PPABTM ({eval_dates[0]} to {eval_dates[-1]}, n={payload['eval_slots']}h, Cap={DEFAULT_CAPACITY_MW['ppabtm']:,.0f} MW):")
    for m in methods:
        b = benchmarks_by_target["ppabtm"][m]
        print(f"  {m:12s}: MAE={b['mae']:7.1f} MW ({b['nmae_pct']:5.2f}%p of Cap) | RMSE={b['rmse']:7.1f} MW | Bias={b['bias']:+7.1f} MW")
    print("\nMonthly PPABTM breakdown:")
    for ym, mv in monthly_out.items():
        print(f"  {ym} (n={mv['n']:3d}h): mean3={mv['mean3_nmae_pct']:5.2f}%p ({mv['mean3_mae']:6.0f} MW) -> proposed={mv['proposed_nmae_pct']:5.2f}%p ({mv['proposed_mae']:6.0f} MW) [{mv['improve_pct']:+.1f}%]")
    print(f"Saved v5 CF model to {OUT_PATH} ({OUT_PATH.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
