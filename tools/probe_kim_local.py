"""임시 점검(2026-12-22): KIM 국지(L010) 수신 형식·변수 이름·속도 확인. 결과만 출력하고 확인 후 삭제한다."""
import concurrent.futures as cf
import datetime as dt
from pathlib import Path
import struct
import sys
import time

import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_kim_nc as k  # noqa: E402

KEY, S = k._auth_key(), requests.Session()
BOX = "405,225,1141,890"


def ask(name, run, data="P", level=850, hf=6, sub="589,769,592,772", group="KIML", nwp="L010", disp="B"):
    q = dict(group=group, nwp=nwp, data=data, name=name, level=level, map="S", sub=sub, tmfc=run, hf=hf, disp=disp, help=0 if disp == "B" else 1, authKey=KEY)
    t = time.time()
    try:
        r = S.get(k.API, params=q, timeout=(8, 90))
    except requests.RequestException as e:
        return None, f"오류 {k._redact(e, KEY)[:120]}", time.time() - t
    b = r.content
    if disp == "B" and len(b) >= 8:
        nx, ny = struct.unpack_from("<ii", b)
        if len(b) == 8 + 4 * nx * ny:
            a = np.frombuffer(b, "<f4", offset=8).reshape(ny, nx)
            return a, f"OK {nx}x{ny} 최소 {np.nanmin(a):.5g} 평균 {np.nanmean(a):.5g} 최대 {np.nanmax(a):.5g}", time.time() - t
    text = " ".join(b[:3000].decode("euc-kr", "replace").split())
    i = max(text.find("ERROR"), text.find("변수명"), 0)
    return None, f"HTTP {r.status_code} {len(b)}B {k._redact(text[i:i + 260], KEY)}", time.time() - t


def show(tag, *a, **kw):
    _, m, s = ask(*a, **kw)
    print(f"[probe] {tag} {a[0]} {kw}: {m} ({s:.1f}s)", flush=True)


now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=9)
run = now.strftime("%Y%m%d") + f"{now.hour // 6 * 6:02d}"
print("[probe] run", run)
for sub in ("1,1,2,2", "1176,1536,1177,1537", "300,1200,301,1201"):
    show("격자", "T", run, sub=sub, disp="A")
for hf in (0, 1, 3, 24, 48, 49, 51, 72):
    show("시각", "QCLOUD", run, hf=hf)
for lv in (1000, 975, 950, 875, 600, 200):
    show("층", "QICE", run, level=lv)
for n in ("HGT", "GHT", "Z", "GEOPT", "GPH", "ZG", "PH", "HEIGHT", "Height", "Z_P", "QRAIN", "QSNOW", "V", "W"):
    show("등압면", n, run)
show("등압면A", "HGT", run, disp="A")
for n in ("U10", "V10", "PSFC", "HGT", "SLP", "PSL", "MSLP", "SWDOWN", "GSW", "LCLD", "CLDL", "CLDFRL", "LWP", "TQC", "XLAT", "T2"):
    show("단일면", n, run, data="U", level=0)
for n in ("tqc", "tqi", "tqcld", "lwp", "iwp", "clwp", "ciwp", "cwp", "tclw", "tciw", "tcw", "tcwv", "pwat", "pw", "tqv", "cwat", "qcint", "cldwp", "lwpath", "ctop", "cbase"):
    show("전구 단일면", n, run, data="U", level=0, group="KIMG", nwp="NE57", sub="1513,1513,1514,1514")
t = time.time()
jobs = [("QCLOUD", 850), ("QCLOUD", 900), ("QCLOUD", 925), ("QICE", 500), ("QICE", 400), ("QICE", 300), ("CLDFRA", 850), ("U", 850)]
with cf.ThreadPoolExecutor(4) as ex:
    for (n, lv), (a, m, s) in zip(jobs, ex.map(lambda j: ask(j[0], run, level=j[1], hf=24, sub=BOX), jobs)):
        print(f"[probe] 영역 {n}/{lv}: {m} ({s:.1f}s)", flush=True)
print(f"[probe] 8장 병렬4 {time.time() - t:.1f}s", flush=True)
