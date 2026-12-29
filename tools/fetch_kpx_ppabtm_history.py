# -*- coding: utf-8 -*-
"""Collect historical hourly KPX solar breakdown (Market, KEPCO PPA, BTM) from kpx.or.kr.

Source: https://www.kpx.or.kr/suncontrolTotList.es?mid=a30900000000&device=chart2&view_sdate=YYYY-MM-DD
Output: verification/ppabtm/kpx_hourly_2026.csv
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import datetime as dt
import os
from pathlib import Path
import re
import time
import urllib.request

BASE_URL = "https://www.kpx.or.kr/suncontrolTotList.es?mid=a30900000000&device=chart2&view_sdate="
FIELDNAMES = [
    "date", "hour", "market_mw", "ppa_mw", "btm_mw",
    "ppabtm_mw", "total_pv_mw", "total_load_mw", "market_load_mw",
]


def _extract_array(html: str, var_name: str) -> list[float]:
    m = re.search(rf"var\s+{re.escape(var_name)}\s*=\s*\[([^\]]*)\]", html)
    if not m:
        return []
    raw = m.group(1).strip()
    if not raw:
        return []
    out = []
    for tok in raw.split(","):
        tok = tok.strip()
        try:
            out.append(float(tok))
        except ValueError:
            out.append(0.0)
    return out


def fetch_one_day(iso_date: str, *, retries: int = 3) -> list[dict]:
    url = BASE_URL + iso_date
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; nwp-verify/1.0)"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                html = resp.read().decode("utf-8", "replace")
            m_recv = re.search(r"var\s+recvDate3\s*=\s*'(\d{4})\.(\d{2})\.(\d{2})'", html)
            if not m_recv:
                return []
            recv_iso = f"{m_recv.group(1)}-{m_recv.group(2)}-{m_recv.group(3)}"
            if recv_iso != iso_date:
                return []
            hrs = [int(x) for x in _extract_array(html, "chartCategoriesTime")]
            d_tot_load = _extract_array(html, "chartData1")
            d_mkt_load = _extract_array(html, "chartData2")
            d_mkt = _extract_array(html, "chartData3")
            d_ppa = _extract_array(html, "chartData4")
            d_btm = _extract_array(html, "chartData5")
            if not (hrs and len(hrs) == len(d_mkt) == len(d_ppa) == len(d_btm)):
                return []
            rows = []
            for idx, h in enumerate(hrs):
                mkt = round(d_mkt[idx], 1)
                ppa = round(d_ppa[idx], 1)
                btm = round(d_btm[idx], 1)
                ppabtm = round(ppa + btm, 1)
                tot_pv = round(mkt + ppabtm, 1)
                tl = round(d_tot_load[h - 1], 1) if 1 <= h <= len(d_tot_load) else 0.0
                ml = round(d_mkt_load[h - 1], 1) if 1 <= h <= len(d_mkt_load) else 0.0
                rows.append({
                    "date": iso_date,
                    "hour": h,
                    "market_mw": mkt,
                    "ppa_mw": ppa,
                    "btm_mw": btm,
                    "ppabtm_mw": ppabtm,
                    "total_pv_mw": tot_pv,
                    "total_load_mw": tl,
                    "market_load_mw": ml,
                })
            return rows
        except Exception:
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    return []


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch KPX historical hourly PPABTM solar data")
    parser.add_argument("--start", default="2026-08-01")
    parser.add_argument("--end", default="2026-12-28")
    parser.add_argument("--out", default="verification/ppabtm/kpx_hourly_2026.csv")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[tuple[str, int], dict] = {}
    existing_dates: set[str] = set()
    if out_path.is_file():
        with out_path.open(encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                d = (r.get("date") or "").strip()
                h = int(r["hour"])
                existing[(d, h)] = r
                existing_dates.add(d)

    d0 = dt.date.fromisoformat(args.start)
    d1 = dt.date.fromisoformat(args.end)
    todo = []
    cur = d0
    while cur <= d1:
        iso = cur.isoformat()
        if iso not in existing_dates:
            todo.append(iso)
        cur += dt.timedelta(days=1)

    print(f"[kpx-ppabtm] existing days={len(existing_dates)}, fetching {len(todo)} days ({args.start} to {args.end})...")
    ok_days = 0
    if todo:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
            futs = {ex.submit(fetch_one_day, iso): iso for iso in todo}
            for fut in as_completed(futs):
                rows = fut.result()
                if rows:
                    ok_days += 1
                    for r in rows:
                        existing[(r["date"], int(r["hour"]))] = r

    tmp = out_path.with_suffix(".csv.tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n")
        w.writeheader()
        for key in sorted(existing):
            w.writerow(existing[key])
    os.replace(tmp, out_path)
    all_dates = sorted({d for (d, _h) in existing})
    print(f"[kpx-ppabtm] saved {len(existing)} rows ({len(all_dates)} days: {all_dates[0]} to {all_dates[-1]}) -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
