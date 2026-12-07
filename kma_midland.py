"""비교 화면용 중기 개황 원문 보관. 과거 기온 파일에 개황을 추정해서 넣지 않는다."""
import argparse
import datetime as dt
from pathlib import Path
import time

import requests
import sslfix  # noqa: F401
from energy_runtime.mid_cycle import FIRST_ISSUE, latest_issue, scheduled_issue
from config import VERIF_DIR
from forecast_compare import CITY_REGIONS, bogus_getmidta_low, mid_weather, number, read, write, merge
from kma_midfcst import REGS, REQUIRED_CITIES, fetch_city, parse_city_rows
from kma_vilage import auth_key

URL = "https://apihub-pub.kma.go.kr/api/typ02/openApi/MidFcstInfoService/"


def temperature_days(item, issued):
    days = {}
    is_new = issued.strftime("%Y%m%d%H") >= FIRST_ISSUE
    for n in range(1, 15):
        lo, hi = number(item.get(f"taMin{n}")), number(item.get(f"taMax{n}"))
        if lo is not None or hi is not None:
            rec = {"min": lo, "max": hi}
            for metric, field in (("min", "taMin"), ("max", "taMax")):
                for suffix, key in (("Low", "_l"), ("High", "_h")):
                    # getMidTa OpenAPI emits dummy 0 for taMin{8..10}Low / taMax{8..10}Low.
                    raw_val = None if (is_new and n >= 8 and suffix == "Low") else item.get(f"{field}{n}{suffix}")
                    rec[metric + key] = number(raw_val, -60 if is_new else 0, 60)
            days[(issued + dt.timedelta(days=n)).strftime("%Y%m%d")] = rec
    return days


def _clean_stored_mid_temps(issue, city_days):
    issued = dt.datetime.strptime(issue, "%Y%m%d%H").date()
    cleaned = {}
    for day, rec in (city_days or {}).items():
        if not isinstance(rec, dict):
            continue
        row = dict(rec)
        try:
            lead = (dt.datetime.strptime(day, "%Y%m%d").date() - issued).days
        except ValueError:
            lead = 0
        if bogus_getmidta_low(issue, lead, row):
            row["min_l"] = None
            row["max_l"] = None
        cleaned[day] = row
    return cleaned


def fetch(region, issue, key, product="getMidLandFcst"):
    for _ in range(2):
        try:
            response = requests.get(URL + product, params={"regId": region, "tmFc": issue + "00",
                "pageNo": 1, "numOfRows": 10, "dataType": "JSON", "authKey": key}, timeout=20)
            response.raise_for_status()
            j = response.json()["response"]
            if str(j["header"]["resultCode"]) != "00":
                continue
            items = j["body"]["items"]["item"]
            if items and items[0].get("regId") == region and (any(mid_weather(v, None) for k, v in items[0].items() if k.startswith("wf")) or
                          any(number(v) is not None for k, v in items[0].items() if k.startswith("taMin"))):
                return items[0]
        except (requests.RequestException, ValueError, KeyError, TypeError):
            # 요청 URL/authKey를 로그에 노출하지 않는다.
            pass
    return None


def collect(days=2, budget=160):
    key = auth_key()
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).replace(tzinfo=None)
    start = time.monotonic()
    regions = sorted(set(CITY_REGIONS.values()))
    for back in range(days):
        for hour in (18, 6):
            issued = (now - dt.timedelta(days=back)).replace(hour=hour, minute=0, second=0, microsecond=0)
            if issued > now - dt.timedelta(minutes=15):
                continue
            issue = issued.strftime("%Y%m%d%H")
            if not scheduled_issue(issue):
                continue
            path = Path(VERIF_DIR) / "midland" / (issue + ".json")
            raw = read(path)
            known_temps = read(Path(VERIF_DIR) / "midfcst" / (issue + ".json"))
            for city, region in REGS.items():
                if city in known_temps or city in raw.get("_temperature_ranges_checked", []):
                    continue
                if time.monotonic() - start > budget:
                    return
                item = fetch(region, issue, key, "getMidTa")
                if item:
                    day_values = temperature_days(item, issued)
                    if day_values:
                        old = raw.setdefault("_temperatures", {}).get(city)
                        raw["_temperatures"][city] = merge(old, day_values)
                        raw.setdefault("_temperature_ranges_checked", []).append(city)
                        write(path, raw)
            for region in regions:
                if region in raw:
                    continue
                if time.monotonic() - start > budget:
                    print("[중기 개황] 수집 시간 상한 — 다음 실행에서 이어 수집")
                    return
                item = fetch(region, issue, key)
                if item:
                    raw[region] = item
                    write(path, raw)  # 지역별 즉시 저장, timeout에도 수신분 보존
                else:
                    print(f"[중기 개황] {issue} {region} 자료 미수신")


def _issue_targets(issue_stamp):
    base = dt.datetime.strptime(issue_stamp, "%Y%m%d%H")
    return [(base + dt.timedelta(days=n)).strftime("%Y%m%d") for n in range(5, 11)]


def _temp_city_complete(record, targets, require_wc=True):
    return (all(number(record.get(d, {}).get(k)) is not None for d in targets for k in ("min", "max"))
            and (not require_wc or all(bool(record.get(d, {}).get("mod")) for d in targets)))


def evening_product(product, issue, check_only=False):
    """Fetch missing cities or regions for one actual evening issue."""
    issued = dt.datetime.strptime(issue, "%Y%m%d%H")
    if issue < FIRST_ISSUE or issued.hour != 18:
        raise ValueError("Expected an operational 18 KST issue")
    targets = _issue_targets(issue)
    is_temp = product == "temperature"
    folder = "midfcst" if is_temp else "midland"
    path = Path(VERIF_DIR) / folder / (issue + ".json")
    raw = read(path)
    regions = dict(REGS) if is_temp else {r: r for r in CITY_REGIONS.values()}

    if is_temp:
        cutoff = max(FIRST_ISSUE, (issued - dt.timedelta(days=21)).strftime("%Y%m%d%H"))
        stored_issues = sorted({issue} | {
            p.stem for p in (Path(VERIF_DIR) / "midfcst").glob("??????????.json")
            if cutoff <= p.stem <= issue and scheduled_issue(p.stem)
        })
        need_wc: dict[str, list[str]] = {}
        for iss in stored_issues:
            doc = raw if iss == issue else read(Path(VERIF_DIR) / "midfcst" / (iss + ".json"))
            iss_targets = _issue_targets(iss)
            must_cities = regions if iss == issue else REQUIRED_CITIES
            inc = [c for c in regions if (c in must_cities or c in doc)
                   and not _temp_city_complete(doc.get(c, {}), iss_targets, require_wc=True)]
            if inc:
                need_wc[iss] = inc
        if check_only:
            print("yes" if need_wc else "no")
            return
        if need_wc:
            from concurrent.futures import ThreadPoolExecutor
            auth = auth_key()
            tmfc1, tmfc2 = min(need_wc) + "00", max(need_wc) + "00"
            cities_to_query = sorted({c for cs in need_wc.values() for c in cs})
            def receive_wc(city):
                return city, parse_city_rows(fetch_city(regions[city], tmfc1, tmfc2, auth))
            wc_by_city = {}
            with ThreadPoolExecutor(max_workers=4) as pool:
                for city, by_issue in pool.map(receive_wc, cities_to_query):
                    wc_by_city[city] = by_issue
            for iss in sorted(need_wc):
                iss_path = path if iss == issue else Path(VERIF_DIR) / "midfcst" / (iss + ".json")
                doc = raw if iss == issue else read(iss_path)
                changed = False
                for city in list(doc):
                    cleaned = _clean_stored_mid_temps(iss, doc.get(city))
                    if cleaned != doc.get(city):
                        doc[city] = cleaned
                        changed = True
                for city in regions:
                    wc_days = wc_by_city.get(city, {}).get(iss)
                    if wc_days:
                        merged_city = merge(wc_days, _clean_stored_mid_temps(iss, doc.get(city)))
                        if merged_city != doc.get(city):
                            doc[city] = merged_city
                            changed = True
                if changed:
                    write(iss_path, doc)
                if iss == issue:
                    raw = doc
            # Fallback to getMidTa for current issue only if fct_afs_wc is not yet populated.
            still_missing = [c for c in regions if not _temp_city_complete(raw.get(c, {}), targets, require_wc=False)]
            if still_missing:
                def receive_ta(city):
                    item = fetch(regions[city], issue, auth, "getMidTa")
                    return city, temperature_days(item, issued) if item else None
                with ThreadPoolExecutor(max_workers=4) as pool:
                    for city, values in pool.map(receive_ta, still_missing):
                        if values:
                            raw[city] = merge(_clean_stored_mid_temps(issue, raw.get(city)), values)
                            write(path, raw)
        remaining = sum(not _temp_city_complete(raw.get(c, {}), targets, require_wc=False) for c in regions)
        print(f"중기 기준발표 {issue} · {len(regions) - remaining}/{len(regions)} · 미완료 {remaining}")
        return

    def complete(key):
        record = raw.get(key, {})
        fields = ["wf" + str(n) + part for n in range(5, 11)
                  for part in (("Am", "Pm") if n <= 7 else ("",))]
        return all(mid_weather(record.get(k), None) is not None for k in fields)

    missing = [key for key in regions if not complete(key)]
    if check_only:
        print("yes" if missing else "no")
        return
    if missing:
        from concurrent.futures import ThreadPoolExecutor
        auth = auth_key()
        def receive(key):
            item = fetch(regions[key], issue, auth, "getMidLandFcst")
            return key, item
        with ThreadPoolExecutor(max_workers=4) as pool:
            for key, values in pool.map(receive, missing):
                if values:
                    raw[key] = merge(values, raw.get(key))
                    write(path, raw)
    remaining = sum(not complete(key) for key in regions)
    print(f"중기 기준발표 {issue} · {len(regions) - remaining}/{len(regions)} · 미완료 {remaining}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=2)
    parser.add_argument("--product", choices=["temperature", "weather"])
    parser.add_argument("--issue")
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    if args.product:
        issue = args.issue or latest_issue(dt.datetime.now(dt.timezone(dt.timedelta(hours=9))) -
                                          dt.timedelta(minutes=15)).strftime("%Y%m%d%H")
        evening_product(args.product, issue, args.check_only)
    else:
        collect(args.days)
