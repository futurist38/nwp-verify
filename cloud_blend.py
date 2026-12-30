# -*- coding: utf-8 -*-
"""KIM 국지 + GFS 위성보정 구름 (3D 기상장 β, staging). column_grid.py 가 받은 격자만 쓰고 새로 받지 않는다.

1) 0.25° 칸마다 두 모델의 구름으로 GK2A 구름 반사도를 예측한다 (models/cloud_blend.json, tools/train_cloud_blend.py 로 학습).
2) 구름의 높이와 층별 모양은 모델에서 가져온다: 중·하층은 국지와 GFS 의 평균, 상층(440hPa 위)은 GFS.
3) 칸마다 기둥 전체에 같은 배율을 곱해 두께를 1)에 맞춘다. 두 모델 모두 구름이 없는 곳에는 구름을 만들지 않는다.
국지 예보가 끝나는 48시간 뒤로는 GFS 만으로 만든다. 학습은 낮 자료뿐이라 밤에는 같은 보정을 그대로 적용한다.

사용: python cloud_blend.py --out column
"""
import argparse
import datetime as dt
import gzip
import json
from pathlib import Path
import sys

import numpy as np

import column_grid as cg

MODEL_FILE = Path(__file__).resolve().parent / "models" / "cloud_blend.json"
K = dict(clw=150.0, ice=37.5, snow=12.5)          # 소산계수 1/km per g/m³ (= m²/kg). 물 10µm, 얼음 40µm, 눈 120µm
HIGH = 440                                        # hPa. 이보다 높은 층은 GFS 만
N, FACTOR = 25, 6                                 # 0.25° 칸 수, 칸 하나에 0.04° 격자 6개
END = 120
G = 9.80665
MULT = (0.02, 8.0)                                # 배율 한계


def log(*a):
    print("[blend]", *a, flush=True)


def alb(tau):
    """구름 반사도. 칸 평균은 광학두께가 아니라 이 값으로 낸다."""
    return .15 * tau / (2 + .15 * tau)


def inv(a):
    return 2 * a / (.15 * (1 - a))


def thickness_pa(levels):
    """층별 기압 두께(Pa). tools/verify_cloud_thickness.layers 와 같은 정의."""
    p = np.array(levels, float)
    e = np.concatenate([[p[0] + 12.5], (p[1:] + p[:-1]) / 2, [p[-1] - 25]])
    return dict(zip(levels, (e[:-1] - e[1:]) * 100))


def resize(a, ny, nx):
    """양 끝을 맞춘 이중선형 보간."""
    a = np.asarray(a, float)
    y, x = np.linspace(0, a.shape[0] - 1, ny), np.linspace(0, a.shape[1] - 1, nx)
    j, i = np.minimum(y.astype(int), a.shape[0] - 2), np.minimum(x.astype(int), a.shape[1] - 2)
    v, u = (y - j)[:, None], (x - i)[None]
    b, c = a[j], a[j + 1]
    return (b[:, i] * (1 - u) + b[:, i + 1] * u) * (1 - v) + (c[:, i] * (1 - u) + c[:, i + 1] * u) * v


def cells(a):
    """LOCAL_BOX 를 양끝까지 덮는 격자 → 가장 가까운 0.25° 칸 평균 (학습 때와 같은 방식)."""
    a = np.asarray(a, float)
    j, i = (np.rint(np.round(np.linspace(0, N - 1, n), 9)).astype(int) for n in a.shape)
    c = (j[:, None] * N + i[None]).ravel()
    v = a.ravel()
    ok = np.isfinite(v)
    with np.errstate(invalid="ignore", divide="ignore"):
        return (np.bincount(c[ok], v[ok], N * N) / np.bincount(c[ok], minlength=N * N)).reshape(N, N)


def smooth(a, k):
    g, z = np.isfinite(a).astype(float), np.nan_to_num(a)

    def f(x):
        p = np.pad(x, k)
        return sum(p[k + j:k + j + a.shape[0], k + i:k + i + a.shape[1]] for j in range(-k, k + 1) for i in range(-k, k + 1))
    return f(z) / np.maximum(f(g), 1)


def features(a, cover):
    """한 모델의 칸별 반사도·운량 → 학습 입력 5개."""
    return np.stack([a, cover, smooth(a, 1), smooth(a, 3), smooth(cover, 1)], -1)


# ── 모델별 입력 ──
def gfs_box(a):
    """GFS 격자(120E~, 44N~, 0.25°)에서 LOCAL_BOX 25×25."""
    i, j = round((cg.LOCAL_BOX["lon0"] - cg.LON_MIN) / .25), round((cg.LAT_MAX - cg.LOCAL_BOX["lat0"]) / .25)
    return a[j:j + N, i:i + N]


def gfs_features(f):
    dp = thickness_pa(cg.GFS_LEVELS)
    tau = sum((gfs_box(f["clw", lv]) * K["clw"] + gfs_box(f["ice", lv]) * K["ice"]) * 1e-3 * dp[lv] / G for lv in cg.GFS_LEVELS)
    return features(alb(tau), np.max([gfs_box(f["cc", lv]) for lv in cg.GFS_LEVELS], 0) / 100)


def kiml_features(f):
    dp, tau = thickness_pa(cg.KIM_LEVELS), 0
    for lv in cg.KIM_LEVELS:
        t = sum(f[n, lv] * K[n] for n in K) * 1e-3 * dp[lv] / G
        if ("cf", lv) in f:                       # 화면·학습과 같이: 층별 운량 100% 이면 적어도 0.6/km
            t = np.maximum(t, f["cf", lv] / 100 * .6 * dp[lv] / G / (lv * 100 / (287.05 * 245)) / 1000)
        tau = tau + t
    return features(cells(alb(tau)), cells(np.max([f[n, 0] for n in ("lcc", "mcc", "hcc")], 0)) / 100)


def temperature(gh, levels):
    """고도장 {층: m} → {기압면: 기온 K} (층후로 계산, weather-3d-beta.js heightsAt 와 같은 식)."""
    ln = -np.log(np.array(cg.GH_LEVELS, float))
    mid = (ln[1:] + ln[:-1]) / 2
    tm = [G * (gh[b] - gh[a]) / (287.05 * (ln[i + 1] - ln[i])) for i, (a, b) in enumerate(zip(cg.GH_LEVELS, cg.GH_LEVELS[1:]))]
    out = {}
    for lv in levels:
        x = np.clip(-np.log(lv), mid[0], mid[-1])
        i = min(int(np.searchsorted(mid, x, "right")) - 1, len(mid) - 2)
        q = (x - mid[i]) / (mid[i + 1] - mid[i])
        out[lv] = tm[i] * (1 - q) + tm[i + 1] * q
    return out


def predict(m, x):
    """저장한 결정나무 묶음 계산. x: (..., 입력 수)."""
    x = np.asarray(x, float)
    flat = x.reshape(-1, x.shape[-1])
    out = np.full(len(flat), float(m["base"]))
    for t in m["trees"]:
        feat, thr, left, right, val = (np.array(t[k]) for k in ("f", "t", "l", "r", "v"))
        at = np.zeros(len(flat), int)
        while True:
            go = feat[at] >= 0
            if not go.any():
                break
            k = at[go]
            at[go] = np.where(flat[go, feat[k]] <= thr[k], left[k], right[k])
        out += val[at]
    return np.clip(out, 0, .95).reshape(x.shape[:-1])


# ── 합성 ──
def fit_multiplier(tau, target):
    """기둥 두께 tau(고운 격자)에 곱할 배율(고운 격자). 칸 평균 반사도가 target 이 되게 되풀이해 맞춘다."""
    lo, hi = np.log(MULT)
    m, has = np.zeros((N, N)), cells(alb(tau)) > 1e-3
    ny, nx = tau.shape
    for _ in range(25):
        now = cells(alb(tau * np.exp(resize(m, ny, nx))))
        step = np.log(np.maximum(inv(np.clip(target, 1e-3, .95)), 1e-4) / np.maximum(inv(np.clip(now, 1e-4, .95)), 1e-4))
        m = np.where(has, np.clip(m + .8 * step, lo, hi), 0)
        if (~has).any() and has.any():            # 구름이 없는 칸은 이웃 배율로 채워 경계에서 끊기지 않게
            w = smooth(np.where(has, 1.0, 0.0), 1)
            m = np.where(has, m, np.where(w > 0, smooth(np.where(has, m, 0.0), 1) / np.maximum(w, 1e-9), 0))
    return np.exp(resize(m, ny, nx))


def blend(models, gfs, kiml=None):
    """→ (면 dict, 점검값). gfs·kiml: {(이름, 층): 2D}, 북→남."""
    n, grid = cg.BLEND_FINE["ny"], cg.LOCAL_COARSE
    up = lambda a: resize(gfs_box(a), n, n)
    levels, dp = cg.KIM_LEVELS, thickness_pa(cg.KIM_LEVELS)
    src = kiml if kiml else {("gh", lv): resize(gfs_box(gfs["gh", lv]), grid["ny"], grid["nx"]) for lv in cg.GH_LEVELS}
    temp = temperature({lv: src["gh", lv] for lv in cg.GH_LEVELS}, levels)
    rho = {lv: lv * 100 / (287.05 * resize(temp[lv], n, n)) for lv in levels}
    ext = {}
    for lv in levels:
        a = [x for x in (lv, lv + 25, lv - 25) if x in cg.GFS_LEVELS]
        a = a[:1] if a[0] == lv else a            # 875hPa 는 GFS 에 없어 900·850 평균
        e = np.mean([up(gfs["clw", x]) * K["clw"] + up(gfs["ice", x]) * K["ice"] for x in a], 0)
        if kiml and lv > HIGH:
            q = sum(kiml[c, lv] * K[c] for c in K)
            p = np.pad(q, 1, mode="edge")         # 0.02° → 0.04°: 1·2·1 평균 뒤 하나 걸러 하나
            p = (p[:-2] + 2 * p[1:-1] + p[2:]) / 4
            e = (e + ((p[:, :-2] + 2 * p[:, 1:-1] + p[:, 2:]) / 4)[::2, ::2]) / 2
        ext[lv] = np.maximum(e, 0) * rho[lv]      # g/kg × kg/m³ = g/m³ → 1/km
    tau = sum(ext[lv] * dp[lv] / G / rho[lv] / 1000 for lv in levels)
    x = gfs_features(gfs)
    target = predict(models["both"], np.concatenate([kiml_features(kiml), x], -1)) if kiml else predict(models["gfs"], x)
    mult = fit_multiplier(tau, target)
    out = {("ext", lv): ext[lv] * mult / 10 for lv in levels}       # log 부호화 범위(1e-4~10)에 맞춰 1/10 로 저장
    for lv in cg.GH_LEVELS:
        out["gh", lv] = src["gh", lv]
    for c in "uv":
        for lv in (0,) + cg.WIND_LEVELS:
            out[c, lv] = kiml[c, lv] if kiml else resize(gfs_box(gfs[c, lv]), grid["ny"], grid["nx"])
    got = cells(alb(tau * mult))
    return out, dict(target=float(target.mean()), got=float(got.mean()), raw=float(cells(alb(tau)).mean()),
                     empty=float(((target > .1) & (got < target / 2)).mean()), r=float(np.corrcoef(got.ravel(), target.ravel())[0, 1]) if got.std() > 0 else 0.0)


def read_frame(path, meta, step):
    raw = np.frombuffer(gzip.decompress((path / meta["steps"][str(step)]["file"]).read_bytes()), np.uint8)
    out, i = {}, 0
    for p in meta["planes"]:
        n = p["nx"] * p["ny"]
        out[p["name"], p["level"]] = cg.decode(p, raw[i:i + n].reshape(p["ny"], p["nx"]))
        i += n
    return out


def newest(out_dir, model):
    runs = sorted((d for d in Path(out_dir).glob(f"{model.lower()}_*") if cg.read_run(d)), key=lambda d: d.name[-10:])
    return (runs[-1], cg.read_run(runs[-1])) if runs else (None, None)


def build(out_dir):
    models = json.loads(MODEL_FILE.read_text(encoding="utf-8"))["models"]
    gd, gm = newest(out_dir, "GFS")
    kd, km = newest(out_dir, "KIML")
    if gm is None:
        raise RuntimeError("GFS 층별 자료가 없습니다")
    when = lambda r: dt.datetime.strptime(r, "%Y%m%d%H")
    if km is not None and abs((when(km["run"]) - when(gm["run"])).total_seconds()) > 24 * 3600:
        log(f"국지 {km['run']} 가 GFS {gm['run']} 와 하루 넘게 차이 — GFS 만으로 만든다")
        km = None
    base = when(km["run"] if km else gm["run"])
    shift = int((base - when(gm["run"])).total_seconds() // 3600)   # GFS 스텝 = 스텝 + shift
    ks = {int(s) for s in km["steps"]} if km else set()
    steps = sorted(s - shift for s in map(int, gm["steps"]) if 0 <= s - shift <= END)
    frames, both, info = {}, [], []
    for s in steps:
        if km and s not in ks and s <= cg.LOCAL_END:
            continue
        k = read_frame(kd, km, s) if s in ks else None
        f, q = blend(models, read_frame(gd, gm, s + shift), k)
        frames[s] = f
        if k:
            both.append(s)
        info.append(q)
    mean = {n: round(float(np.mean([q[n] for q in info])), 3) for n in info[0]}
    log(f"국지 {km and km['run']} + GFS {gm['run']}: {len(frames)} 스텝(국지 포함 {len(both)}), 평균 반사도 원본 {mean['raw']} → 목표 {mean['target']} / 실제 {mean['got']}, "
        f"칸별 상관 {mean['r']}, 모델에 구름이 없어 못 채운 칸 {mean['empty'] * 100:.1f}%")
    cg.write_run(out_dir, "BLEND", base.strftime("%Y%m%d%H"), frames, "10m", sorted(frames), gate=24, box=cg.LOCAL_BOX,
                 extra={"blend": {"kiml": km["run"] if km else None, "gfs": gm["run"], "both": both}})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="column")
    a = p.parse_args()
    try:
        build(a.out)
        return 0
    except Exception as e:                        # noqa: BLE001
        log(f"합성 실패 — 기존 자료 유지: {type(e).__name__} {str(e)[:300]}")
        return 1
    finally:
        cg.refresh_index(a.out)


if __name__ == "__main__":
    sys.exit(main())
