"""임시 점검(2026-12-22): GK2A 산출물 이름·변수, 지난 예보 런 보관 기간 확인. 확인 후 검증 코드로 바꾼다."""
import datetime as dt
import io
from pathlib import Path
import sys

import h5py
import numpy as np
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import column_grid as cg  # noqa: E402
import fetch_gk2a as g  # noqa: E402
import fetch_kim_nc as k  # noqa: E402
import sslfix  # noqa: E402

S, KEY = requests.Session(), k._auth_key()


def out(*a):
    print("[vhc]", *(sslfix.redact_secrets(str(x)) for x in a), flush=True)


for prod in ("CTPS", "CLA", "CLD", "LWRAD", "OLR", "RAD", "RADOLR", "COT", "DCOEW", "NCOT", "CLL"):
    for area in ("KO",) if prod not in ("CTPS", "LWRAD", "OLR", "RAD") else ("KO", "EA"):
        try:
            r = requests.get(f"{g.HOST}/LE2/{prod}/{area}/data", params={"date": "202612220600", "authKey": g._key()}, timeout=(15, 120))
            if r.content[:4] != b"\x89HDF":
                out(prod, area, "없음", r.status_code, r.content[:90])
                continue
            h = h5py.File(io.BytesIO(r.content), "r")
            out(prod, area, f"{len(r.content) / 1e6:.1f}MB")
            for n, d in h.items():
                if isinstance(d, h5py.Dataset) and d.ndim >= 2:
                    a = d[()]
                    out("   ", n, d.shape, d.dtype, {x: (v.decode() if isinstance(v, bytes) else np.asarray(v).tolist()) for x, v in d.attrs.items() if x in ("long_name", "units", "scale_factor", "add_offset", "_FillValue", "flag_values", "flag_meanings")}, "값", np.percentile(a, (0, 10, 50, 90, 100)).tolist())
        except Exception as e:
            out(prod, area, "오류", type(e).__name__, str(e)[:100])
now = dt.datetime(2026, 12, 22, 0)
sub = k.sub_box(cg.LON_MIN, cg.LON_MAX, cg.LAT_MIN, cg.LAT_MAX)
for d in (1, 2, 3, 5, 7, 10, 14, 20, 30):
    run = (now - dt.timedelta(days=d)).strftime("%Y%m%d%H")
    res = []
    for nm, f in (("국지", lambda: cg._get_local(S, k, KEY, run, 12, "P", "CLDFRA", 350, tries=1).mean()),
                  ("전구", lambda: k._get(S, KEY, sub, run, 12, "cld", "P", 350, tries=1)[0].mean()),
                  ("GFS", lambda: S.get(cg.gfs_url(run[:8], run[8:], 12), timeout=60).content[:4])):
        try:
            res.append(f"{nm} {f()}")
        except Exception as e:
            res.append(f"{nm} 없음({str(e)[:50]})")
    out(run, res)
