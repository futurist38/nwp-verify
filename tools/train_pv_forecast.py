"""PV v9 학습·검증: 다년치(Open-Meteo + PPABTM) + 실전 예보 아카이브 결합.

실행 (표준 라이브러리만 사용):
  python tools/train_pv_forecast.py \\
      --multiyear-csv  <local_ppabtm_2022_2026.csv>   # date,hour,actual_ppabtm_mw
      --openmeteo-dir  <openmeteo_2022_2026/>         # <도시>.json (ECMWF·GFS 1시간)

두 옵션을 생략하면 실전 아카이브만으로 학습한다. 원자료는 읽기만 하고 저장소에 복사하지 않는다.

구조
  0) 설비 증가 추세(분기점 6개월 구간선형 + 계절항)를 추정해 과거 실적을 학습 종료일 설비 기준으로 환산
  1) A단계: 다년치 IRLS(Huber→MAE) 선형 백본. Open-Meteo 1시간 일사는 3시간 평균으로 묶은 뒤
     energy_main 의 추론용 보간 연산자를 그대로 통과시킨다.
  2) B단계: D+0–D+3 실전 예보로 미세조정. A단계 계수를 사전값으로 두므로 두 헤드
     (weights_kma / weights_nokma)가 서로 크게 벌어지지 않는다.
  3) 잔차 트리: 깊이 3, 리프 중앙값
  4) 리드타임 축소(D+2·D+3): 시간별 청천 대비 이용률을 그날 평균으로 α 만큼 당긴다. 하루 발전량은
     그대로다. α 는 두 리드 공통이며, 평가 블록마다 그 이전 블록의 예측만으로 고른다. 1–3 단계는
     건드리지 않으므로 D+0·D+1 과 다년치 OOS 는 v8 과 같다.
     벨트항·트리 감쇠, 기후값 혼합, 이전 런 평균, 중기 육상예보(midland)로 D+3 KMA 결측을 메우는
     방법도 같은 틀에서 비교했으나 개선이 확인되지 않아 넣지 않았다 (2026-10–12).

검증은 블록 walk-forward. 발표시각 10 KST 에 실제로 받을 수 있었던 런만 쓰고, 학습 자료는 평가
블록 시작 4일 전까지로 끊어 D+3 예측이 미래 실적을 보지 않게 한다.

KPX nMAE = MAE / 설비용량. MW = CF × capacity_mw.
"""
from __future__ import annotations

import argparse
import bisect
from concurrent.futures import ProcessPoolExecutor
import csv
import datetime as dt
import json
import math
import multiprocessing
from operator import itemgetter, mul
import os
from pathlib import Path
import random
from statistics import median
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import energy_main as em  # noqa: E402

VERIF = ROOT / "verification"
KPX_CSV = VERIF / "ppabtm" / "kpx_hourly_2026.csv"
OUT_PATH = ROOT / "models" / "pv_forecast.json"
TARGETS = ("ppabtm", "total", "market")
DEFAULT_CAPACITY_MW = {"ppabtm": 30061.21, "total": 42547.06, "market": 12485.85}
METHODS = ("persistence", "kim", "gfs", "ecmwf", "mean3", "weighted3", "poa_temp", "proposed")

CITY_GEO = {
    c: {"label": label, "lat": lat, "lon": lon, "share": share}
    for c, label, lat, lon, share in (
        ("광주", "전남·광주", 35.17, 126.85, 0.310), ("대전", "충청권", 36.37, 127.38, 0.217),
        ("대구", "대구·경북", 35.88, 128.60, 0.109), ("전주", "전북", 35.82, 127.15, 0.096),
        ("부산", "부울경", 35.10, 129.07, 0.095), ("원주", "강원", 37.34, 127.95, 0.070),
        ("수원", "경기", 37.27, 127.01, 0.051), ("제주", "제주", 33.51, 126.53, 0.044),
        ("인천", "인천", 37.48, 126.70, 0.006), ("서울", "서울", 37.57, 126.97, 0.002),
    )
}

ISSUE_HOUR = 10  # KST
RUN_LATENCY_H = {"ECMWF": 8, "GFS": 5, "KIM": 6}
PURGE_DAYS = 4
EVAL_START = "2026-10-01"
N_BLOCKS = 7
TUNE_BLOCK = ("2026-09-17", "2026-09-30")  # 첫 평가 블록의 α 선택용. 성적 집계에는 넣지 않는다.
SHRINK_LEADS = (2, 3)
SHRINK_GRID = (0.0, 0.1, 0.15, 0.2, 0.25, 0.3, 0.35)
# 하이퍼파라미터 (다년치 2025-07–2026-07 OOS 에서 선택)
HUBER_DELTA = 0.01
RIDGE = 1e-3
PRIOR_STRENGTH = 0.3  # 2026-10-01–11-12 에서 선택
HALF_LIFE_DAYS = 365.0
N_TREES, TREE_DEPTH, MIN_LEAF, TREE_LR = 40, 3, 120, 0.15
KMA_IDX = [em.PV_FEATURES.index(n) for n in em.PV_KMA_FEATURES]

_dot = getattr(math, "sumprod", None) or (lambda a, b: sum(map(mul, a, b)))


# ── 자료 적재 ────────────────────────────────────────────────────────────
def load_kpx_hourly(path: Path) -> dict[tuple[str, int], dict[str, float]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return {
            (r["date"].strip(), int(r["hour"])): {
                "market": float(r["market_mw"]), "ppabtm": float(r["ppabtm_mw"]), "total": float(r["total_pv_mw"]),
            }
            for r in csv.DictReader(f)
        }


def load_multiyear(csv_path: Path, om_dir: Path) -> list[dict]:
    """다년치 샘플. ECMWF 가 있는 날(2024-03 이후)만 쓴다."""
    actual: dict[tuple[str, int], float] = {}
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["actual_ppabtm_mw"].strip():
                actual[(r["date"], int(r["hour"]))] = float(r["actual_ppabtm_mw"])
    slots: dict[str, dict[tuple[str, str, int], tuple[float, ...]]] = {"ECMWF": {}, "GFS": {}}
    nan = math.nan
    for city in CITY_GEO:
        hourly = json.loads((om_dir / f"{city}.json").read_text(encoding="utf-8"))["hourly"]
        times = hourly["time"]
        for model, suffix in (("ECMWF", "ecmwf_ifs025"), ("GFS", "gfs_seamless")):
            sw, t2, lc, mc, hc = (hourly[f"{v}_{suffix}"] for v in (
                "shortwave_radiation", "temperature_2m", "cloud_cover_low", "cloud_cover_mid", "cloud_cover_high"))
            for i, t in enumerate(times):
                end_h = int(t[11:13])
                if end_h not in em.PV_END_HOURS or None in sw[i - 2:i + 1] or t2[i] is None:
                    continue
                cloud = [nan if c[i] is None else float(c[i]) for c in (lc, mc, hc)]
                # 실전 아카이브와 맞춘다: 층운량은 GFS/KIM, 전운량은 ECMWF 에서만 온다.
                if model == "ECMWF":
                    tcc = 100.0 * (1.0 - math.prod(1.0 - c / 100.0 for c in cloud))
                    row = (sum(sw[i - 2:i + 1]) / 3.0, float(t2[i]), nan, nan, nan, tcc, nan)
                else:
                    row = (sum(sw[i - 2:i + 1]) / 3.0, float(t2[i]), *cloud, nan, nan)
                slots[model][(city, t[:10], end_h)] = row
    out = []
    for iso in sorted({d for d, _h in actual}):
        if ("광주", iso, 12) not in slots["ECMWF"]:
            continue
        day = dt.date.fromisoformat(iso)
        hours = em._pv_day_hours(slots, CITY_GEO, day)
        for h in range(7, 20):
            s = em._pv_hour_state(hours, CITY_GEO, day, h, {}, 0) if hours and (iso, h) in actual else None
            if s is not None:
                out.append({"date": iso, "h": h, "lead": 0, "s": s, "mw": {"ppabtm": actual[(iso, h)]}})
    return out


def prepare_verif_dir() -> tuple[Path, tempfile.TemporaryDirectory | None]:
    """origin/main 의 최신 예보·단기예보 아카이브. 실패하면 작업 트리를 쓴다."""
    tmp = tempfile.TemporaryDirectory(prefix="pv-train-verif-")
    tar_p = Path(tmp.name) / "v.tar"
    res = subprocess.run(
        ["git", "archive", "--format=tar", "-o", str(tar_p), "origin/main", "verification/forecast", "verification/kmafcst"],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if res.returncode == 0:
        with tarfile.open(tar_p) as tf:
            tf.extractall(tmp.name, filter="data")
        return Path(tmp.name) / "verification", tmp
    tmp.cleanup()
    return VERIF, None


def load_live_runs(verif_p: Path) -> dict[tuple[str, str, str, int], list[tuple[dt.datetime, tuple[float, ...]]]]:
    """(모델, 도시, 날짜, 끝시각) → [(런, 값)] 최신 런부터."""
    out: dict = {}
    for path in sorted((verif_p / "forecast").glob("2026-*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["model"] not in em.PV_MODELS or r["city"] not in CITY_GEO or r.get("win_h") not in ("3", "3.0"):
                    continue
                end_h = int(r["valid_kst"][11:13])
                vals = em._pv_slot_row(r) if end_h in em.PV_END_HOURS else None
                if vals is not None:
                    run = dt.datetime.fromisoformat(r["run_utc"])
                    out.setdefault((r["model"], r["city"], r["valid_kst"][:10], end_h), []).append((run, vals))
    for rows in out.values():
        rows.sort(key=lambda x: x[0], reverse=True)
    return out


def slots_as_of(runs: dict, iso: str, asof: dt.datetime) -> dict:
    slots: dict[str, dict] = {}
    for m in em.PV_MODELS:
        limit = asof - dt.timedelta(hours=9 + RUN_LATENCY_H[m])
        for city in CITY_GEO:
            for end_h in em.PV_END_HOURS:
                vals = next((v for run, v in runs.get((m, city, iso, end_h), ()) if run <= limit), None)
                if vals is not None:
                    slots.setdefault(m, {})[(city, iso, end_h)] = vals
    return slots


def load_live(verif_p: Path, kpx: dict, issue_hour: int = ISSUE_HOUR) -> list[dict]:
    """발표일 issue_hour KST 시점에 가용했던 런만으로 만든 D+0–D+3 샘플."""
    runs = load_live_runs(verif_p)
    dates = sorted({d for d, _h in kpx})
    out = []
    for offset in range((dt.date.fromisoformat(dates[-1]) - dt.date.fromisoformat(dates[0])).days + 4):
        issue = dt.date.fromisoformat(dates[0]) + dt.timedelta(days=offset - 3)
        asof = dt.datetime.combine(issue, dt.time(issue_hour))
        _label, kma = em._pv_load_latest_kma_sky(verif_p, issue, set(CITY_GEO), asof)
        for lead in range(4):
            day = issue + dt.timedelta(days=lead)
            iso = day.isoformat()
            hours = em._pv_day_hours(slots_as_of(runs, iso, asof), CITY_GEO, day)
            for h in range(7, 20):
                s = em._pv_hour_state(hours, CITY_GEO, day, h, kma, lead) if hours and (iso, h) in kpx else None
                if s is not None:
                    prev = kpx.get(((issue - dt.timedelta(days=1)).isoformat(), h))
                    out.append({"date": iso, "h": h, "lead": lead, "s": s, "mw": kpx[(iso, h)], "prev": prev})
    return out


# ── 학습기 (pure Python) ─────────────────────────────────────────────────
def _solve(A: list[list[float]], b: list[float]) -> list[float]:
    """대칭 양정치 연립방정식 (피벗 가우스 소거)."""
    n = len(b)
    M = [row[:] + [bi] for row, bi in zip(A, b)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(M[r][i]))
        M[i], M[p] = M[p], M[i]
        for r in range(i + 1, n):
            f = M[r][i] / M[i][i]
            if f:
                M[r] = [x - f * y for x, y in zip(M[r], M[i])]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (M[i][n] - sum(M[i][j] * x[j] for j in range(i + 1, n))) / M[i][i]
    return x


def fit_irls(
    X: list[list[float]], y: list[float], weights: list[float] | None = None, *,
    prior: list[float] | None = None, strength: float = RIDGE, frozen: tuple[int, ...] | list[int] = (),
    delta: float = HUBER_DELTA, iters: int = 12,
) -> list[float]:
    """Huber 손실 IRLS. 페널티는 strength × 열 제곱합 × (w - prior)². frozen 열은 0 으로 고정."""
    d = len(X[0])
    use = [j for j in range(d) if j not in frozen]
    cols = {j: [row[j] for row in X] for j in use}
    use = [j for j in use if any(cols[j])]
    base = weights or [1.0] * len(y)
    prior = prior or [0.0] * d
    w = [0.0] * d
    irls = base
    for _ in range(iters):
        A, b = [[0.0] * len(use) for _ in use], []
        for a, i in enumerate(use):
            wc = list(map(mul, cols[i], irls))
            for c in range(a, len(use)):
                A[a][c] = A[c][a] = _dot(wc, cols[use[c]])
            b.append(_dot(wc, y))
        for a, i in enumerate(use):
            pen = strength * A[a][a] + 1e-9
            A[a][a] += pen
            b[a] += pen * prior[i]
        new = _solve(A, b)
        moved = max(abs(v - w[j]) for v, j in zip(new, use))
        for v, j in zip(new, use):
            w[j] = v
        if moved < 1e-5:
            break
        pred = [0.0] * len(y)
        for j in use:
            wj = w[j]
            pred = [p + wj * x for p, x in zip(pred, cols[j])]
        irls = [bw / max(delta, abs(yi - p)) * delta for bw, yi, p in zip(base, y, pred)]
    return w


def fit_trees(
    X: list[list[float]], resid: list[float], *, n_trees: int = N_TREES, depth: int = TREE_DEPTH,
    min_leaf: int = MIN_LEAF, lr: float = TREE_LR, bins: int = 24,
) -> list:
    """LAD 부스팅. 분할은 절단 잔차의 분산 감소, 리프값은 잔차 중앙값 × lr."""
    n, d = len(X), len(X[0])
    cuts, codes = [], []
    for j in range(d):
        vals = sorted(row[j] for row in X)
        cut = sorted({round(vals[k * n // bins], 4) for k in range(1, bins)})
        cuts.append(cut)
        codes.append(bytes(bisect.bisect_left(cut, row[j]) for row in X))
    r = list(resid)

    def histogram(idx: list[int], grad: list[float]) -> list[tuple[list[int], list[float]]]:
        g = [grad[i] for i in idx]
        out = []
        for j in range(d):
            cnt, tot = [0] * (len(cuts[j]) + 1), [0.0] * (len(cuts[j]) + 1)
            for c, v in zip(itemgetter(*idx)(codes[j]), g):
                cnt[c] += 1
                tot[c] += v
            out.append((cnt, tot))
        return out

    def grow(idx: list[int], level: int, grad: list[float], hist):
        n_all, g_sum = len(idx), sum(hist[0][1]) if hist else 0.0
        best = (1e-6, None, None)
        for j, (cnt, tot) in enumerate(hist or ()):
            nl, gl = 0, 0.0
            for k in range(len(cnt) - 1):
                nl += cnt[k]
                gl += tot[k]
                nr = n_all - nl
                if nl < min_leaf or nr < min_leaf:
                    continue
                gain = gl * gl / nl + (g_sum - gl) ** 2 / nr - g_sum * g_sum / n_all
                if gain > best[0]:
                    best = (gain, j, k)
        _gain, j, k = best
        if j is None:
            v = round(lr * median(r[i] for i in idx), 5)
            for i in idx:
                step[i] = v
            return v
        code = codes[j]
        parts = [i for i in idx if code[i] <= k], [i for i in idx if code[i] > k]
        hists = [None, None]
        if level > 1:  # 작은 쪽만 세고 큰 쪽은 부모에서 뺀다
            small = 0 if len(parts[0]) <= len(parts[1]) else 1
            hists[small] = histogram(parts[small], grad)
            hists[1 - small] = [([a - b for a, b in zip(pc, sc)], [a - b for a, b in zip(pt, st)])
                                for (pc, pt), (sc, st) in zip(hist, hists[small])]
        return [j, cuts[j][k], *(grow(q, level - 1, grad, h) for q, h in zip(parts, hists))]

    trees = []
    for _ in range(n_trees):
        step = [0.0] * n
        grad = [max(-0.05, min(0.05, v)) for v in r]
        every = list(range(n))
        trees.append(grow(every, depth, grad, histogram(every, grad) if n >= 2 * min_leaf else None))
        r = [a - b for a, b in zip(r, step)]
    return trees


def capacity_trend(multi: list[dict]) -> dict[str, float]:
    """날짜별 유효설비 배율(마지막 날 = 1). 계절·날씨 효과를 빼고 구간선형 성장만 남긴다."""
    daily: dict[str, list[float]] = {}
    for x in multi:
        e = daily.setdefault(x["date"], [0.0, 0.0])
        e[0] += x["mw"]["ppabtm"]
        e[1] += sum(x["s"]["poa"]) / 3.0
    dates = sorted(d for d, e in daily.items() if e[0] > 0 and e[1] > 1500.0)
    t0 = dt.date.fromisoformat(dates[0])
    years = [(dt.date.fromisoformat(d) - t0).days / 365.25 for d in dates]
    knots = [k * 0.5 for k in range(1, int(years[-1] * 2)) if years[-1] - k * 0.5 >= 0.4]

    def trend_cols(t: float) -> list[float]:
        return [t, *(max(0.0, t - k) for k in knots)]

    X = []
    for d, t in zip(dates, years):
        ph = 2 * math.pi * dt.date.fromisoformat(d).timetuple().tm_yday / 365.25
        X.append([1.0, math.sin(ph), math.cos(ph), math.sin(2 * ph), math.cos(2 * ph), *trend_cols(t)])
    w = fit_irls(X, [math.log(daily[d][0] / daily[d][1]) for d in dates], delta=0.03, strength=1e-3)
    level = [_dot(w[5:], trend_cols(t)) for t in years]
    known = {d: math.exp(v - level[-1]) for d, v in zip(dates, level)}
    out, last = {}, known[dates[0]]
    for d in sorted(daily):
        last = out[d] = known.get(d, last)
    return out


def transfer_map(live: list[dict], tgt: str) -> list[float]:
    """PPABTM CF → 다른 대상 CF 회귀(겹치는 KPX 기간). 다년치에는 PPABTM 실적만 있어 A단계 라벨에만 쓴다."""
    rows, ys = [], []
    for x in live:
        if x["lead"] == 0:
            cf = x["mw"]["ppabtm"] / DEFAULT_CAPACITY_MW["ppabtm"]
            rows.append([cf, cf * x["s"]["ha_sin"], cf * cf])
            ys.append(x["mw"][tgt] / DEFAULT_CAPACITY_MW[tgt])
    return fit_irls(rows, ys)


def fit_target(tgt: str, multi: list[dict], live: list[dict], growth: dict[str, float], *, trees: bool = True) -> dict:
    """한 대상(ppabtm/total/market)의 두 헤드와 잔차 트리."""
    cap = DEFAULT_CAPACITY_MW[tgt]
    ym = [x["mw"]["ppabtm"] / DEFAULT_CAPACITY_MW["ppabtm"] / growth[x["date"]] for x in multi]
    if multi and tgt != "ppabtm":
        a, b, c = transfer_map(live, tgt)
        ym = [y * (a + b * x["s"]["ha_sin"] + c * y) for x, y in zip(multi, ym)]
    yl = [x["mw"][tgt] / cap / growth.get(x["date"], 1.0) for x in live]
    fm = [em._pv_features(x["s"]) for x in multi]
    last = dt.date.fromisoformat(multi[-1]["date"]) if multi else None
    recency = [0.5 ** ((last - dt.date.fromisoformat(x["date"])).days / HALF_LIFE_DAYS) for x in multi]
    prior = fit_irls(fm, ym, recency, frozen=KMA_IDX) if multi else None
    strength = PRIOR_STRENGTH if multi else 0.01
    tm: dict = {"capacity_mw": cap}
    if live:
        no_kma = [{**x["s"], "has_k": False} for x in live]
        fl = [em._pv_features(s) for s in no_kma]
        # KMA 미가용은 주로 먼 리드에서 생기므로 D+2–D+3 비중을 높인다.
        tm["weights_nokma"] = fit_irls(fl, yl, [1.0 if x["lead"] >= 2 else 0.5 for x in live],
                                       prior=prior, strength=strength, frozen=KMA_IDX)
        with_k = [(x, y) for x, y in zip(live, yl) if x["s"]["has_k"]]
        tm["weights_kma"] = fit_irls([em._pv_features(x["s"]) for x, _ in with_k], [y for _, y in with_k],
                                     prior=tm["weights_nokma"], strength=strength) if with_k else tm["weights_nokma"]
    else:
        tm["weights_nokma"] = tm["weights_kma"] = prior
    for k in ("weights_nokma", "weights_kma"):
        tm[k] = [round(v, 6) for v in tm[k]]
    tm["weights"] = list(tm["weights_kma"])
    tm["residual_trees"] = []
    if trees:
        X, r = [], []
        for x, y, w in [(x, y, prior) for x, y in zip(multi, ym)] + [
            (x, y, tm["weights_kma"] if x["s"]["has_k"] else tm["weights_nokma"]) for x, y in zip(live, yl)
        ]:
            cf = _dot(w, em._pv_features(x["s"]))
            X.append(em._pv_tree_features(x["s"], cf))
            r.append(y - cf)
        tm["residual_trees"] = fit_trees(X, r)
    tm["mean3_slope"] = round(ridge([[sum(x["s"]["ghi"]) / 3000.0] for x in live or multi], yl or ym)[0], 6)
    tm["n_train"] = len(multi) + len(live)
    return tm


def ridge(X: list[list[float]], y: list[float], l2: float = 0.5) -> list[float]:
    cols = list(zip(*X))
    A = [[_dot(a, b) + (l2 if i == j else 0.0) for j, b in enumerate(cols)] for i, a in enumerate(cols)]
    return _solve(A, [_dot(a, y) for a in cols])


# ── 검증 ─────────────────────────────────────────────────────────────────
def metrics(pairs: list[tuple[float, float]], cap: float) -> dict:
    n = len(pairs)
    if not n:
        return {"n": 0, "mae": 0.0, "rmse": 0.0, "bias": 0.0, "nmae_pct": 0.0}
    mae = sum(abs(p - o) for p, o in pairs) / n
    return {
        "n": n, "mae": round(mae, 1),
        "rmse": round(math.sqrt(sum((p - o) ** 2 for p, o in pairs) / n), 1),
        "bias": round(sum(p - o for p, o in pairs) / n, 1),
        "nmae_pct": round(mae / cap * 100.0, 2),
    }


def shift(iso: str, days: int) -> str:
    return (dt.date.fromisoformat(iso) + dt.timedelta(days=days)).isoformat()


def _baseline_rows(s: dict) -> dict[str, list[float]]:
    e, g, k = (v / 1000.0 for v in s["ghi"])
    m = (e + g + k) / 3.0
    return {
        "kim": [k], "gfs": [g], "ecmwf": [e], "mean3": [m], "weighted3": [e, g, k],
        "poa_temp": [e, g, k, m * (s["t2m"] - 20.0) / 30.0, m / s["sa"] * 0.25],
        "v5_ridge": em._pv_legacy_features(s),
    }


_DATA: dict[str, list[dict]] = {"multi": [], "live": []}  # fork 된 작업 프로세스가 물려받는다


def _parallel(fn, jobs: list) -> list:
    """작업별로 독립적인 학습을 CPU 수만큼 동시에 실행한다. 결과는 순차 실행과 같다."""
    workers = min(len(jobs), os.cpu_count() or 1)
    if workers < 2 or "fork" not in multiprocessing.get_all_start_methods():
        return [fn(*job) for job in jobs]
    with ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("fork")) as pool:
        return [f.result() for f in [pool.submit(fn, *job) for job in jobs]]


def eval_blocks(live: list[dict]) -> list[tuple[str, str]]:
    dates = sorted({x["date"] for x in live if x["date"] >= EVAL_START})
    size = math.ceil(len(dates) / N_BLOCKS)
    return [(dates[i], dates[min(i + size, len(dates)) - 1]) for i in range(0, len(dates), size)]


def eval_fold(first: str, last: str) -> tuple[list[dict], dict]:
    """평가 블록 하나: 시작 4일 전까지로 학습하고 블록 전체를 예측한다."""
    cut = shift(first, -PURGE_DAYS)
    tr_m = [x for x in _DATA["multi"] if x["date"] <= cut]
    tr_l = [x for x in _DATA["live"] if x["date"] <= cut]
    growth = capacity_trend(tr_m) if tr_m else {}
    near = [x for x in tr_l if x["lead"] == 1]
    feats = [_baseline_rows(x["s"]) for x in near]
    tms, base = {}, {}
    for tgt in TARGETS:
        cap = DEFAULT_CAPACITY_MW[tgt]
        tms[tgt] = fit_target(tgt, tr_m, tr_l, growth)
        base[tgt] = {m: ridge([f[m] for f in feats], [x["mw"][tgt] / cap for x in near]) for m in feats[0]}
    rows = []
    block = [x for x in _DATA["live"] if first <= x["date"] <= last]
    days: dict[tuple[str, int], dict[int, dict]] = {}
    for x in block:
        days.setdefault((x["date"], x["lead"]), {})[x["h"]] = x["s"]
    flat = {}  # α = 1 로 축소한 값. 축소는 α 에 선형이라 이 값과 원래 예측만 있으면 된다.
    for (iso, lead), states in days.items():
        clr = {h: s["clr"] for h, s in states.items()}
        for tgt in TARGETS:
            for name, drop in (("proposed", {}), ("proposed_nokma", {"has_k": False})):
                cf = {h: em._pv_predict_cf(tms[tgt], {**s, **drop}, 9) for h, s in states.items()}
                flat[(iso, lead, tgt, name)] = em._pv_shrink_day(cf, clr, 1.0)
    for x in block:
        if not 8 <= x["h"] <= 18 or sum(x["s"]["ghi"]) < 30.0:
            continue
        fx = _baseline_rows(x["s"])
        pred = {}
        for tgt in TARGETS:
            cap = DEFAULT_CAPACITY_MW[tgt]
            p = {m: max(0.0, min(1.0, _dot(w, fx[m]))) * cap for m, w in base[tgt].items()}
            p["persistence"] = (x["prev"] or x["mw"])[tgt]
            p["proposed"] = em._pv_predict_cf(tms[tgt], x["s"], 9) * cap
            p["proposed_nokma"] = em._pv_predict_cf(tms[tgt], {**x["s"], "has_k": False}, 9) * cap
            p["flat"] = {m: flat[(x["date"], x["lead"], tgt, m)][x["h"]] * cap for m in ("proposed", "proposed_nokma")}
            pred[tgt] = p
        rows.append({"date": x["date"], "h": x["h"], "lead": x["lead"], "has_k": x["s"]["has_k"],
                     "obs": x["mw"], "pred": pred})
    return rows, {"start": first, "end": last, "target_models": tms}


def select_shrink(rows: list[dict]) -> float:
    """D+2·D+3 PPABTM MAE 를 가장 낮추는 α (같으면 작은 쪽)."""
    sel = [(r["pred"]["ppabtm"], r["obs"]["ppabtm"]) for r in rows if r["lead"] in SHRINK_LEADS]
    return min(SHRINK_GRID, key=lambda a: sum(
        abs((1.0 - a) * p["proposed"] + a * p["flat"]["proposed"] - o) for p, o in sel))


def shrink_table(alpha: float) -> dict[str, float]:
    return {str(lead): alpha for lead in SHRINK_LEADS}


def apply_nested_shrink(folds: list[tuple[list[dict], dict]]) -> None:
    """블록마다 시작 4일 전까지의 예측으로 α 를 골라 proposed 에 반영한다. 원래 값은 unshrunk 로 남긴다."""
    raw = [r for rows, _fold in folds for r in rows]
    picks = [select_shrink([r for r in raw if r["date"] <= shift(fold["start"], -PURGE_DAYS)]) for _rows, fold in folds]
    for alpha, (rows, fold) in zip(picks, folds):
        fold["lead_shrink"] = shrink_table(alpha)
        for r in rows:
            for p in r["pred"].values():
                p["unshrunk"] = p["proposed"]
                if r["lead"] in SHRINK_LEADS:
                    for m, v in p["flat"].items():
                        p[m] = (1.0 - alpha) * p[m] + alpha * v


def bootstrap_delta(rows: list[dict], new: str, old: str, n_boot: int = 2000) -> dict:
    """날짜 단위 블록 부트스트랩: ΔMAE·ΔRMSE (new − old, MW) 와 95% 신뢰구간."""
    days: dict[str, list[float]] = {}
    for r in rows:
        p, o = r["pred"]["ppabtm"], r["obs"]["ppabtm"]
        a, b = p[new] - o, p[old] - o
        days[r["date"]] = [x + y for x, y in zip(days.get(r["date"], [0.0] * 5), (1.0, abs(a), abs(b), a * a, b * b))]

    def delta(sample) -> tuple[float, float]:
        n, a1, b1, a2, b2 = map(sum, zip(*sample))
        return (a1 - b1) / n, math.sqrt(a2 / n) - math.sqrt(b2 / n)

    pool, rnd = list(days.values()), random.Random(0)
    boots = [sorted(v) for v in zip(*(delta(rnd.choices(pool, k=len(pool))) for _ in range(n_boot)))]
    return {name: {"delta": round(d, 1), "ci95": [round(b[int(0.025 * n_boot)], 1), round(b[int(0.975 * n_boot)], 1)]}
            for name, d, b in zip(("mae", "rmse"), delta(pool), boots)}


def multiyear_fold(first: str, stop: str) -> list[tuple[str, float, float]]:
    cap = DEFAULT_CAPACITY_MW["ppabtm"]
    tr = [x for x in _DATA["multi"] if x["date"] < first]
    tm = fit_target("ppabtm", tr, [], capacity_trend(tr))
    return [(x["date"][:7], em._pv_predict_cf(tm, x["s"], 9) * cap, x["mw"]["ppabtm"]) for x in _DATA["multi"]
            if first <= x["date"] < stop and 8 <= x["h"] <= 18 and sum(x["s"]["ghi"]) >= 30.0]


def final_fit(tgt: str) -> dict:
    multi = _DATA["multi"]
    return fit_target(tgt, multi, _DATA["live"], capacity_trend(multi) if multi else {})


def multiyear_oos() -> dict:
    """다년치 두 달 단위 walk-forward (실전 미세조정 없이 A단계 + 트리만). 계절별 견고성 확인용."""
    edges = [f"2026-{m:02d}-01" for m in range(1, 13, 2)] + ["2027-01-01"]
    jobs = [(a, b) for a, b in zip(edges, edges[1:]) if a <= _DATA["multi"][-1]["date"]]
    got = [r for part in _parallel(multiyear_fold, jobs) for r in part]
    cap = DEFAULT_CAPACITY_MW["ppabtm"]
    return {"overall": metrics([(p, o) for _ym, p, o in got], cap),
            "monthly": {ym: metrics([(p, o) for y, p, o in got if y == ym], cap) for ym in sorted({r[0] for r in got})}}


def summarize(rows: list[dict]) -> dict:
    """사이트가 읽는 벤치마크(D+1 기준)와 리드타임별 요약."""
    day1 = [r for r in rows if r["lead"] == 1]

    def score(sel: list[dict], tgt: str, method: str) -> dict:
        return metrics([(r["pred"][tgt][method], r["obs"][tgt]) for r in sel], DEFAULT_CAPACITY_MW[tgt])

    by_target = {t: {m: score(day1, t, m) for m in METHODS} for t in TARGETS}
    monthly = {}
    for ym in sorted({r["date"][:7] for r in day1}):
        sel = [r for r in day1 if r["date"][:7] == ym]
        m3, pr = score(sel, "ppabtm", "mean3"), score(sel, "ppabtm", "proposed")
        monthly[ym] = {
            "label": f"{int(ym[5:7])}월", "n": pr["n"], "mean3_mae": m3["mae"], "proposed_mae": pr["mae"],
            "mean3_nmae_pct": m3["nmae_pct"], "proposed_nmae_pct": pr["nmae_pct"],
            "improve_pct": round((pr["mae"] / m3["mae"] - 1.0) * 100.0, 1) if m3["mae"] else 0.0,
        }
    daily = [
        {"date": r["date"], "actual_mw": round(r["obs"]["ppabtm"], 1),
         **{f"{m}_mw": round(r["pred"]["ppabtm"][m], 1) for m in ("mean3", "ecmwf", "proposed")}}
        for r in day1 if r["h"] == 13
    ]
    leads = {}
    for lead in range(4):
        sel = [r for r in rows if r["lead"] == lead]
        leads[f"D+{lead}"] = {
            "kma_share": round(sum(r["has_k"] for r in sel) / max(1, len(sel)), 3),
            **{m: score(sel, "ppabtm", m) for m in ("mean3", "v5_ridge", "unshrunk", "proposed", "proposed_nokma")},
            "shrink_effect": bootstrap_delta(sel, "proposed", "unshrunk"),
        }
    return {
        "eval_range": [min(r["date"] for r in rows), max(r["date"] for r in rows)],
        "eval_slots": len(day1), "benchmarks": by_target["ppabtm"], "benchmarks_by_target": by_target,
        "monthly": monthly, "daily_eval_series": daily, "lead_benchmarks": leads,
    }


def dump_model(payload: dict, path: Path) -> None:
    """최상위와 target_models 는 줄바꿈하고 그 안은 한 줄로 써서 diff 와 크기를 모두 줄인다."""
    def compact(v) -> str:
        return json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    lines = []
    for k, v in payload.items():
        if k == "target_models":
            v = "{\n" + ",\n".join(f"  {compact(t)}:{compact(tm)}" for t, tm in v.items()) + "\n }"
        else:
            v = compact(v)
        lines.append(f" {compact(k)}: {v}")
    path.write_text("{\n" + ",\n".join(lines) + "\n}\n", encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--multiyear-csv", type=Path)
    ap.add_argument("--openmeteo-dir", type=Path)
    ap.add_argument("--kpx-csv", type=Path, default=KPX_CSV)
    ap.add_argument("--out", type=Path, default=OUT_PATH)
    ap.add_argument("--folds-dir", type=Path, help="블록별 OOS 모델을 저장할 폴더 (저장소 밖)")
    ap.add_argument("--no-write", action="store_true", help="검증만 하고 모델 파일을 쓰지 않는다")
    args = ap.parse_args()
    if args.folds_dir and args.folds_dir.resolve().is_relative_to(ROOT):
        ap.error("--folds-dir 는 저장소 밖이어야 합니다")
    if bool(args.multiyear_csv) != bool(args.openmeteo_dir):
        ap.error("--multiyear-csv 와 --openmeteo-dir 는 함께 지정해야 합니다")

    kpx = load_kpx_hourly(args.kpx_csv)
    multi = load_multiyear(args.multiyear_csv, args.openmeteo_dir) if args.multiyear_csv else []
    verif_p, guard = prepare_verif_dir()
    try:
        live = load_live(verif_p, kpx)
    finally:
        if guard is not None:
            guard.cleanup()
    print(f"samples: multiyear={len(multi)}, live={len(live)}", flush=True)

    _DATA.update(multi=multi, live=live)
    folds = _parallel(eval_fold, [TUNE_BLOCK, *eval_blocks(live)])
    alpha = select_shrink([r for part, _fold in folds for r in part])
    apply_nested_shrink(folds)
    rows = [r for part, _fold in folds[1:] for r in part]
    if args.folds_dir:
        args.folds_dir.mkdir(parents=True, exist_ok=True)
        for _part, fold in folds:
            dump_model({"version": 9, "eval": [fold["start"], fold["end"]], "city_geo": CITY_GEO,
                        "lead_shrink": fold["lead_shrink"],
                        "target_models": fold["target_models"]}, args.folds_dir / f"{fold['start']}.json")
    summary = summarize(rows)
    if multi:
        summary["multiyear_oos"] = multiyear_oos()

    fitted = dict(zip(TARGETS, _parallel(final_fit, [(t,) for t in TARGETS])))
    target_models, peaks = {}, {}
    for tgt in TARGETS:
        noon = sorted(v[tgt] for (_d, h), v in kpx.items() if 11 <= h <= 14)
        peaks[tgt] = round(noon[int(len(noon) * 0.98)], 1)
        target_models[tgt] = {"peak_mw": peaks[tgt], **fitted[tgt]}
    payload = {
        "version": 9,
        "architecture": "poa_irls_dual_head_residual_trees_lead_shrink",
        "resolution": "1h",
        "trained_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_source": "openmeteo_ppabtm_multiyear_plus_live_archive" if multi else "live_archive",
        "data_range": [min(x["date"] for x in multi + live), max(x["date"] for x in live)],
        "eval_lead": "D+1",
        "issue_hour_kst": ISSUE_HOUR,
        "capacities_mw": DEFAULT_CAPACITY_MW,
        "peaks": peaks,
        "peak_mw": peaks["ppabtm"],
        "lead_shrink": shrink_table(alpha),
        "lead_shrink_folds": {fold["start"]: fold["lead_shrink"]["2"] for _part, fold in folds[1:]},
        **summary,
        "feature_names": em.PV_FEATURES,
        "tree_feature_names": em.PV_TREE_FEATURES,
        "city_geo": CITY_GEO,
        "target_models": target_models,
    }

    print(f"\nWalk-forward {summary['eval_range'][0]}–{summary['eval_range'][1]} (PPABTM, 발표 {ISSUE_HOUR} KST)")
    for lead, v in summary["lead_benchmarks"].items():
        print(f"  {lead} (KMA {v['kma_share']:.0%}): " + " | ".join(
            f"{m} {v[m]['mae']:.0f}/{v[m]['bias']:+.0f}" for m in ("mean3", "v5_ridge", "unshrunk", "proposed", "proposed_nokma")))
        if int(lead[-1]) in SHRINK_LEADS:
            print(f"      축소 효과(proposed − unshrunk): {v['shrink_effect']}")
    print(f"lead_shrink: {payload['lead_shrink']} (블록별 {payload['lead_shrink_folds']})")
    print("D+1 benchmarks: " + ", ".join(f"{m}={b['mae']:.0f}" for m, b in summary["benchmarks"].items()))
    print("D+1 monthly: " + ", ".join(f"{k}={v['proposed_mae']:.0f}" for k, v in summary["monthly"].items()))
    if multi:
        o = summary["multiyear_oos"]
        print(f"multiyear OOS: {o['overall']} " + ", ".join(f"{k}={v['mae']:.0f}" for k, v in o["monthly"].items()))
    if not args.no_write:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        dump_model(payload, args.out)
        print(f"saved v9 → {args.out} ({args.out.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
