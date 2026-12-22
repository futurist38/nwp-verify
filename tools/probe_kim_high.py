"""임시 점검(2026-12-22): KIM 국지 상층운을 볼 변수 확인(층별 운량 CLDFRA, 상대습도, 싸락눈, 대기상단 장파). 확인 후 삭제한다."""
import concurrent.futures as cf
from pathlib import Path
import struct
import sys
import threading
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import column_grid as cg  # noqa: E402
import fetch_kim_nc as k  # noqa: E402

KEY, S, RUN = k._auth_key(), requests.Session(), "2026122206"


def small(name, data="U", level=0, group="KIML", nwp="L010", sub="560,740,620,800", hf=12):
    q = dict(group=group, nwp=nwp, data=data, name=name, level=level, map="S", sub=sub, tmfc=RUN, hf=hf, disp="B", help=0, authKey=KEY)
    try:
        b = S.get(k.API, params=q, timeout=(15, 60)).content
    except requests.RequestException as e:
        return "오류 " + k._redact(e, KEY)[:80]
    if len(b) >= 12:
        nx, ny = struct.unpack_from("<ii", b)
        if 0 < nx < 5000 and 0 < ny < 5000 and len(b) == 8 + 4 * nx * ny:
            a = np.frombuffer(b, "<f4", offset=8)
            return f"있음 {nx}x{ny} 최소 {a.min():.5g} 평균 {a.mean():.5g} 최대 {a.max():.5g}"
    return "없음 " + k._redact(" ".join(b[:300].decode("euc-kr", "replace").split()), KEY)[:90]


for n in ("OLR", "NLWRT_TOA", "LWUPT", "LWUPTOA", "LWTOA", "RLUT", "NLWT", "LWNT", "SWUPT", "SWDOWN", "TCLD", "HCLD", "CLDT", "CLDTOP", "CTOPH", "CTP", "CTT", "PWAT", "TPW", "TCOLI", "TCOLS", "TCOLC", "TCOLG", "TCOLR", "IWP", "LWP"):
    print("[high] 국지 단일면", n, small(n), flush=True)
for n in ("CLDFRA", "QGRAUP", "QG", "RH", "QVAPOR", "QV", "Q", "NCLOUD", "QNICE", "RE_ICE", "RE_CLOUD", "RE_SNOW", "QHAIL"):
    print("[high] 국지 등압면 400", n, small(n, "P", 400), flush=True)
for n in ("CLDFRA", "QICE", "QSNOW", "QGRAUP", "RH"):
    for lv in (400, 300, 250):
        print("[high] 지역", n, lv, small(n, "P", lv, "KIMR", "R030", "400,300,650,550"), flush=True)
for n in ("olr", "rlut", "lwtoa", "lwupt", "lwut", "lwuptoa", "ulwrf", "ttr", "nlwrt", "nlwt", "cldtop", "cldbot", "ctp", "ctt", "pwat", "tpw"):
    print("[high] 전구 단일면", n, small(n, "U", 0, "KIMG", "NE57", "1513,1513,1520,1520"), flush=True)

grid, loc, got, t0 = cg.LocalGrid(), threading.local(), {}, time.time()
jobs = [("CLDFRA", lv, st) for st in (12, 24, 30, 42) for lv in cg.KIM_LEVELS] + [("RH", lv, st) for st in (12, 24, 30, 42) for lv in cg.KIM_LEVELS if lv <= 500]


def work(j):
    if not hasattr(loc, "s"):
        loc.s = requests.Session()
    a = cg._get_local(loc.s, k, KEY, RUN, j[2], "P", j[0], j[1])
    got["%s_%d_%d" % j] = grid.regrid(np.array(a), cg.LOCAL_FINE).astype("f4")


bad = 0
with cf.ThreadPoolExecutor(3) as ex:
    fs = {ex.submit(work, j): j for j in jobs}
    for f in cf.as_completed(fs):
        if f.exception():
            bad += 1
            if bad <= 3:
                print("[high] 실패", k._redact(f.exception(), KEY)[:120], flush=True)
Path("probe").mkdir(exist_ok=True)
np.savez_compressed("probe/high.npz", **{n: a.astype("f2") for n, a in got.items()})
print(f"[high] 층별 {len(got)}/{len(jobs)} ({time.time() - t0:.0f}초)", flush=True)
