"""3D 기상장 β 가 그리는 구름 두께(광학두께)를 낮 시간 GK2A 구름 광학두께(DCOEW/COT)와 비교. 직접 실행용, 정기 작업 아님.

칸 평균은 광학두께가 아니라 구름 반사도 A = 0.15τ/(2+0.15τ) 로 낸다. 두꺼운 화소 몇 개에 평균이 끌려가지 않고 일사 감소와 가깝다.
모델 광학두께는 화면과 같은 계수: 물 0.15, 얼음 0.0375, 눈 0.0125 m²/g. KIM 전구는 층별 운량 × 기온별 진하기.
"""
import concurrent.futures as cf
import datetime as dt
import io
from pathlib import Path
import sys
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_high_cloud as h  # noqa: E402
from verify_high_cloud import LAT, LON, binner, cg, corr, out, score, sess  # noqa: E402

WORK = Path("vct")
day = lambda y, m, d, n, step: [(dt.date(y, m, d) + dt.timedelta(days=step * i)).strftime("%Y%m%d00") for i in range(n)]
SEASONS = {"겨울": (day(2026, 11, 23, 15, 2), (3, 27)), "여름": (day(2026, 7, 3, 8, 5), (3, 6, 27, 30)), "가을": (day(2026, 10, 2, 7, 4), (3, 27))}   # 기상청 예보는 최근 180일만 조회돼 봄은 없다
MULT = (.25, .5, 1, 2, 4, 8)
MODELS = ("KIML", "KIM", "GFS")
alb = lambda t: .15 * t / (2 + .15 * t)
inv = lambda a: 2 * a / (.15 * (1 - a))


def layers(levels):
    """층별 기압 두께(Pa)."""
    p = np.array(levels, float)
    e = np.concatenate([[p[0] + 12.5], (p[1:] + p[:-1]) / 2, [p[-1] - 25]])
    return dict(zip(levels, (e[:-1] - e[1:]) * 100))


def pack(tau, mean, name="A"):
    return {f"{name}{m}": mean(alb(tau * m)) for m in MULT}


def kiml(run, st, k, key, grid, ex):
    jobs = [("P", "QCLOUD", lv) for lv in cg.KIM_LEVELS if lv >= 300] + [("P", n, lv) for lv in cg.KIM_LEVELS if lv <= 925 for n in ("QICE", "QSNOW")]
    jobs += [("P", "CLDFRA", lv) for lv in cg.LOCAL_THIN_LEVELS] + [("U", n, 0) for n in ("LCLD", "MCLD", "HCLD")]
    f = {j[1:]: a for j, a in zip(jobs, ex.map(lambda j: np.maximum(grid.regrid(np.array(cg._get_local(sess(), k, key, run, st, *j)), cg.LOCAL_FINE), 0), jobs))}
    mean = binner(*np.meshgrid(np.linspace(124.5, 130.5, 301), np.linspace(39, 33, 301)))
    dp, z = layers(cg.KIM_LEVELS), np.zeros((301, 301))
    w = {lv: (f.get(("QCLOUD", lv), z) * 150 + f.get(("QICE", lv), z) * 37.5, f.get(("QSNOW", lv), z) * 12.5) for lv in cg.KIM_LEVELS}
    path = {lv: dp[lv] / 9.80665 for lv in cg.KIM_LEVELS}
    liq = sum(w[lv][0] * path[lv] for lv in cg.KIM_LEVELS)
    full = sum((w[lv][0] + w[lv][1]) * path[lv] for lv in cg.KIM_LEVELS)
    shown = 0
    for lv in cg.KIM_LEVELS:                       # 화면: 450hPa 위는 층별 운량 100% 인 곳이 적어도 0.6/km
        km = dp[lv] / 9.80665 / (lv * 100 / (287.05 * 245)) / 1000
        shown = shown + np.maximum((w[lv][0] + w[lv][1]) * path[lv], f.get(("CLDFRA", lv), z) * .6 * km)
    o = dict(pack(shown, mean), fixed=1.0)
    c = 1 - (1 - np.clip(f["LCLD", 0], 0, 1)) * (1 - np.clip(f["MCLD", 0], 0, 1)) * (1 - np.clip(f["HCLD", 0], 0, 1))
    o.update(nosnow=mean(alb(liq)), water=mean(alb(full)), cloud=mean(shown > .3), cover=mean(c), max=mean(np.max([np.clip(f[n, 0], 0, 1) for n in ("LCLD", "MCLD", "HCLD")], 0)))
    return o


def kimg(run, st, k, key, sub, ex):
    jobs = [("cld", lv) for lv in cg.KIM_LEVELS] + [("hgt", lv) for lv in cg.GH_LEVELS]
    f = {j: a for j, a in zip(jobs, ex.map(lambda j: k._get(sess(), key, sub, run, st, j[0], "P", j[1])[0][::-1], jobs))}
    ny, nx = f["cld", 850].shape
    mean = binner(*np.meshgrid(np.linspace(cg.LON_MIN, cg.LON_MAX, nx), np.linspace(cg.LAT_MAX, cg.LAT_MIN, ny)))
    lnp = -np.log(np.array(cg.GH_LEVELS, float))
    tm = [9.80665 * (f["hgt", b] - f["hgt", a]) / (287.05 * (lnp[i + 1] - lnp[i])) - 273.15 for i, (a, b) in enumerate(zip(cg.GH_LEVELS, cg.GH_LEVELS[1:]))]
    mid, dp, tau = (lnp[1:] + lnp[:-1]) / 2, layers(cg.KIM_LEVELS), 0
    top = []
    for lv in cg.KIM_LEVELS:
        x = np.clip(-np.log(lv), mid[0], mid[-1])
        i = min(int(np.searchsorted(mid, x, "right")) - 1, len(mid) - 2)
        q = (x - mid[i]) / (mid[i + 1] - mid[i])
        t = tm[i] * (1 - q) + tm[i + 1] * q
        cc = np.clip(f["cld", lv], 0, 1)
        tau = tau + cc * np.interp(t, [-55, -40, -20, 0], [.25, .6, 3, 8]) * dp[lv] / 9.80665 / (lv * 100 / (287.05 * (t + 273.15))) / 1000
        top.append(cc)
    o = pack(tau, mean)
    o.update(cloud=mean(tau > .3), cover=mean(np.max(top, 0)), max=mean(np.max(top, 0)))
    return o


def gfs(run, st, ex):
    import eccodes as ec
    url = f"{h.AWS}/gfs.{run[:8]}/{run[8:]}/atmos/gfs.t{run[8:]}z.pgrb2.0p25.f{st:03d}"
    r = sess().get(url + ".idx", timeout=60)
    r.raise_for_status()
    rows = [x.split(":") for x in r.text.strip().splitlines()]
    want = [((w[3], int(w[4][:-3])), int(w[1]), int(rows[i + 1][1]) - 1) for i, w in enumerate(rows)
            if w[3] in ("TCDC", "CLMR", "ICMR", "SNMR") and w[4].endswith(" mb") and w[4][:-3].isdigit() and int(w[4][:-3]) in cg.GFS_LEVELS]

    def one(q):
        for t in range(3):
            c = sess().get(url, headers={"Range": f"bytes={q[1]}-{q[2]}"}, timeout=60)
            if c.status_code == 206 and c.content[:4] == b"GRIB":
                break
            time.sleep(1 + t)
        m = ec.codes_new_from_message(c.content)
        v = ec.codes_get_values(m).reshape(721, 1440)[204:229, 498:523]
        ec.codes_release(m)
        return q[0], np.maximum(v, 0)
    f = dict(ex.map(one, want))
    lv = sorted({q[1] for q in f if q[0] == "CLMR"}, reverse=True)
    if len(lv) < 15:
        raise ValueError(f"GFS 층 부족 {lv}")
    dp, z, mean = layers(lv), np.zeros((25, 25)), binner(*np.meshgrid(LON, LAT))
    tau = sum((f["CLMR", p] * 150 + f.get(("ICMR", p), z) * 37.5) * dp[p] / 9.80665 for p in lv)
    snow = sum(f.get(("SNMR", p), z) * 12.5 * dp[p] / 9.80665 for p in lv)
    top = np.max([f["TCDC", p] for p in cg.GFS_LEVELS if ("TCDC", p) in f], 0) / 100
    o = pack(tau, mean)
    o.update(withsnow=mean(alb(tau + snow)), cloud=mean(tau > .3), cover=mean(top), max=mean(top))
    return o


def sat_scan(stamp):
    import h5py
    import fetch_gk2a as g
    import pyproj
    f = {}
    for prod, names in (("DCOEW", ("COT", "DCOEW_DQF")), ("CLD", ("CLD",)), ("CTPS", ("CTP",))):
        r = requests.get(f"{g.HOST}/LE2/{prod}/KO/data", params={"date": stamp, "authKey": g._key()}, timeout=(15, 120))
        if r.content[:4] != b"\x89HDF":
            raise ValueError(f"{prod} {stamp} 없음 {r.status_code}")
        d = h5py.File(io.BytesIO(r.content), "r")
        f.update({n: d[n][()] for n in names})
        time.sleep(.5)
    if "mean" not in h.SAT:
        x = -899000 + 2000.0 * np.arange(900)
        X, Y = np.meshgrid(x, -x)
        h.SAT["mean"] = binner(*pyproj.Transformer.from_crs("+proj=lcc +lat_1=30 +lat_2=60 +lat_0=38 +lon_0=126 +a=6378137 +b=6356752.3 +units=m", "EPSG:4326", always_xy=True).transform(X, Y))
    mean, q, cld, p = h.SAT["mean"], f["DCOEW_DQF"], f["CLD"], f["CTP"] / 100.0
    raw = np.where(f["COT"] == 65535, np.nan, f["COT"] / 100.0)
    good = np.isfinite(raw) & (cld <= 1) & (q <= 1)
    tau = np.where(cld == 2, 0.0, np.where(good, raw, np.nan))
    a = alb(tau)
    has = good & (p > 50) & (p < 1050)
    o = dict(A=mean(a), known=mean(np.isfinite(tau)), deg=mean(np.where(good, q == 1, np.nan)), cloudy=mean(cld <= 1), sure=mean(cld == 0), cloud=mean(np.where(np.isfinite(tau), tau > .3, np.nan)),
             high=mean(has & (p < 425)), mid=mean(has & (p >= 425) & (p < 675)), low=mean(has & (p >= 675)),
             Ast=mean(np.where(cld == 1, 0.0, a)))
    ins = has & (cld == 0)
    o["pct"] = np.nanpercentile(raw[good], (5, 25, 50, 75, 95)) if good.any() else np.full(5, np.nan)
    o["dqf"] = np.bincount(q[cld <= 1].ravel(), minlength=256)[:10].astype(float)
    o["snow"] = float(ins.mean())
    return o


def sat(stamp):
    t0, last = dt.datetime.strptime(stamp, "%Y%m%d%H%M"), None
    for m in (0, -10, 10, -20, 20):
        try:
            return dict(sat_scan((t0 + dt.timedelta(minutes=m)).strftime("%Y%m%d%H%M")), shift=float(m))
        except ValueError as e:
            last = e
    raise last


def collect(t_end):
    import fetch_kim_nc as k
    key, grid = k._auth_key(), cg.LocalGrid()
    sub = k.sub_box(cg.LON_MIN, cg.LON_MAX, cg.LAT_MIN, cg.LAT_MAX)
    WORK.mkdir(exist_ok=True)
    for p in WORK.glob("KIML_20260[78]*.npz"):      # 2바이트 넘침을 고치기 전에 받은 여름 자료는 버린다
        if "fixed" not in np.load(p):
            p.unlink()
    fails = {}
    todo = [(r, s) for n in SEASONS for r in SEASONS[n][0] for s in SEASONS[n][1]]
    with cf.ThreadPoolExecutor(3) as ex, cf.ThreadPoolExecutor(8) as fast:
        for run, st in todo:
            if time.time() > t_end:
                out("시간 상한 —", run, "부터 생략")
                break
            v = (dt.datetime.strptime(run, "%Y%m%d%H") + dt.timedelta(hours=st)).strftime("%Y%m%d%H00")
            for nm, fn in (("SAT", lambda: sat(v)), ("KIML", lambda: kiml(run, st, k, key, grid, ex)), ("KIM", lambda: kimg(run, st, k, key, sub, ex)), ("GFS", lambda: gfs(run, st, fast))):
                p = WORK / f"{nm}_{run}_{st:02d}.npz"
                if p.exists() or fails.get((nm, run), 0) > 3:
                    continue
                try:
                    for wait in (20, 60, 0) if nm == "SAT" else (0,):
                        try:
                            o = fn()
                            break
                        except requests.RequestException:
                            if not wait:
                                raise
                            time.sleep(wait)
                    np.savez_compressed(p, **o)
                except Exception as e:                 # noqa: BLE001
                    fails[nm, run] = fails.get((nm, run), 0) + 1
                    out("실패", nm, run, st, type(e).__name__, str(e)[:120])
    out("수신 끝", {nm: len(list(WORK.glob(nm + "_*.npz"))) for nm in ("SAT",) + MODELS}, "목표", len(todo))


def stack(cs, m, n):
    a = np.stack([c[m][n] for c in cs])[:, 1:-1, 1:-1]
    ok = np.stack([c["SAT"]["known"] for c in cs])[:, 1:-1, 1:-1] > .7
    return np.where(ok, a, np.nan)


def report(cs, name):
    o = stack(cs, "SAT", "A")
    runs = [c["run"] for c in cs]
    q = np.nansum([c["SAT"]["dqf"] for c in cs], 0)
    out(f"===== {name}: {len(set(runs))}런 {len(cs)}시각, 쓴 칸 {np.isfinite(o).mean():.2f} =====")
    out("위성: 구름 화소 품질(0 양호 1 저하 2 태양각 3 범위밖 …)", np.round(q / q.sum(), 3).tolist(), "구름 화소 광학두께 5·25·50·75·95%", np.round(np.nanmedian([c["SAT"]["pct"] for c in cs], 0), 1).tolist(), "시각차", sorted({float(c["SAT"]["shift"]) for c in cs}))
    tm = lambda a: np.nanmean(a, (1, 2))
    out(f"구름 반사도 평균 위성 {np.nanmean(o):.3f} (구름가능 제외 {np.nanmean(stack(cs, 'SAT', 'Ast')):.3f})")
    for m in MODELS:
        f = stack(cs, m, "A1")
        s = [score(o, f, float(alb(t))) for t in (3, 10, 23)]
        best = min(np.geomspace(.25, 8, 41), key=lambda x: abs(np.nanmean(at(cs, m, x)) - np.nanmean(o)))
        fb = at(cs, m, best)
        out(f"{m} 화면 두께: 평균 {np.nanmean(f):.3f} 편차 {np.nanmean(f - o):+.3f} 절대오차 {np.nanmean(abs(f - o)):.3f} r {corr(o, f):.2f} 시각평균r {corr(tm(o), tm(f)):.2f} | " +
            " ".join(f"τ≥{t}: POD{a[0]:.2f} FAR{a[1]:.2f} CSI{a[2]:.2f}" for t, a in zip((3, 10, 23), s)) + f" | 맞춤 배율 {best:.2f} → 절대오차 {np.nanmean(abs(fb - o)):.3f} r {corr(o, fb):.2f} CSI10 {score(o, fb, float(alb(10)))[2]:.2f}")
    for m, n in (("KIML", "nosnow"), ("KIML", "water"), ("GFS", "withsnow")):
        f = stack(cs, m, n)
        out(f"  {m} [{n}] 평균 {np.nanmean(f):.3f} r {corr(o, f):.2f} CSI10 {score(o, f, float(alb(10)))[2]:.2f}")
    c0, cs_ = stack(cs, "SAT", "cloudy"), stack(cs, "SAT", "sure")
    row = [f"구름 덮은 면적 위성 {np.nanmean(c0) * 100:.0f}% (확실 {np.nanmean(cs_) * 100:.0f}%, 두께>0.3 {np.nanmean(stack(cs, 'SAT', 'cloud')) * 100:.0f}%)"]
    for m in MODELS:
        f, g = stack(cs, m, "max"), stack(cs, m, "cloud")
        row.append(f"{m} 운량 {np.nanmean(f) * 100:.0f}% r{corr(c0, f):.2f} POD{score(c0, f)[0]:.2f} FAR{score(c0, f)[1]:.2f} CSI{score(c0, f)[2]:.2f} 두께>0.3 {np.nanmean(g) * 100:.0f}%")
    out(" | ".join(row))
    out("  확실한 구름만 기준", {m: "r{:.2f} POD{:.2f} FAR{:.2f} CSI{:.2f}".format(corr(cs_, stack(cs, m, "max")), *score(cs_, stack(cs, m, "max"))) for m in MODELS}, "시각평균 r", {m: round(corr(tm(cs_), tm(stack(cs, m, "max"))), 2) for m in MODELS})
    for n, t in (("low", "하층 꼭대기 ≥80%"), ("mid", "중층 꼭대기 ≥80%"), ("high", "상층 꼭대기 ≥80%")):
        g = (stack(cs, "SAT", n) >= .8) & np.isfinite(o)
        g2 = g & (cs_ >= .8)
        if g2.sum() > 40:
            out(f"위성 {t} 중 확실한 구름 (n={int(g2.sum())}): 두께 위성 {inv(o[g2].mean()):.1f}", {m: f"{inv(stack(cs, m, 'A1')[g2].mean()):.1f} 있음 {np.mean(stack(cs, m, 'max')[g2] >= .5):.2f}" for m in MODELS})
        if g.sum() > 40:
            out(f"위성 {t} (n={int(g.sum())}): 반사도→두께 위성 {inv(o[g].mean()):.1f}", {m: f"{inv(stack(cs, m, 'A1')[g].mean()):.1f} (구름 있음 {np.mean(stack(cs, m, 'max')[g] >= .5):.2f}, r {corr(o[g], stack(cs, m, 'A1')[g]):.2f})" for m in MODELS})
    d = sorted(set(runs))
    rng, idx = np.random.default_rng(1), {x: [i for i, r in enumerate(runs) if r == x] for x in d}
    F, res = {m: stack(cs, m, "A1") for m in MODELS}, []
    for _ in range(400):
        p = np.concatenate([idx[x] for x in rng.choice(d, len(d))])
        res.append([v for m in MODELS for v in (np.nanmean(F[m][p] - o[p]), corr(o[p], F[m][p]), score(o[p], F[m][p], float(alb(10)))[2])])
    a = np.nanpercentile(res, (2.5, 97.5), 0).round(3)
    out("95% 구간(편차, r, CSI10)", {m: [a[:, 3 * i + j].tolist() for j in range(3)] for i, m in enumerate(MODELS)})
    a = np.array(res)
    out("  r 차이 국지-전구", np.nanpercentile(a[:, 1] - a[:, 4], (2.5, 97.5)).round(2).tolist(), "국지-GFS", np.nanpercentile(a[:, 1] - a[:, 7], (2.5, 97.5)).round(2).tolist(), "전구-GFS", np.nanpercentile(a[:, 4] - a[:, 7], (2.5, 97.5)).round(2).tolist())


def at(cs, m, x):
    """배율 x 일 때의 칸 평균 반사도 (저장한 배율 사이는 로그 보간)."""
    A, l = np.stack([stack(cs, m, f"A{q}") for q in MULT]), np.log(x / MULT[0]) / np.log(2)
    i = min(int(l), len(MULT) - 2)
    return A[i] + (A[i + 1] - A[i]) * (l - i)


def main():
    t0 = time.time()
    if "--analyze" not in sys.argv:
        collect(t0 + 3000)
    cs = []
    for p in sorted(WORK.glob("SAT_*.npz")):
        tag = p.stem[4:]
        if all((WORK / f"{m}_{tag}.npz").exists() for m in MODELS):
            cs.append(dict({m: dict(np.load(WORK / f"{m}_{tag}.npz")) for m in ("SAT",) + MODELS}, run=tag[:10], step=int(tag[11:])))
    for name, (runs, _) in SEASONS.items():
        x = [c for c in cs if c["run"] in runs]
        if len(x) > 3:
            report(x, name)
    if cs:
        report(cs, "전체")
        for t, y in (("당일(+3·6h)", [c for c in cs if c["step"] < 12]), ("다음날(+27·30h)", [c for c in cs if c["step"] > 12])):
            o = stack(y, "SAT", "A")
            out(t, {m: f"편차 {np.nanmean(stack(y, m, 'A1') - o):+.3f} r {corr(o, stack(y, m, 'A1')):.2f}" for m in MODELS})
    out(f"소요 {time.time() - t0:.0f}초")


if __name__ == "__main__":
    main()
