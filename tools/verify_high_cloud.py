"""KIM 국지·KIM 전구·GFS 층별 운량을 GK2A 운정기압과 비교 (기상청 기관키·일반키가 있는 곳에서 직접 실행, 정기 작업 아님).

위성은 위에서 내려다본 구름 꼭대기만 보므로, 모델도 '위에서 보이는 구름'으로 바꿔 0.25° 칸 평균끼리 비교한다.
층 대응: 모델 400hPa 층은 425hPa 보다 높은 구름, 350 → 375, 300 → 325, 250 → 275.
"""
import concurrent.futures as cf
import datetime as dt
import io
import json
from pathlib import Path
import sys
import threading
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import column_grid as cg  # noqa: E402

WORK = Path("vhc")
LON, LAT = np.arange(124.5, 130.51, .25), np.arange(39, 32.99, -.25)
N = 25
UPPER = {400: 425, 350: 375, 300: 325, 250: 275}
WINTER = [(dt.date(2026, 11, 23) + dt.timedelta(days=2 * i)).strftime("%Y%m%d00") for i in range(15)]
SUMMER = [(dt.date(2026, 7, 3) + dt.timedelta(days=5 * i)).strftime("%Y%m%d00") for i in range(8)]
STEPS = (6, 12, 18, 24)
AWS = "https://noaa-gfs-bdp-pds.s3.amazonaws.com"
loc = threading.local()


def out(*a):
    import sslfix
    print("[vhc]", *(sslfix.redact_secrets(str(x)) for x in a), flush=True)


def binner(lon, lat):
    """화소 → 가장 가까운 0.25° 칸. 돌려준 함수는 칸 평균(결측 제외)."""
    i, j = np.rint((lon - LON[0]) / .25).astype(int), np.rint((LAT[0] - lat) / .25).astype(int)
    ok = (i >= 0) & (i < N) & (j >= 0) & (j < N)
    c = np.where(ok, j * N + i, N * N).ravel()

    def mean(a):
        a = np.asarray(a, float).ravel()
        g = np.isfinite(a)
        n = np.bincount(c[g], minlength=N * N + 1)[:-1]
        with np.errstate(invalid="ignore", divide="ignore"):
            return (np.bincount(c[g], a[g], N * N + 1)[:-1] / np.where(n, n, np.nan)).reshape(N, N)
    return mean


def seen(cc, mean):
    """{층: 0~1 운량} → 위에서 보이는 구름 (칸 평균, 0~1)."""
    top = lambda f: np.max([np.clip(v, 0, 1) for lv, v in cc.items() if f(lv)], 0)
    h, m, l = top(lambda p: p <= 400), top(lambda p: 425 < p < 675), top(lambda p: p >= 675)
    o = {f"u{p}": mean(top(lambda lv, p=p: lv <= p)) for p in UPPER}
    o.update(H=mean(h), M=mean((1 - h) * m), L=mean((1 - h) * (1 - m) * l))
    return o


def sess():
    if not hasattr(loc, "s"):
        loc.s = requests.Session()
    return loc.s


# ── 수신 ──
def kiml(run, st, k, key, grid, ex):
    jobs = [("P", "CLDFRA", lv) for lv in cg.KIM_LEVELS] + [("P", n, lv) for n in ("QICE", "QSNOW") for lv in cg.LOCAL_THIN_LEVELS] + [("U", "HCLD", 0), ("U", "OLR", 0)]
    r = list(ex.map(lambda j: grid.regrid(np.array(cg._get_local(sess(), k, key, run, st, *j)), cg.LOCAL_FINE), jobs))
    f = {j[1:]: a for j, a in zip(jobs, r)}
    lo, la = np.meshgrid(np.linspace(124.5, 130.5, 301), np.linspace(39, 33, 301))
    mean = binner(lo, la)
    o = seen({lv: f["CLDFRA", lv] for lv in cg.KIM_LEVELS}, mean)
    dp = {lv: 5000.0 for lv in cg.LOCAL_THIN_LEVELS}
    tau = sum((np.maximum(f["QICE", lv], 0) * 37.5 + np.maximum(f["QSNOW", lv], 0) * 12.5) * dp[lv] / 9.80665 for lv in cg.LOCAL_THIN_LEVELS if lv <= 400)
    o.update(HCLD=mean(f["HCLD", 0]), olr=mean(f["OLR", 0]), tau=mean(tau), t003=mean(tau > .03), t01=mean(tau > .1), t03=mean(tau > .3))
    empty = (np.max([f["CLDFRA", lv] for lv in (250, 200)], 0) > .5) & (np.max([f["CLDFRA", lv] for lv in (300, 350, 400)], 0) < .1)
    o["only250"] = mean(empty)
    return o


def kimg(run, st, k, key, sub, ex):
    r = list(ex.map(lambda lv: k._get(sess(), key, sub, run, st, "cld", "P", lv)[0][::-1], cg.KIM_LEVELS))
    ny, nx = r[0].shape
    lo, la = np.meshgrid(np.linspace(cg.LON_MIN, cg.LON_MAX, nx), np.linspace(cg.LAT_MAX, cg.LAT_MIN, ny))
    return seen(dict(zip(cg.KIM_LEVELS, r)), binner(lo, la))


def gfs(run, st, ex):
    import eccodes as ec
    url = f"{AWS}/gfs.{run[:8]}/{run[8:]}/atmos/gfs.t{run[8:]}z.pgrb2.0p25.f{st:03d}"
    r = sess().get(url + ".idx", timeout=60)
    r.raise_for_status()
    rows = [x.split(":") for x in r.text.strip().splitlines()]
    want = []
    for i, w in enumerate(rows):
        if w[3] == "TCDC" and w[4].endswith(" mb") and w[4][:-3].isdigit() and int(w[4][:-3]) in cg.GFS_LEVELS:
            want.append((int(w[4][:-3]), int(w[1]), int(rows[i + 1][1]) - 1))

    def one(q):
        lv, a, b = q
        for t in range(3):
            c = sess().get(url, headers={"Range": f"bytes={a}-{b}"}, timeout=60)
            if c.status_code == 206 and c.content[:4] == b"GRIB":
                break
            time.sleep(1 + t)
        h = ec.codes_new_from_message(c.content)
        v = ec.codes_get_values(h).reshape(721, 1440)
        ec.codes_release(h)
        return lv, v[204:229, 498:523] / 100      # 90N 부터 0.25°: 39N=204, 124.5E=498
    cc = dict(ex.map(one, want))
    if not {400, 350, 300, 250} <= set(cc):
        raise ValueError(f"GFS 층 부족 {sorted(cc)}")
    return seen(cc, binner(*np.meshgrid(LON, LAT)))


SAT = {}


def sat(stamp):
    """정시 스캔이 없으면 앞뒤 20분 안의 스캔 (겨울 06UTC 정시는 자료가 없는 날이 많다)."""
    t0 = dt.datetime.strptime(stamp, "%Y%m%d%H%M")
    for i, m in enumerate((0, -10, 10, -20, 20)):
        try:
            o = sat_scan((t0 + dt.timedelta(minutes=m)).strftime("%Y%m%d%H%M"))
            o["shift"] = float(m)
            return o
        except ValueError as e:
            last = e
    raise last


def sat_scan(stamp):
    import h5py
    import pyproj
    import fetch_gk2a as g
    f = {}
    for prod, names in (("CTPS", ("CTP", "CTPS_flag", "CLD_EMIS_11")), ("CLD", ("CLD",)), ("LWRAD", ("OLR",))):
        for t in range(2):
            r = requests.get(f"{g.HOST}/LE2/{prod}/KO/data", params={"date": stamp, "authKey": g._key()}, timeout=(15, 120))
            if r.content[:4] == b"\x89HDF":
                break
            if r.status_code == 404:
                raise ValueError(f"{prod} {stamp} 없음")
            time.sleep(3)
        else:
            raise ValueError(f"{prod} {stamp} 없음")
        h = h5py.File(io.BytesIO(r.content), "r")
        f.update({n: h[n][()] for n in names})
    if "mean" not in SAT:
        x = -899000 + 2000.0 * np.arange(900)
        X, Y = np.meshgrid(x, -x)
        lo, la = pyproj.Transformer.from_crs("+proj=lcc +lat_1=30 +lat_2=60 +lat_0=38 +lon_0=126 +a=6378137 +b=6356752.3 +units=m", "EPSG:4326", always_xy=True).transform(X, Y)
        SAT["mean"] = binner(lo, la)
    mean, p, cld = SAT["mean"], f["CTP"] / 100.0, f["CLD"]
    cloudy = cld <= 1                                # 0 구름, 1 구름 가능, 2 맑음
    has = cloudy & (p > 50) & (p < 1050)
    known = has | (cld == 2)
    q = lambda c: mean(np.where(known, c & has, np.nan))
    em = np.where(f["CLD_EMIS_11"] == 65535, np.nan, f["CLD_EMIS_11"] / 100.0)
    olr = np.where(f["OLR"] == 65535, np.nan, f["OLR"] / 10.0)
    o = {f"u{k_}": q(p < v) for k_, v in UPPER.items()}
    o.update(H=q(p < 425), M=q((p >= 425) & (p < 675)), L=q(p >= 675), known=mean(known), prob=mean(cld == 1), olr=mean(olr),
             em=mean(np.where(has & (p < 425), em, np.nan)), good=mean(np.where(has, f["CTPS_flag"] == 0, np.nan)))
    fine = has & (f["CTPS_flag"] == 0) & (cld == 0)       # 확실한 구름·양호 품질만
    kn = fine | (cld == 2)
    o.update({n: mean(np.where(kn, fine & (p < v), np.nan)) for n, v in (("g400", 425), ("g350", 375), ("g300", 325))}, gknown=mean(kn), clear=mean(cld == 2))
    e = em[has & (p < 425)]
    o["emh"] = np.histogram(e[np.isfinite(e)], np.linspace(0, 1.1, 12))[0].astype(float)
    return o


def collect(t_end):
    import fetch_kim_nc as k
    key, grid = k._auth_key(), cg.LocalGrid()
    sub = k.sub_box(cg.LON_MIN, cg.LON_MAX, cg.LAT_MIN, cg.LAT_MAX)
    WORK.mkdir(exist_ok=True)
    fails = {}
    with cf.ThreadPoolExecutor(3) as ex, cf.ThreadPoolExecutor(8) as fast:
        for run in WINTER[::-1] + SUMMER:
            if time.time() > t_end:
                out("시간 상한 —", run, "부터 생략")
                break
            for st in STEPS:
                v = (dt.datetime.strptime(run, "%Y%m%d%H") + dt.timedelta(hours=st)).strftime("%Y%m%d%H00")
                for nm, fn in (("SATB", lambda: sat(v)), ("KIML", lambda: kiml(run, st, k, key, grid, ex)), ("KIM", lambda: kimg(run, st, k, key, sub, ex)), ("GFS", lambda: gfs(run, st, fast))):
                    p = WORK / f"{nm}_{run}_{st:02d}.npz"
                    if p.exists() or fails.get((nm, run), 0) > 3:
                        continue
                    try:
                        for wait in (20, 60, 0) if nm == "SATB" else (0,):    # 위성 서버는 접속이 잠깐씩 끊긴다
                            try:
                                o = fn()
                                break
                            except requests.RequestException:
                                if not wait:
                                    raise
                                time.sleep(wait)
                        np.savez_compressed(p, **o)
                        if nm == "SATB":
                            time.sleep(1.5)
                    except Exception as e:             # noqa: BLE001
                        fails[nm, run] = fails.get((nm, run), 0) + 1
                        out("실패", nm, run, st, type(e).__name__, str(e)[:110])
    out("수신 끝", {nm: len(list(WORK.glob(nm + "_*.npz"))) for nm in ("SATB", "KIML", "KIM", "GFS")})


# ── 분석 ──
MODELS = ("KIML", "KIM", "GFS")


def load():
    cs = []
    for p in sorted(WORK.glob("SATB_*.npz")):
        tag = p.stem[5:]
        if all((WORK / f"{m}_{tag}.npz").exists() for m in MODELS):
            c = {m: dict(np.load(WORK / f"{'SATB' if m == 'GK2A' else m}_{tag}.npz")) for m in ("GK2A",) + MODELS}
            c["run"], c["step"] = tag[:10], int(tag[11:])
            cs.append(c)
    return cs


def stack(cs, m, n):
    """가장자리 칸은 자료가 반만 있어 뺀다. 위성 판정 비율이 낮은 칸도 뺀다."""
    a = np.stack([c[m][n] for c in cs])[:, 1:-1, 1:-1]
    ok = np.stack([c["GK2A"]["known"] for c in cs])[:, 1:-1, 1:-1] > .7
    return np.where(ok, a, np.nan)


def corr(a, b):
    g = np.isfinite(a) & np.isfinite(b)
    return float(np.corrcoef(a[g], b[g])[0, 1]) if g.sum() > 9 and a[g].std() > 0 and b[g].std() > 0 else float("nan")


def score(o, f, th=.5):
    g = np.isfinite(o) & np.isfinite(f)
    O, F = o[g] >= th, f[g] >= th
    h, m, fa = (O & F).sum(), (O & ~F).sum(), (~O & F).sum()
    return h / max(h + m, 1), fa / max(h + fa, 1), h / max(h + m + fa, 1)


def report(cs, name):
    days = sorted({c["run"] for c in cs})
    out(f"===== {name}: {len(days)}일 {len(cs)}시각 =====")
    s = lambda n: stack(cs, "GK2A", n)
    out("위성: 판정된 화소", round(float(np.nanmean([c["GK2A"]["known"].mean() for c in cs])), 3), "운정 품질 양호", round(float(np.nanmean([np.nanmean(c["GK2A"]["good"]) for c in cs])), 3), "구름가능", round(float(np.nanmean([c["GK2A"]["prob"].mean() for c in cs])), 3))
    for n, t in (("u400", "425hPa 위"), ("u350", "375hPa 위"), ("u300", "325hPa 위"), ("u250", "275hPa 위"), ("M", "중층 꼭대기"), ("L", "하층 꼭대기")):
        o = s(n)
        row = [f"{t}: 위성 {np.nanmean(o) * 100:.1f}%"]
        for m in MODELS:
            f = stack(cs, m, n)
            pod, far, csi = score(o, f)
            tm = corr(np.nanmean(o, (1, 2)), np.nanmean(f, (1, 2)))
            row.append(f"{m} {np.nanmean(np.where(np.isfinite(o), f, np.nan)) * 100:.1f}% r{corr(o, f):.2f} rt{tm:.2f} POD{pod:.2f} FAR{far:.2f} CSI{csi:.2f}")
        out(" | ".join(row))
    o = s("H")
    for n, t in (("H", "층별운량"), ("HCLD", "모델 상층운량"), ("t003", "얼음+눈 두께>0.03"), ("t01", ">0.1"), ("t03", ">0.3")):
        f = stack(cs, "KIML", n)
        pod, far, csi = score(o, f)
        out(f"국지 상층 [{t}]: {np.nanmean(f) * 100:.1f}% r{corr(o, f):.2f} POD{pod:.2f} FAR{far:.2f} CSI{csi:.2f}")
    em = s("em")
    for lo, hi in ((0, .3), (.3, .6), (.6, .9), (.9, 1.2)):
        g = (o >= .5) & (em >= lo) & (em < hi)
        if g.sum() > 20:
            out(f"위성 상층 ≥50% 칸 중 방출률 {lo}~{hi} (n={int(g.sum())}):", {m: f"{np.mean(stack(cs, m, 'H')[g] >= .5):.2f}" for m in MODELS}, "국지 얼음+눈 두께 중앙", round(float(np.median(stack(cs, "KIML", "tau")[g])), 3))
    hist = np.sum([c["GK2A"]["emh"] for c in cs], 0)
    out("상층운 화소 방출률 분포(0.1 간격)", np.round(hist / hist.sum(), 3).tolist())
    so, mo = s("olr"), stack(cs, "KIML", "olr")
    u = s("u350")
    for t, g in (("전체", np.isfinite(so)), ("위성 상층 없음(<5%)", o < .05), ("위성 375hPa 위 ≥80%", u >= .8), ("위성 맑음(<5%)", (o + s("M") + s("L")) < .05), ("위성≥80%인데 국지 상층<20%", (o >= .8) & (stack(cs, "KIML", "H") < .2)), ("위성·국지 모두 ≥80%", (o >= .8) & (stack(cs, "KIML", "H") >= .8))):
        g = g & np.isfinite(so) & np.isfinite(mo)
        if g.sum() > 20:
            out(f"OLR {t} (n={int(g.sum())}): 위성 {so[g].mean():.1f} 국지 {mo[g].mean():.1f} 차이 {(mo - so)[g].mean():+.1f}, r {corr(so[g], mo[g]):.2f}")
    x = stack(cs, "KIML", "only250") >= .5
    out("국지 250hPa 이상에만 운량 있는 칸", int(x.sum()), "→ 그때 위성 상층 비율", round(float(np.nanmean(o[x])), 2) if x.any() else None)
    out("위성 스캔 시각 차이(분)", {int(k): v for k, v in zip(*np.unique([float(c["GK2A"]["shift"]) for c in cs], return_counts=True))})
    # 위성 품질을 엄격히 잡았을 때
    gk = stack(cs, "GK2A", "gknown") > .5
    for n, u_ in (("g400", "u400"), ("g350", "u350"), ("g300", "u300")):
        og = np.where(gk, s(n), np.nan)
        row = [f"[양호 품질만] {u_} 위성 {np.nanmean(og) * 100:.1f}% (n={int(np.isfinite(og).sum())})"]
        for m in MODELS:
            f = stack(cs, m, u_)
            pod, far, csi = score(og, f)
            row.append(f"{m} {np.nanmean(np.where(np.isfinite(og), f, np.nan)) * 100:.1f}% r{corr(og, f):.2f} POD{pod:.2f} FAR{far:.2f} CSI{csi:.2f}")
        out(" | ".join(row))
    # 운정기압을 쓰지 않는 점검: 모델 상층운량과 위성 OLR
    out("상층운량과 위성 OLR 상관(음수일수록 좋음)", {f"{m} {n}": round(corr(so, stack(cs, m, n)), 2) for m in MODELS for n in ("u400", "u350", "u300")})
    clr = s("clear")
    for m in MODELS:
        f, d1, d2, w1, n1 = stack(cs, m, "u400"), [], [], [], 0
        for i in range(len(cs)):                      # 같은 시각 안에서만 비교
            ok_ = np.isfinite(so[i])
            a, b = ok_ & (clr[i] > .9) & (f[i] >= .8), ok_ & (clr[i] > .9) & (f[i] < .1)
            if a.sum() >= 5 and b.sum() >= 5:
                d1.append(so[i][a].mean() - so[i][b].mean()); n1 += int(a.sum())
            a, b = ok_ & (o[i] < .05) & (f[i] >= .8), ok_ & (o[i] < .05) & (f[i] < .1)
            if a.sum() >= 5 and b.sum() >= 5:
                d2.append(so[i][a].mean() - so[i][b].mean()); w1.append(int(a.sum()))
        out(f"{m} 상층 ≥80% 인데 위성은 — 맑음 판정: OLR 차 {np.mean(d1) if d1 else float('nan'):+.1f} ({len(d1)}시각 {n1}칸), 상층 없음 판정: {np.mean(d2) if d2 else float('nan'):+.1f} ({len(d2)}시각 {sum(w1)}칸)")
    for lo, hi in ((0, 140), (140, 170), (170, 200), (200, 230)):
        g = (so >= lo) & (so < hi)
        if g.sum() > 20:
            out(f"위성 OLR {lo}~{hi} (n={int(g.sum())}): 상층(425hPa 위) ≥50% 비율", {m: round(float(np.mean(stack(cs, m, "u400")[g] >= .5)), 2) for m in MODELS}, "위성", round(float(np.mean(o[g] >= .5)), 2), "국지 OLR", round(float(np.nanmean(mo[g])), 0))
        g = (mo >= lo) & (mo < hi)
        if g.sum() > 20:
            out(f"   국지 OLR {lo}~{hi} (n={int(g.sum())}) → 위성 OLR {np.nanmean(so[g]):.0f}")
    out("OLR 분포 (1·5·25·50%)", "위성", np.nanpercentile(so, (1, 5, 25, 50)).round().tolist(), "국지", np.nanpercentile(np.where(np.isfinite(so), mo, np.nan), (1, 5, 25, 50)).round().tolist())
    # 날짜 단위 재표집
    rng, idx = np.random.default_rng(1), {d: [i for i, c in enumerate(cs) if c["run"] == d] for d in days}
    B = {m: [] for m in MODELS}
    data = {n: (s(n), {m: stack(cs, m, n) for m in MODELS}) for n in ("u400", "u350", "u300")}
    for n, (ob, fs) in data.items():
        res = {m: [] for m in MODELS}
        for _ in range(500):
            pick = np.concatenate([idx[d] for d in rng.choice(days, len(days))])
            for m in MODELS:
                res[m].append((np.nanmean(fs[m][pick] - ob[pick]) * 100, corr(ob[pick], fs[m][pick]), score(ob[pick], fs[m][pick])[2]))
        A = {m: np.array(res[m]) for m in MODELS}
        out(f"{n} 95% 구간:", {m: " ".join(f"{t}[{a:.2f},{b:.2f}]" for t, (a, b) in zip(("편차%p", "r", "CSI"), np.nanpercentile(A[m], (2.5, 97.5), 0).T)) for m in MODELS}, "CSI 차이 국지-전구", np.round(np.nanpercentile(A["KIML"][:, 2] - A["KIM"][:, 2], (2.5, 97.5)), 2).tolist(), "국지-GFS", np.round(np.nanpercentile(A["KIML"][:, 2] - A["GFS"][:, 2], (2.5, 97.5)), 2).tolist())


def main():
    t0 = time.time()
    if "--analyze" not in sys.argv:
        collect(t0 + 2700)
    cs = load()
    w, s = [c for c in cs if c["run"] in WINTER], [c for c in cs if c["run"] in SUMMER]
    for name, x in (("겨울", w), ("여름", s)):
        if x:
            report(x, name)
            for t, y in (("낮(15시)", [c for c in x if c["step"] == 6]), ("밤(21·03시)", [c for c in x if c["step"] in (12, 18)])):
                o = stack(y, "GK2A", "u350")
                out(name, t, "375hPa 위 위성", round(float(np.nanmean(o)) * 100, 1), {m: f"{np.nanmean(stack(y, m, 'u350')) * 100:.1f}% r{corr(o, stack(y, m, 'u350')):.2f}" for m in MODELS})
    for c in cs:
        out("시각", c["run"], c["step"], json.dumps({m: [round(float(np.nanmean(c[m][n][1:-1, 1:-1])) * 100) for n in ("u400", "u350", "u300", "M", "L")] for m in ("GK2A",) + MODELS}))
    out(f"소요 {time.time() - t0:.0f}초")


if __name__ == "__main__":
    main()
