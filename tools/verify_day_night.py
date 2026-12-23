"""보정 방법 네 가지를 낮밤 모두 비교. 직접 실행용(정기 작업 아님). verify_cloud_thickness.py 의 vct/ 자료에 밤 시각을 더한다.

낮밤 공통 정답: GK2A 유효 구름량 = 칸 안의 구름 × 11um 방출률 (0~1). 두꺼운 구름은 1 로 포화해 두께는 구분하지 못한다.
낮(12·15KST)은 구름 반사도(DCOEW/COT)로도 채점한다. 밤의 위성 구름 탐지는 하층운에 약하다는 점을 감안해 읽을 것.
"""
import concurrent.futures as cf
import datetime as dt
import io
from pathlib import Path
import sys
import threading
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_cloud_thickness as v  # noqa: E402

WORK, out, M = v.WORK, v.out, v.MODELS
NIGHT = (12, 18, 36, 42)                       # 00UTC 런 → 21·03KST (당일 밤, 다음날 밤)
CASES = [(r, s) for rs, ds in v.SEASONS.values() for r in rs for s in ds + NIGHT]
WINTER = v.SEASONS["겨울"][0]
LONG = [(r, s) for r in WINTER[:-1] for s in (51, 75)]    # 48시간 이후: 같은 시각의 위성은 이틀 뒤 런의 +3·+27 것


def satn_scan(stamp):
    import h5py
    import fetch_gk2a as g
    import pyproj
    f = {}
    for prod, names in (("CLD", ("CLD",)), ("CTPS", ("CTP", "CLD_EMIS_11")), ("LWRAD", ("OLR",))):
        r = requests.get(f"{g.HOST}/LE2/{prod}/KO/data", params={"date": stamp, "authKey": g._key()}, timeout=(15, 120))
        if r.content[:4] != b"\x89HDF":
            raise ValueError(f"{prod} {stamp} 없음 {r.status_code}")
        d = h5py.File(io.BytesIO(r.content), "r")
        f.update({n: d[n][()] for n in names})
        time.sleep(.7)
    if "mean" not in v.h.SAT:
        x = -899000 + 2000.0 * np.arange(900)
        X, Y = np.meshgrid(x, -x)
        v.h.SAT["mean"] = v.binner(*pyproj.Transformer.from_crs("+proj=lcc +lat_1=30 +lat_2=60 +lat_0=38 +lon_0=126 +a=6378137 +b=6356752.3 +units=m", "EPSG:4326", always_xy=True).transform(X, Y))
    mean, c = v.h.SAT["mean"], f["CLD"]
    e = np.where(f["CLD_EMIS_11"] == 65535, np.nan, np.clip(f["CLD_EMIS_11"] / 100.0, 0, 1))
    p = f["CTP"] / 100.0
    has = (c <= 1) & np.isfinite(e) & (p > 50) & (p < 1050)
    ne = np.where(c == 2, 0.0, np.where(has, e, np.nan))
    return dict(ne=mean(ne), nes=mean(np.where(c == 1, 0.0, ne)), known=mean(np.isfinite(ne)), cloudy=mean(c <= 1), sure=mean(c == 0),
                high=mean(has & (p < 425)), mid=mean(has & (p >= 425) & (p < 675)), low=mean(has & (p >= 675)),
                olr=mean(np.where(f["OLR"] == 65535, np.nan, f["OLR"] / 10.0)), noem=float(((c <= 1) & ~has).sum() / max((c <= 1).sum(), 1)))


def satn(stamp):
    t0, last = dt.datetime.strptime(stamp, "%Y%m%d%H%M"), None
    for m in (0, -10, 10, -20, 20):
        try:
            return dict(satn_scan((t0 + dt.timedelta(minutes=m)).strftime("%Y%m%d%H%M")), shift=float(m))
        except ValueError as x:
            last = x
    raise last


def get(path, fn, waits=(0,)):
    if path.exists():
        return
    try:
        for w in waits:
            try:
                o = fn()
                break
            except requests.RequestException:
                if not w:
                    raise
                time.sleep(w)
        np.savez_compressed(path, **o)
    except Exception as x:                             # noqa: BLE001
        out("실패", path.stem, type(x).__name__, str(x)[:110])


def collect(t_end):
    import fetch_kim_nc as k
    key, grid = k._auth_key(), v.cg.LocalGrid()
    sub = k.sub_box(v.cg.LON_MIN, v.cg.LON_MAX, v.cg.LAT_MIN, v.cg.LAT_MAX)
    WORK.mkdir(exist_ok=True)

    def sats():
        for r, s in CASES:
            if time.time() > t_end:
                return
            get(WORK / f"SATN_{r}_{s:02d}.npz", lambda: satn((dt.datetime.strptime(r, "%Y%m%d%H") + dt.timedelta(hours=s)).strftime("%Y%m%d%H00")), (20, 60, 0))

    th = threading.Thread(target=sats)
    th.start()
    with cf.ThreadPoolExecutor(3) as ex, cf.ThreadPoolExecutor(8) as fast:
        for r, s in LONG:
            get(WORK / f"GFS_{r}_{s:02d}.npz", lambda: v.gfs(r, s, fast))
        for r, s in CASES:
            if time.time() > t_end:
                out("시간 상한", r, s)
                break
            get(WORK / f"GFS_{r}_{s:02d}.npz", lambda: v.gfs(r, s, fast))
            get(WORK / f"KIML_{r}_{s:02d}.npz", lambda: v.kiml(r, s, k, key, grid, ex))
            get(WORK / f"KIM_{r}_{s:02d}.npz", lambda: v.kimg(r, s, k, key, sub, ex))
    th.join()
    n = {m: sum((WORK / f"{m}_{r}_{s:02d}.npz").exists() for r, s in CASES) for m in ("SATN",) + M}
    out("수신 끝", n, "목표", len(CASES), "장기 GFS", sum((WORK / f"GFS_{r}_{s:02d}.npz").exists() for r, s in LONG), "/", len(LONG))


def load(m, r, s):
    p = WORK / f"{m}_{r}_{s:02d}.npz"
    return dict(np.load(p)) if p.exists() else None


cut = lambda a: np.asarray(a)[1:-1, 1:-1]


def smooth(a, k):
    g, z = np.isfinite(a).astype(float), np.nan_to_num(a)
    f = lambda x: sum(np.pad(x, k)[k + j:k + j + a.shape[0], k + i:k + i + a.shape[1]] for j in range(-k, k + 1) for i in range(-k, k + 1))
    return f(z) / np.maximum(f(g), 1)


def feats(d, night):
    a, c = cut(d["A1"]), cut(d["max"])
    return np.stack([a, c, smooth(a, 1), smooth(a, 3), smooth(c, 1), np.full(a.shape, float(night))], -1)


def gb():
    from sklearn.ensemble import HistGradientBoostingRegressor
    return HistGradientBoostingRegressor(max_iter=150, learning_rate=.05, max_leaf_nodes=15, min_samples_leaf=300, l2_regularization=5, random_state=0)


def analyze():
    from global_land_mask import globe
    season = {r: n for n, (rs, _) in v.SEASONS.items() for r in rs}
    runs = [r for rs, _ in v.SEASONS.values() for r in rs]
    fold, n = {}, 0
    for rs, _ in v.SEASONS.values():
        for part in np.array_split(np.arange(len(rs)), 4 if len(rs) > 10 else 3):
            for i in part:
                fold[rs[i]] = n
            n += 1
    lo, la = np.meshgrid(v.LON, v.LAT)
    land = cut(globe.is_land(la, lo) & (la <= 38.25) & (la >= 34.25) & (lo >= 126.25) & (lo <= 129.5))
    rows, miss = [], []
    for r, s in CASES:
        d = {m: load(m, r, s) for m in ("SATN",) + M}
        if any(x is None for x in d.values()):
            miss.append((r, s))
            continue
        day = s % 24 in (3, 6)
        t = load("SAT", r, s) if day else None
        ne, kn = cut(d["SATN"]["ne"]), cut(d["SATN"]["known"])
        a = np.where(cut(t["known"]) > .7, cut(t["A"]), np.nan) if t else np.full(ne.shape, np.nan)
        rows.append(dict(r=r, s=s, day=day, ne=np.where(kn > .7, ne, np.nan), nes=cut(d["SATN"]["nes"]), a=a, low=cut(d["SATN"]["low"]), olr=cut(d["SATN"]["olr"]), noem=float(d["SATN"]["noem"]),
                         X={m: feats(d[m], not day) for m in M}, shift=float(d["SATN"]["shift"])))
    out("시각", len(rows), "/", len(CASES), "낮", sum(q["day"] for q in rows), "밤", sum(not q["day"] for q in rows), "빠진 예", miss[:4])
    st = lambda k: np.concatenate([q[k].ravel() for q in rows])
    size = rows[0]["ne"].size
    X = {m: np.concatenate([q["X"][m].reshape(-1, 6) for q in rows]) for m in M}
    rep = lambda f: np.repeat([f(q) for q in rows], size)
    day, rid, fo = rep(lambda q: q["day"]), rep(lambda q: runs.index(q["r"])), rep(lambda q: fold[q["r"]])
    sea, lead, ld = rep(lambda q: season[q["r"]]), rep(lambda q: q["s"]), np.tile(land.ravel(), len(rows))
    fin = np.all([np.isfinite(X[m]).all(1) for m in M], 0)
    out("육지 칸", int(land.sum()), "방출률 없는 구름 화소 비율", round(float(np.mean([q["noem"] for q in rows])), 3), "시각차", sorted({q["shift"] for q in rows}))

    def cv(Z, y, g):
        p = np.full(len(y), np.nan)
        for k_ in np.unique(fo[g]):
            tr, te = g & (fo != k_), g & (fo == k_)
            p[te] = np.clip(gb().fit(Z[tr], y[tr]).predict(Z[te]), 0, 1)
        return p

    def methods(y, g, raw):
        Z = {m: X[m] for m in M}
        P = {"1 국지+GFS 보정": cv(np.concatenate([Z["KIML"], Z["GFS"]], 1), y, g), "2 국지만 보정": cv(Z["KIML"], y, g), "3 GFS만 보정": cv(Z["GFS"], y, g),
             "4 세 모델 단순평균": np.mean([X[m][:, raw] for m in M], 0), "(참고) 셋 모두 보정": cv(np.concatenate([Z[m] for m in M], 1), y, g),
             "(참고) GFS 원본": X["GFS"][:, raw], "(참고) 국지 원본": X["KIML"][:, raw]}
        return P

    def line(k, y, p, g, th):
        a, b = y[g], p[g]
        pod, far, csi = v.score(a, b, th)
        return f"{k}: 오차 {np.sqrt(np.mean((a - b) ** 2)):.3f} 편차 {np.mean(b - a):+.3f} r {np.corrcoef(a, b)[0, 1]:.3f} 포착 {pod:.2f} 틀림 {far:.2f} 일치 {csi:.2f}"

    rng = np.random.default_rng(1)

    def ci(y, p, q, g):
        rr = rid[g]
        e1, e2 = (y[g] - p[g]) ** 2, (y[g] - q[g]) ** 2
        s1, s2, c = (np.bincount(rr, w, len(runs)) for w in (e1, e2, np.ones(len(rr))))
        u = np.unique(rr)
        b = [100 * (np.sqrt(s1[i].sum() / c[i].sum()) / np.sqrt(s2[i].sum() / c[i].sum()) - 1) for i in (rng.choice(u, len(u)) for _ in range(1000))]
        return f"{100 * (np.sqrt(s1.sum() / s2.sum()) - 1):+.1f}% [{np.percentile(b, 2.5):+.1f}, {np.percentile(b, 97.5):+.1f}]"

    ne, a = st("ne"), st("a")
    G = fin & np.isfinite(ne)
    P = methods(ne, G, 1)
    parts = [("낮밤 전체", G), ("낮", G & day), ("밤", G & ~day), ("육지 낮", G & day & ld), ("육지 밤", G & ~day & ld)]
    for name, g in parts:
        out(f"=== 유효 구름량 · {name} (칸 {int(g.sum())}, 위성 평균 {ne[g].mean():.3f}) ===")
        for k_ in P:
            out("  " + line(k_, ne, P[k_], g, .5))
        out("   국지를 넣은 이득(1 대 3):", ci(ne, P["1 국지+GFS 보정"], P["3 GFS만 보정"], g), "| 1 대 2:", ci(ne, P["1 국지+GFS 보정"], P["2 국지만 보정"], g), "| 1 대 4:", ci(ne, P["1 국지+GFS 보정"], P["4 세 모델 단순평균"], g))
    for s in v.SEASONS:
        for t, g in (("낮", G & day & (sea == s)), ("밤", G & ~day & (sea == s))):
            if g.sum() > 500:
                out(f"[유효 구름량 {s} {t}]", " / ".join(f"{k_[0]} {np.sqrt(np.mean((ne[g] - P[k_][g]) ** 2)):.3f}" for k_ in list(P)[:4]), "국지 이득", ci(ne, P["1 국지+GFS 보정"], P["3 GFS만 보정"], g))
    for t, g in (("당일(~18h)", G & (lead < 24)), ("다음날(27~42h)", G & (lead > 24))):
        out(f"[유효 구름량 {t}]", " / ".join(f"{k_[0]} {np.sqrt(np.mean((ne[g] - P[k_][g]) ** 2)):.3f}" for k_ in list(P)[:4]), "국지 이득", ci(ne, P["1 국지+GFS 보정"], P["3 GFS만 보정"], g))
    # 확실한 구름만 셌을 때도 순서가 같은지
    ns = st("nes")
    G2 = G & np.isfinite(ns)
    Ps = methods(ns, G2, 1)
    for t, g in (("낮", G2 & day), ("밤", G2 & ~day)):
        out(f"[확실한 구름만 · {t}]", " / ".join(f"{k_[0]} {np.sqrt(np.mean((ns[g] - Ps[k_][g]) ** 2)):.3f}" for k_ in list(Ps)[:4]), "국지 이득", ci(ns, Ps["1 국지+GFS 보정"], Ps["3 GFS만 보정"], g))
    # 낮 구름 두께(반사도)
    D = fin & np.isfinite(a) & day
    Q = methods(a, D, 0)
    th = float(v.alb(10))
    for name, g in (("낮", D), ("육지 낮", D & ld)):
        out(f"=== 구름 두께(반사도) · {name} (칸 {int(g.sum())}, 위성 평균 {a[g].mean():.3f}) ===")
        for k_ in Q:
            out("  " + line(k_, a, Q[k_], g, th))
        out("   국지를 넣은 이득(1 대 3):", ci(a, Q["1 국지+GFS 보정"], Q["3 GFS만 보정"], g), "| 1 대 2:", ci(a, Q["1 국지+GFS 보정"], Q["2 국지만 보정"], g), "| 1 대 4:", ci(a, Q["1 국지+GFS 보정"], Q["4 세 모델 단순평균"], g))
    for s in v.SEASONS:
        g = D & (sea == s)
        out(f"[두께 {s}]", " / ".join(f"{k_[0]} {np.sqrt(np.mean((a[g] - Q[k_][g]) ** 2)):.3f}" for k_ in list(Q)[:4]), "국지 이득", ci(a, Q["1 국지+GFS 보정"], Q["3 GFS만 보정"], g))
    # 낮에 배운 두께 보정을 밤에 그대로 쓰면: 밤 유효 구름량·OLR 과의 상관으로 간접 확인
    N, olr = G & ~day, st("olr")
    for name, Z, raw in (("국지+GFS", np.concatenate([X["KIML"], X["GFS"]], 1), None), ("GFS만", X["GFS"], None)):
        p = np.full(len(a), np.nan)
        for k_ in np.unique(fo):
            tr, te = D & (fo != k_), N & (fo == k_)
            p[te] = gb().fit(Z[tr], a[tr]).predict(Z[te])
        o = np.isfinite(olr) & N
        out(f"낮 두께 보정({name})을 밤에 적용: 밤 유효 구름량과 r {np.corrcoef(p[N], ne[N])[0, 1]:.3f}, OLR 과 r {np.corrcoef(p[o], olr[o])[0, 1]:.3f}")
    o = np.isfinite(olr) & N
    for name, p in (("GFS 원본", X["GFS"][:, 0]), ("국지 원본", X["KIML"][:, 0]), ("단순평균", np.mean([X[m][:, 0] for m in M], 0))):
        out(f"   비교 {name} 두께: 유효 구름량 r {np.corrcoef(p[N], ne[N])[0, 1]:.3f}, OLR r {np.corrcoef(p[o], olr[o])[0, 1]:.3f}")
    # 48시간 이후 GFS: 짧은 예보로 배운 보정을 그대로 적용 (겨울)
    for s in (51, 75):
        yy, xx, rr = [], [], []
        for r in WINTER[:-1]:
            d, r2 = load("GFS", r, s), (dt.datetime.strptime(r, "%Y%m%d%H") + dt.timedelta(days=2)).strftime("%Y%m%d%H")
            t = load("SAT", r2, s - 48)
            if d and t:
                yy.append(np.where(cut(t["known"]) > .7, cut(t["A"]), np.nan).ravel())
                xx.append(feats(d, False).reshape(-1, 6))
                rr.append(np.full(yy[-1].size, fold[r2]))
        if not yy:
            continue
        yy, xx, rr = np.concatenate(yy), np.concatenate(xx), np.concatenate(rr)
        g, p = np.isfinite(yy) & np.isfinite(xx).all(1), np.full(len(yy), np.nan)
        for k_ in np.unique(rr):
            tr = D & (fo != k_)
            p[rr == k_] = np.clip(gb().fit(X["GFS"][tr], a[tr]).predict(xx[rr == k_]), 0, 1)
        out(f"GFS +{s}h 두께(겨울 {len(yy) // size}시각):", line("원본", yy, xx[:, 0], g, th), "||", line("보정", yy, p, g, th))


def main():
    t0 = time.time()
    if "--analyze" not in sys.argv:
        collect(t0 + 3600)
    analyze()
    out(f"소요 {time.time() - t0:.0f}초")


if __name__ == "__main__":
    main()
