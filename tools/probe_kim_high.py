"""임시 점검(2026-12-22): KIM 국지 상층운을 볼 변수 확인(층별 운량 CLDFRA, 상대습도, 싸락눈, 대기상단 장파). 확인 후 삭제한다."""
import concurrent.futures as cf
import gzip
from pathlib import Path
import sys
import threading
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import column_grid as cg  # noqa: E402
import fetch_kim_nc as k  # noqa: E402

KEY, S, RUN = k._auth_key(), requests.Session(), "2026122206"


grid, loc, got, t0 = cg.LocalGrid(), threading.local(), {}, time.time()
jobs = [("CLDFRA", lv, st) for st in (12, 24, 30, 42) for lv in cg.KIM_LEVELS] + [("RH", lv, st) for st in (12, 24, 30, 42) for lv in cg.KIM_LEVELS if lv <= 500] + [("OLR", 0, st) for st in (12, 24, 30, 42)]


def work(j):
    if not hasattr(loc, "s"):
        loc.s = requests.Session()
    a = cg._get_local(loc.s, k, KEY, RUN, j[2], "U" if j[0] == "OLR" else "P", j[0], j[1])
    got["%s_%d_%d" % j] = grid.regrid(np.array(a), cg.LOCAL_FINE).astype("f4")


bad = 0
with cf.ThreadPoolExecutor(3) as ex:
    fs = {ex.submit(work, j): j for j in jobs}
    for f in cf.as_completed(fs):
        if f.exception():
            bad += 1
            if bad <= 3:
                print("[high] 실패", k._redact(f.exception(), KEY)[:120], flush=True)
print(f"[high] 층별 {len(got)}/{len(jobs)} ({time.time() - t0:.0f}초)", flush=True)

L, ST = cg.KIM_LEVELS, (12, 24, 30, 42)


def frame(step):
    d = Path(sys.argv[1] if len(sys.argv) > 1 else "column") / f"kiml_{RUN}"
    meta = cg.read_run(d)
    raw = np.frombuffer(gzip.decompress((d / meta["steps"][str(step)]["file"]).read_bytes()), "u1")
    o, i = {}, 0
    for q in meta["planes"]:
        n = q["nx"] * q["ny"]
        o[q["name"], q["level"]] = cg.decode(q, raw[i:i + n].reshape(q["ny"], q["nx"]))
        i += n
    return o


F = {s: frame(s) for s in ST}


def out(*a):
    print("[high]", *a, flush=True)


def blk(a):
    return a[:300, :300].reshape(60, 5, 60, 5).mean((1, 3))


def corr(a, b):
    return round(float(np.corrcoef(a, b)[0, 1]), 3)


C = {l: np.stack([got[f"CLDFRA_{l}_{s}"] for s in ST]) for l in L}
W = {(n, l): np.stack([F[s][n, l] for s in ST]) * 1000 for l in L for n in ("clw", "ice", "snow")}
out("hPa | CLDFRA 평균% (30%초과 면적%) | 그곳의 물 빙정 눈 mg/kg | RH 그곳/전체")
for l in L:
    m = C[l] > .3
    rh = np.stack([got[f"RH_{l}_{s}"] for s in ST]) if l <= 500 else None
    v = [float(W[n, l][m].mean()) if m.any() else 0 for n in ("clw", "ice", "snow")]
    out(f"{l:5d} | {C[l].mean() * 100:5.1f} ({m.mean() * 100:5.1f}) | {v[0]:7.3f} {v[1]:7.3f} {v[2]:7.3f} |", "" if rh is None else f"{rh[m].mean() if m.any() else 0:5.1f} / {rh.mean():5.1f}")
top = {}
for nm, ok, k_ in (("하층", lambda l: l >= 680, "lcc"), ("중층", lambda l: 440 <= l < 680, "mcc"), ("상층", lambda l: l < 440, "hcc")):
    lv = [l for l in L if ok(l)]
    cm = np.max([C[l] for l in lv], 0) * 100
    wm = (np.max([W["clw", l] + W["ice", l] + W["snow", l] for l in lv], 0) > 1) * 100.0
    t = np.stack([F[s][k_, 0][:60, :60] for s in ST]).ravel()
    A, B = (np.stack([blk(x) for x in y]).ravel() for y in (cm, wm))
    top[k_] = (t, A)
    out(nm, f"모델운량 {t.mean():.1f} | CLDFRA 최대 {A.mean():.1f} 상관 {corr(t, A)} | 물질>1mg/kg {B.mean():.1f} 상관 {corr(t, B)}")
olr = np.stack([blk(got[f"OLR_0_{s}"]) for s in ST]).ravel()
hi, mi, lo = (top[n][0] for n in ("hcc", "mcc", "lcc"))
out("OLR 범위", [round(float(x), 1) for x in np.percentile(olr, (1, 25, 50, 75, 99))], "HCLD 상관", corr(olr, hi), "MCLD", corr(olr, mi))
for a, b, m in (("맑음", "", (hi < 5) & (mi < 5) & (lo < 5)), ("하층만", "", (hi < 5) & (mi < 5) & (lo > 80)), ("중층 있음", "상층 없음", (hi < 5) & (mi > 80)), ("상층만", "중하층 없음", (hi > 80) & (mi < 5) & (lo < 5)), ("상층", "중층 없음", (hi > 80) & (mi < 5)), ("상층+중층", "", (hi > 80) & (mi > 80))):
    if m.sum():
        out(f"OLR {a} {b}: {olr[m].mean():.1f} ± {olr[m].std():.1f} W/m2 (n={int(m.sum())})")
hs = np.stack([blk(np.sum([W["ice", l] + W["snow", l] for l in L if l < 440], 0)[i]) for i in range(len(ST))]).ravel()
for lo_, hi_ in ((-1, 10), (10, 40), (40, 70), (70, 95), (95, 101)):
    m = (hi > lo_) & (hi <= hi_) & (mi < 10)
    if m.sum():
        out(f"중층 없음·상층운량 {max(lo_, 0)}~{min(hi_, 100)}%: OLR {olr[m].mean():.1f}, 상층 얼음+눈 합 {hs[m].mean():.3f} mg/kg (n={int(m.sum())})")
for s in ST:
    t, a = F[s]["hcc", 0][:60, :60].ravel(), np.max([blk(got[f"CLDFRA_{l}_{s}"]) for l in L if l < 440], 0).ravel() * 100
    out(f"+{s}h 상층 모델운량 {t.mean():.1f}, CLDFRA {a.mean():.1f}, 상관 {corr(t, a)}")
