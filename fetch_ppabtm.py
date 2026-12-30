# -*- coding: utf-8 -*-
"""공공데이터포털 KPX 5분 발전원별 현황(sumperfuel5m)에서 비계량 태양광(PPABTM) 누적 수집.

수집 항목:
  · market_pv_mw : 전력시장內 태양광 (fuelPwr8)
  · ppa_mw       : 한전PPA 태양광 추정 (pEsmw)
  · btm_mw       : 자가용(BTM) 태양광 추정 (bEmsw)
  · ppabtm_mw    : 한전PPA + 자가용 합계
  · total_pv_mw  : 시장 + 한전PPA + 자가용 합계
  · wind_mw      : 풍력 (fuelPwr9)
  · market_total_mw : 시장 총발전 (fuelPwrTot)

저장 경로: verification/ppabtm/YYYY-MM.csv (baseDateTime 기준 중복 제거·정렬)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import math
import os
from pathlib import Path
import time
import urllib.error
import urllib.parse
import urllib.request

from config import VERIF_DIR

ENDPOINT = "https://apis.data.go.kr/B552115/sumperfuel5m/getSumperfuel5m"
ROWS_PER_REQUEST = 36  # 시간당 12건, 직전 3시간을 겹쳐 받아 지연·누락 보완
FIELDNAMES = [
    "baseDateTime",
    "kst_iso",
    "market_pv_mw",
    "ppa_mw",
    "btm_mw",
    "ppabtm_mw",
    "total_pv_mw",
    "wind_mw",
    "market_total_mw",
    "fetched_utc",
]


def _num(value) -> float:
    try:
        v = float(value)
        return v if math.isfinite(v) else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def parse_item(item: dict, fetched_utc: str | None = None) -> dict | None:
    dt_str = str(item.get("baseDateTime") or "").strip()
    if len(dt_str) != 14 or not dt_str.isdigit():
        return None
    try:
        dt.datetime.strptime(dt_str, "%Y%m%d%H%M%S")
    except ValueError:
        return None
    kst_iso = f"{dt_str[:4]}-{dt_str[4:6]}-{dt_str[6:8]} {dt_str[8:10]}:{dt_str[10:12]}"
    mkt = round(_num(item.get("fuelPwr8")), 3)
    ppa = round(_num(item.get("pEsmw")), 3)
    btm = round(_num(item.get("bEmsw")), 3)
    ppabtm = round(ppa + btm, 3)
    total_pv = round(mkt + ppabtm, 3)
    wind = round(_num(item.get("fuelPwr9")), 3)
    mkt_tot = round(_num(item.get("fuelPwrTot")), 3)
    ts = fetched_utc or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "baseDateTime": dt_str,
        "kst_iso": kst_iso,
        "market_pv_mw": f"{mkt:.3f}",
        "ppa_mw": f"{ppa:.3f}",
        "btm_mw": f"{btm:.3f}",
        "ppabtm_mw": f"{ppabtm:.3f}",
        "total_pv_mw": f"{total_pv:.3f}",
        "wind_mw": f"{wind:.3f}",
        "market_total_mw": f"{mkt_tot:.3f}",
        "fetched_utc": ts,
    }


def fetch_latest(service_key: str, *, timeout: int = 15, retries: int = 3) -> list[dict]:
    k_enc = service_key if "%" in service_key else urllib.parse.quote(service_key, safe="")
    url = f"{ENDPOINT}?serviceKey={k_enc}&pageNo=1&numOfRows={ROWS_PER_REQUEST}&dataType=json"
    last_err: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "nwp-verify-ppabtm/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
            header = (payload.get("response") or {}).get("header") or {}
            if str(header.get("resultCode", "")) not in ("00", ""):
                raise RuntimeError(f"KPX API 오류: {header.get('resultCode')} {header.get('resultMsg')}")
            items = (((payload.get("response") or {}).get("body") or {}).get("items") or {}).get("item")
            if isinstance(items, dict):
                items = [items]
            if not isinstance(items, list):
                return []
            rows = {}
            for it in items:
                if isinstance(it, dict):
                    row = parse_item(it)
                    if row:
                        rows[row["baseDateTime"]] = row
            return [rows[key] for key in sorted(rows)]
        except Exception as exc:
            last_err = exc
            if attempt + 1 < retries:
                time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"sumperfuel5m 조회 실패: {type(last_err).__name__}") from last_err


def upsert_rows(rows: list[dict], verif_dir: str | Path = VERIF_DIR) -> list[Path]:
    by_month: dict[str, list[dict]] = {}
    for row in rows:
        dt_str = row["baseDateTime"]
        ym = f"{dt_str[:4]}-{dt_str[4:6]}"
        by_month.setdefault(ym, []).append(row)

    out_dir = Path(verif_dir) / "ppabtm"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for ym, new_rows in sorted(by_month.items()):
        dest = out_dir / f"{ym}.csv"
        merged: dict[str, dict] = {}
        if dest.is_file():
            with dest.open(encoding="utf-8-sig", newline="") as f:
                for r in csv.DictReader(f):
                    key = (r.get("baseDateTime") or "").strip()
                    if key:
                        merged[key] = r
        for r in new_rows:
            merged[r["baseDateTime"]] = r
        tmp = dest.with_suffix(".csv.tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n")
            writer.writeheader()
            for key in sorted(merged):
                writer.writerow({k: merged[key].get(k, "") for k in FIELDNAMES})
        os.replace(tmp, dest)
        written.append(dest)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="KPX 5분 비계량 태양광(PPABTM) 누적 수집")
    parser.add_argument("--verif-dir", default=VERIF_DIR)
    parser.add_argument("--key-file", help="로컬 테스트용 API 키 파일 경로")
    args = parser.parse_args()

    key = ""
    if args.key_file:
        key = Path(args.key_file).read_text(encoding="utf-8").strip()
    if not key:
        key = os.environ.get("DATA_GO_KR_KEY", "").strip()
    if not key:
        print("::notice::[ppabtm] DATA_GO_KR_KEY 미설정 — 수집 생략")
        return 0

    rows = fetch_latest(key)
    if not rows:
        print("::warning::[ppabtm] 수신된 항목 없음")
        return 0
    paths = upsert_rows(rows, args.verif_dir)
    r0 = rows[-1]
    print(
        f"[ppabtm] 저장 완료 ({paths[-1].name}): {r0['kst_iso']} KST · "
        f"PPABTM {r0['ppabtm_mw']} MW (PPA {r0['ppa_mw']} + BTM {r0['btm_mw']}) · "
        f"시장태양광 {r0['market_pv_mw']} MW · 풍력 {r0['wind_mw']} MW"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
