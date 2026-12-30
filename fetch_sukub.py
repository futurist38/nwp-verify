# -*- coding: utf-8 -*-
"""KPX 오늘의 전력수급현황(Sukub5mToday)을 5분 단위로 누적 수집.

저장 경로: verification/sukub/YYYY-MM.csv (baseDateTime 기준 중복 제거·정렬)
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import http.client
import json
import math
import os
from pathlib import Path
import time
import urllib.parse
import urllib.request

from config import VERIF_DIR

ENDPOINT = "https://apis.data.go.kr/B552115/Sukub5mToday/getSukub5mToday"
ROWS_PER_REQUEST = 36  # 시간당 12건, 직전 3시간을 겹쳐 받아 지연·누락 보완
MAX_ROWS = 288
NUMERIC_FIELDS = {
    "supp_ability_mw": ("suppAbility", "supplyCapac"),
    "curr_pwr_tot_mw": ("currPwrTot", "presentLoad", "currPwr"),
    "forecast_load_mw": ("forecastLoad", "maxForecastDemand", "maxPredDemnd"),
    "supp_reserve_mw": ("suppReservePwr", "supplyRese"),
    "supp_reserve_rate": ("suppReserveRate", "supplyReseRate"),
    "oper_reserve_mw": ("operReservePwr", "operRese"),
    "oper_reserve_rate": ("operReserveRate", "operReseRate"),
}
FIELDNAMES = ["baseDateTime", "kst_iso", *NUMERIC_FIELDS, "fetched_utc"]


def _number(item: dict, aliases: tuple[str, ...], decimals: int) -> str:
    # 예비력 0 MW와 결측을 구분한다.
    for name in aliases:
        value = item.get(name)
        if value is None or isinstance(value, bool):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(number):
            return f"{number:.{decimals}f}"
    return ""


def parse_item(item: dict, fetched_utc: str | None = None) -> dict | None:
    for name in ("baseDatetime", "baseDateTime", "stdHour"):
        stamp = str(item.get(name) or "").strip()
        if len(stamp) != 14 or not stamp.isascii() or not stamp.isdigit():
            continue
        try:
            kst = dt.datetime.strptime(stamp, "%Y%m%d%H%M%S")
        except ValueError:
            continue
        break
    else:
        return None

    row = {"baseDateTime": stamp, "kst_iso": kst.strftime("%Y-%m-%d %H:%M")}
    for field, aliases in NUMERIC_FIELDS.items():
        row[field] = _number(item, aliases, 3 if field.endswith("_mw") else 2)
    row["fetched_utc"] = fetched_utc or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return row


def fetch_latest(service_key: str, *, rows: int = ROWS_PER_REQUEST,
                 timeout: int = 15, retries: int = 3) -> list[dict]:
    k_enc = service_key if "%" in service_key else urllib.parse.quote(service_key, safe="")
    url = f"{ENDPOINT}?serviceKey={k_enc}&pageNo=1&numOfRows={rows}&dataType=json"
    req = urllib.request.Request(url, headers={"User-Agent": "nwp-verify-sukub/1.0"})
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                payload = json.loads(resp.read().decode("utf-8", "replace"))
            response = payload.get("response") or {}
            header = response.get("header") or {}
            code = str(header.get("resultCode", ""))
            if code not in ("00", ""):
                raise RuntimeError(f"KPX API 오류: {code} {header.get('resultMsg')}")
            break
        except (OSError, http.client.HTTPException, ValueError, RuntimeError) as exc:
            if attempt + 1 == retries:
                raise RuntimeError(f"Sukub5mToday 조회 실패: {type(exc).__name__}") from exc
            time.sleep(2.0 * (attempt + 1))
    else:
        raise ValueError("retries must be positive")

    items = ((response.get("body") or {}).get("items") or {}).get("item")
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return []
    by_time = {}
    for item in items:
        if isinstance(item, dict):
            row = parse_item(item)
            if row:
                by_time[row["baseDateTime"]] = row
    return [by_time[key] for key in sorted(by_time)]


def upsert_rows(rows: list[dict], verif_dir: str | Path = VERIF_DIR) -> list[Path]:
    by_month: dict[str, list[dict]] = {}
    for row in rows:
        stamp = row["baseDateTime"]
        by_month.setdefault(f"{stamp[:4]}-{stamp[4:6]}", []).append(row)

    out_dir = Path(verif_dir) / "sukub"
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for ym, new_rows in sorted(by_month.items()):
        dest = out_dir / f"{ym}.csv"
        merged = {}
        if dest.is_file():
            with dest.open(encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    key = (row.get("baseDateTime") or "").strip()
                    if key:
                        merged[key] = row
        for row in new_rows:
            merged[row["baseDateTime"]] = row
        tmp = dest.with_suffix(".csv.tmp")
        try:
            with tmp.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=FIELDNAMES, lineterminator="\n")
                writer.writeheader()
                for key in sorted(merged):
                    writer.writerow({k: merged[key].get(k, "") for k in FIELDNAMES})
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
        written.append(dest)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description="KPX 5분 전력수급현황 누적 수집")
    parser.add_argument("--verif-dir", default=VERIF_DIR)
    parser.add_argument("--rows", type=int, default=ROWS_PER_REQUEST, help="조회 건수 (1–288, 기본 36)")
    args = parser.parse_args()
    if not 1 <= args.rows <= MAX_ROWS:
        parser.error(f"--rows 값은 1부터 {MAX_ROWS}까지 가능합니다")

    key = os.environ.get("KPX_API_KEY", "").strip()
    if not key:
        print("::notice::[sukub] KPX_API_KEY 미설정 — 수집 생략")
        return 0

    rows = fetch_latest(key, rows=args.rows)
    if not rows:
        print("::warning::[sukub] 수신된 항목 없음")
        return 0
    paths = upsert_rows(rows, args.verif_dir)
    latest = rows[-1]
    print(
        f"[sukub] 저장 완료 ({paths[-1].name}): {latest['kst_iso']} KST · "
        f"현재수요 {latest['curr_pwr_tot_mw'] or '-'} MW · "
        f"공급예비력 {latest['supp_reserve_mw'] or '-'} MW"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
