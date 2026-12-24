# -*- coding: utf-8 -*-
"""기상청 동네예보(단기예보) 하루 8회 발표별 D 및 D+1(각 01~24시) 8대도시 가중기온·가중체감온도·서울기온 수집 및 사이트 내보내기.

규약 (8대도시 가중 산식 표준 준거):
  · 발표시각: 단기예보 하루 8회 (02, 05, 08, 11, 14, 17, 20, 23시 KST, +15분 후 가용)
  · 웹 다운로드 rows48: 발표일 01시부터 발표시각까지 ASOS, 이후 익일 24시까지 같은 발표 예보.
    D24 = D+1 00시, D+1 24 = D+2 00시. 기존 D+1 배열은 과거 파일 및 CLI 호환용.
  · 8대도시 및 가중치 (energy_data.py 동일):
      서울 43.76%, 인천 5.58%, 수원 4.48%, 원주 3.06%,
      대전 6.33%, 대구 8.38%, 광주 6.47%, 부산 21.94% (합계 100.00%)
    8개 도시 값이 모두 있을 때만 Decimal 가중합 산출 (결측 시 재정규화 금지).
  · 가중기온·가중체감온도 산출법:
      1) 도시별 체감온도: 기상청 공식(겨울 Ta<=10℃ & 풍속>=1.3m/s 풍속냉각, 여름 Ta>=20℃ Stull 습구온도 기반, 그 외 Ta)으로
         계산한 뒤 **도시별 체감온도를 소수 첫째 자리(0.1℃, ROUND_HALF_UP)로 반올림**한다.
      2) rows48의 전국기온은 가중합에서 직접 0.1℃, 가중체감은 0.01℃까지 반올림한다.
"""
from __future__ import annotations

import argparse
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP
import io
import json
import math
import os
from pathlib import Path
import re
import time
import zipfile

import csv
from config import CITY_OBS_STN, VERIF_DIR
from kma_vilage import BASE_HOURS, auth_key, fetch

KST = dt.timezone(dt.timedelta(hours=9))
SCHEMA_VERSION = 2

CITY_ORDER = ("서울", "인천", "수원", "원주", "대전", "대구", "광주", "부산")
WEIGHTS: dict[str, Decimal] = {
    "서울": Decimal("0.4376"),
    "인천": Decimal("0.0558"),
    "수원": Decimal("0.0448"),
    "원주": Decimal("0.0306"),
    "대전": Decimal("0.0633"),
    "대구": Decimal("0.0838"),
    "광주": Decimal("0.0647"),
    "부산": Decimal("0.2194"),
}
# ASOS 관측소 위치 기준 동네예보 격자 (plot_kmafcst.CITY_GRID 와 동일)
CITY_GRID_8: dict[str, tuple[int, int]] = {
    "서울": (60, 127),
    "인천": (54, 125),
    "수원": (60, 120),
    "원주": (77, 122),
    "대전": (67, 100),
    "대구": (89, 90),
    "광주": (58, 74),
    "부산": (98, 76),
}
CATS = ("TMP", "WSD", "REH")
# "00".."23" = D+1 00:00..23:00, "24" = D+2 00:00 (D+1 24:00)
HOURS_24 = tuple(f"{h:02d}" for h in range(24))
HOURS_25 = tuple(f"{h:02d}" for h in range(25))
RAW_HOURS = set(HOURS_25) | {f"D{h:02d}" for h in range(1, 24)}
ARCHIVE_SUBDIR = "vilage_d1"


def now_kst() -> dt.datetime:
    return dt.datetime.now(KST).replace(tzinfo=None)


def _valid_number(value, lo: float = -80.0, hi: float = 100.0) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and lo <= v <= hi else None


def round_half_up(value: float | None, places: str = "0.1") -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(Decimal(str(value)).quantize(Decimal(places), rounding=ROUND_HALF_UP))


def round_half_up_1(value: float | None) -> float | None:
    return round_half_up(value, "0.1")


def round_half_up_2(value: float | None) -> float | None:
    return round_half_up(value, "0.01")


def weighted_8city(values: dict[str, float | None], places: str = "0.01") -> float | None:
    """8대도시 전체 값이 유효할 때만 Decimal 가중합 후 지정 자리수(예보 기본 0.01℃) ROUND_HALF_UP."""
    cleaned: dict[str, Decimal] = {}
    for city in WEIGHTS:
        v = values.get(city)
        if v is None or not math.isfinite(v):
            return None
        cleaned[city] = Decimal(str(v))
    total = sum(cleaned[c] * w for c, w in WEIGHTS.items())
    return float(total.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def city_feel_temp(ta: float | None, reh: float | None, wsd: float | None) -> float | None:
    """기상청 공식 체감온도 원값 (plot_obsmap.feel_temp 동일, 결측 추정 금지)."""
    t = _valid_number(ta, -60.0, 60.0)
    if t is None:
        return None
    if t >= 20.0:
        rh_raw = _valid_number(reh, 0.0, 100.0)
        if rh_raw is None:
            return None
        rh = min(max(rh_raw, 1.0), 100.0)
        tw = (
            t * math.atan(0.151977 * math.sqrt(rh + 8.313659))
            + math.atan(t + rh)
            - math.atan(rh - 1.67633)
            + 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
            - 4.686035
        )
        return (
            -0.2442
            + 0.55399 * tw
            + 0.45535 * t
            - 0.0022 * (tw ** 2)
            + 0.00278 * tw * t
            + 3.0
        )
    if t <= 10.0:
        ws = _valid_number(wsd, 0.0, 100.0)
        if ws is None:
            return None
        if ws >= 1.3:
            v = ws * 3.6  # m/s -> km/h
            v16 = v ** 0.16
            return 13.12 + 0.6215 * t - 11.37 * v16 + 0.3965 * t * v16
        return t
    return t


def city_feel_temp_rounded(ta: float | None, reh: float | None, wsd: float | None) -> float | None:
    """가중체감온도 산출용 도시별 체감온도 (소수 첫째 자리 0.1℃ ROUND_HALF_UP)."""
    return round_half_up_1(city_feel_temp(ta, reh, wsd))


def target_date_for_issue(issue: str) -> str:
    """발표시각 YYYYMMDDHH 기준 익일(D+1) YYYYMMDD."""
    base = dt.datetime.strptime(issue[:8], "%Y%m%d").date()
    return (base + dt.timedelta(days=1)).strftime("%Y%m%d")


def next_date_ymd(ymd: str) -> str:
    d = dt.datetime.strptime(ymd, "%Y%m%d").date()
    return (d + dt.timedelta(days=1)).strftime("%Y%m%d")


def candidate_issues(
    now: dt.datetime | None = None,
    lookback_days: int = 1,
    grace_minutes: int = 15,
) -> list[str]:
    """현재 시점(-grace_minutes 유예) 기준 수집 대상 발표시각 목록(오래된 순)."""
    ref = now if now is not None else now_kst()
    avail = ref - dt.timedelta(minutes=grace_minutes)
    today = avail.date()
    out: list[str] = []
    for back in range(lookback_days, -1, -1):
        d = today - dt.timedelta(days=back)
        for h in BASE_HOURS:
            if dt.datetime.combine(d, dt.time(h)) <= avail:
                out.append(f"{d:%Y%m%d}{h:02d}")
    return out


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_json(path: Path, data: dict) -> None:
    content = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        try:
            if path.read_text(encoding="utf-8") == content:
                return
        except Exception:
            pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def _day_keys(issue: str):
    # D 24시는 기존 D+1 00시와 동일하다.
    return tuple(f"D{h:02d}" for h in range(int(issue[8:]) + 1, 24))


def _city_complete(city_rec: dict, issue: str) -> bool:
    if not isinstance(city_rec, dict):
        return False
    for cat in CATS:
        series = city_rec.get(cat)
        if not isinstance(series, dict) or any(hh not in series for hh in HOURS_25 + _day_keys(issue)):
            return False
    return True


def _extract_d1_series(raw_cat: dict, target_ymd: str, lo: float, hi: float) -> dict[str, float]:
    """D+1 00:00..23:00 ('00'..'23') 및 D+2 00:00 ('24') 값을 추출."""
    out: dict[str, float] = {}
    if not isinstance(raw_cat, dict):
        return out
    for hh in HOURS_24:
        v = _valid_number(raw_cat.get(target_ymd + hh), lo, hi)
        if v is not None:
            out[hh] = v
    d2_00 = _valid_number(raw_cat.get(next_date_ymd(target_ymd) + "00"), lo, hi)
    if d2_00 is not None:
        out["24"] = d2_00
    return out


def _forecast_series(raw: dict, issue: str, lo: float, hi: float) -> dict:
    values = _extract_d1_series(raw, target_date_for_issue(issue), lo, hi)
    if isinstance(raw, dict):
        for key in _day_keys(issue):
            value = _valid_number(raw.get(issue[:8] + key[1:]), lo, hi)
            if value is not None:
                values[key] = value
    return values


def collect(
    verif_dir: str | Path = VERIF_DIR,
    *,
    now: dt.datetime | None = None,
    lookback_days: int = 1,
    grace_minutes: int = 15,
    wait_latest_sec: int = 0,
    issues: list[str] | None = None,
    key: str | None = None,
) -> dict[str, str]:
    """가용한 8회 동네예보 발표분 중 미수신 발표·도시만 조회해 verification/vilage_d1/{발표일}.json 에 보관."""
    import time

    archive_dir = Path(verif_dir) / ARCHIVE_SUBDIR
    archive_dir.mkdir(parents=True, exist_ok=True)
    raw_targets = (
        issues
        if issues is not None
        else candidate_issues(now=now, lookback_days=lookback_days, grace_minutes=grace_minutes)
    )
    # 최신 발표시각부터 우선 확보하여 시간 상한이 걸려도 최신본이 먼저 저장되게 한다.
    targets = list(reversed(raw_targets)) if issues is None else list(raw_targets)
    status_by_issue: dict[str, str] = {}
    day_caches: dict[str, dict] = {}
    auth_aborted = False
    deadline = time.monotonic() + max(0, wait_latest_sec)

    for t_idx, issue in enumerate(targets):
        if not re.fullmatch(r"\d{10}", issue):
            continue
        if auth_aborted:
            status_by_issue[issue] = "unavailable"
            continue
        base_ymd = issue[:8]
        target_ymd = target_date_for_issue(issue)
        path = archive_dir / f"{base_ymd}.json"
        if base_ymd not in day_caches:
            day_caches[base_ymd] = _read_json(path)
        day_doc = day_caches[base_ymd]
        issue_doc = day_doc.get(issue)
        if not isinstance(issue_doc, dict):
            issue_doc = {}

        if all(_city_complete(issue_doc.get(city, {}), issue) for city in CITY_ORDER):
            status_by_issue[issue] = "cached"
            continue

        if key is None:
            key = auth_key()

        while True:
            ok_cities = 0
            nodata_latest = False
            for city in CITY_ORDER:
                existing_city = issue_doc.get(city) if isinstance(issue_doc.get(city), dict) else {}
                if _city_complete(existing_city, issue):
                    ok_cities += 1
                    continue
                nx, ny = CITY_GRID_8[city]
                try:
                    res = fetch(nx, ny, issue, key, cats=CATS, retries=2)
                except Exception as exc:
                    msg = str(exc).replace(key, "***") if key else str(exc)
                    print(f"[동네예보 D+1] {issue} {city} 수신 불가/만료: {msg}")
                    if "401 Client Error" in msg or "403 Client Error" in msg:
                        auth_aborted = True
                        break
                    # 첫 도시부터 NODATA(미공개 또는 만료 발표)이면 나머지 7개 도시 반복 호출을 생략한다.
                    if ok_cities == 0 and ("NODATA" in msg or "'resultCode': '03'" in msg or '"resultCode": "03"' in msg):
                        nodata_latest = (t_idx == 0)
                        break
                    continue

                city_payload = {
                    "TMP": {**existing_city.get("TMP", {}), **_forecast_series(res.get("TMP", {}), issue, -60.0, 60.0)},
                    "WSD": {**existing_city.get("WSD", {}), **_forecast_series(res.get("WSD", {}), issue, 0.0, 100.0)},
                    "REH": {**existing_city.get("REH", {}), **_forecast_series(res.get("REH", {}), issue, 0.0, 100.0)},
                }
                if city_payload["TMP"]:
                    issue_doc[city] = city_payload
                    day_doc[issue] = issue_doc
                    _write_json(path, day_doc)
                if _city_complete(city_payload, issue):
                    ok_cities += 1

            # 정시 직후(:12분) 최신 발표분이 아직 NODATA 인 경우 짧게 대기 후 재확인한다.
            if nodata_latest and wait_latest_sec > 0 and not auth_aborted and time.monotonic() + 15 < deadline:
                print(f"[동네예보 D+1] 최신 발표 {issue} API 개방 대기 중 (15초 후 재시도)…")
                time.sleep(15)
                continue
            break

        if ok_cities == len(CITY_ORDER):
            status_by_issue[issue] = "fetched"
            print(f"[동네예보 D+1] {issue} (대상 D+1={target_ymd}) 8대도시 수신 완료")
        elif ok_cities > 0:
            status_by_issue[issue] = "partial"
            print(f"[동네예보 D+1] {issue} 부분 수신 ({ok_cities}/{len(CITY_ORDER)}도시)")
        else:
            status_by_issue[issue] = "unavailable"
    return status_by_issue


def _merge_raw_issue(older: dict | None, newer: dict | None) -> dict:
    """두 원시 발표 레코드({city: {cat: {hh: val}}})를 결측 없이 병합 (newer 우선)."""
    out: dict[str, dict[str, dict[str, float]]] = {}
    for src in (older or {}, newer or {}):
        if not isinstance(src, dict):
            continue
        for city in CITY_ORDER:
            c_rec = src.get(city)
            if not isinstance(c_rec, dict):
                continue
            dst_c = out.setdefault(city, {})
            for cat, (lo, hi) in (("TMP", (-60.0, 60.0)), ("WSD", (0.0, 100.0)), ("REH", (0.0, 100.0))):
                cat_rec = c_rec.get(cat)
                if not isinstance(cat_rec, dict):
                    continue
                dst_cat = dst_c.setdefault(cat, {})
                for hh in cat_rec:
                    if hh not in RAW_HOURS:
                        continue
                    v = _valid_number(cat_rec.get(hh), lo, hi)
                    if v is not None:
                        dst_cat[hh] = v
    return out


def _raw_from_kmafcst_entry(issue: str, entry: dict) -> dict:
    """기존 verification/kmafcst 캐시 항목에서 D+1 8대도시 TMP·WSD(·REH)를 추출."""
    if not isinstance(entry, dict):
        return {}
    out: dict[str, dict[str, dict[str, float]]] = {}
    for city in CITY_ORDER:
        tmp = _forecast_series(entry.get(city, {}), issue, -60.0, 60.0)
        wsd = _forecast_series(entry.get(f"{city}#WSD", {}), issue, 0.0, 100.0)
        reh = _forecast_series(entry.get(f"{city}#REH", {}), issue, 0.0, 100.0)
        if tmp or wsd or reh:
            out[city] = {"TMP": tmp, "WSD": wsd, "REH": reh}
    return out


def build_issue_summary(issue: str, raw_issue: dict) -> dict | None:
    """원시 8대도시 D+1 자료 → 배포용 요약 레코드.

    기본 배열(길이 24)은 D+1 00:00~23:00 (1~24시), `next_00` 필드는 D+2 00:00(01~24시 전환 시 24시 값).
    """
    if not re.fullmatch(r"\d{10}", issue) or not isinstance(raw_issue, dict):
        return None
    base_date = issue[:8]
    target_date = target_date_for_issue(issue)

    wt_25: list[float | None] = []
    wf_25: list[float | None] = []
    st_25: list[float | None] = []
    cities_25: dict[str, dict[str, list[float | None]]] = {
        c: {"temp": [], "feel": [], "wsd": [], "reh": []} for c in CITY_ORDER
    }

    has_any = False
    for hh in HOURS_25:
        temps_h: dict[str, float | None] = {}
        feels_h: dict[str, float | None] = {}
        for city in CITY_ORDER:
            c_rec = raw_issue.get(city, {}) if isinstance(raw_issue.get(city), dict) else {}
            t = _valid_number((c_rec.get("TMP") or {}).get(hh), -60.0, 60.0)
            w = _valid_number((c_rec.get("WSD") or {}).get(hh), 0.0, 100.0)
            r = _valid_number((c_rec.get("REH") or {}).get(hh), 0.0, 100.0)
            # 도시별 체감온도 0.1℃ 반올림 후 8대도시 가중합(0.01℃)
            f_r1 = city_feel_temp_rounded(t, r, w)
            temps_h[city] = t
            feels_h[city] = f_r1
            cities_25[city]["temp"].append(round_half_up_1(t))
            cities_25[city]["feel"].append(f_r1)
            cities_25[city]["wsd"].append(round_half_up_1(w))
            cities_25[city]["reh"].append(round_half_up_1(r))
            if hh != "24" and t is not None:
                has_any = True

        wt_25.append(weighted_8city(temps_h, "0.01"))
        wf_25.append(weighted_8city(feels_h, "0.01"))
        st_25.append(round_half_up_1(temps_h.get("서울")))

    if not has_any:
        return None

    weighted_temp = wt_25[:24]
    weighted_feel = wf_25[:24]
    seoul_temp = st_25[:24]
    cities_out = {
        c: {k: v[:24] for k, v in cities_25[c].items()} for c in CITY_ORDER
    }
    next_00 = {
        "weighted_temp": wt_25[24],
        "weighted_feel": wf_25[24],
        "seoul_temp": st_25[24],
        "cities": {c: {k: cities_25[c][k][24] for k in ("temp", "feel", "wsd", "reh")} for c in CITY_ORDER},
    }

    return {
        "issue": issue,
        "base_date": base_date,
        "issue_hour": int(issue[8:10]),
        "target_date": target_date,
        "hours": list(range(1, 25)),
        "fcst_times": [f"{hh}:00" for hh in HOURS_24],
        "weighted_temp": weighted_temp,
        "weighted_feel": weighted_feel,
        "seoul_temp": seoul_temp,
        "next_00": next_00,
        "complete_weighted_temp": all(v is not None for v in weighted_temp),
        "complete_weighted_feel": all(v is not None for v in weighted_feel),
        "complete_seoul_temp": all(v is not None for v in seoul_temp),
        "cities": cities_out,
    }


def slice_issue_for_mode(rec: dict, hour_mode: str = "00_23") -> dict:
    """hour_mode='00_23' (D+1 00:00~23:00 -> 1~24시) 또는 '01_24' (D+1 01:00~익일 00:00 -> 1~24시)."""
    if hour_mode != "01_24":
        return rec
    n0 = rec.get("next_00") or {}
    n0_cities = n0.get("cities") or {}
    cities_shifted = {}
    for c in CITY_ORDER:
        src_c = (rec.get("cities") or {}).get(c) or {}
        dst_c = {}
        for k in ("temp", "feel", "wsd", "reh"):
            arr = list(src_c.get(k) or [None] * 24)
            dst_c[k] = arr[1:24] + [(n0_cities.get(c) or {}).get(k)]
        cities_shifted[c] = dst_c
    return {
        **rec,
        "fcst_times": [f"{h:02d}:00" for h in range(1, 24)] + ["24:00(익일00:00)"],
        "weighted_temp": list(rec["weighted_temp"][1:24]) + [n0.get("weighted_temp")],
        "weighted_feel": list(rec["weighted_feel"][1:24]) + [n0.get("weighted_feel")],
        "seoul_temp": list(rec["seoul_temp"][1:24]) + [n0.get("seoul_temp")],
        "cities": cities_shifted,
    }


def _merge_published_summary(existing: dict | None, fresh: dict | None) -> dict | None:
    """배포 스냅샷 무회귀 병합: 새 값이 결측(None)일 때만 기존 유효 값을 보존."""
    if not existing:
        return fresh
    if not fresh:
        return existing

    def merge_list(old_list, new_list):
        if not isinstance(old_list, list) or len(old_list) != 24:
            return new_list
        if not isinstance(new_list, list) or len(new_list) != 24:
            return old_list
        return [nv if nv is not None else ov for ov, nv in zip(old_list, new_list)]

    merged = dict(fresh)
    for field in ("weighted_temp", "weighted_feel", "seoul_temp"):
        merged[field] = merge_list(existing.get(field), fresh.get(field))
    merged["complete_weighted_temp"] = all(v is not None for v in merged["weighted_temp"])
    merged["complete_weighted_feel"] = all(v is not None for v in merged["weighted_feel"])
    merged["complete_seoul_temp"] = all(v is not None for v in merged["seoul_temp"])

    old_n0 = existing.get("next_00") if isinstance(existing.get("next_00"), dict) else {}
    new_n0 = fresh.get("next_00") if isinstance(fresh.get("next_00"), dict) else {}
    n0_cities = {}
    for city in CITY_ORDER:
        oc = (old_n0.get("cities") or {}).get(city) or {}
        nc = (new_n0.get("cities") or {}).get(city) or {}
        n0_cities[city] = {
            k: (nc.get(k) if nc.get(k) is not None else oc.get(k))
            for k in ("temp", "feel", "wsd", "reh")
        }
    merged["next_00"] = {
        "weighted_temp": new_n0.get("weighted_temp") if new_n0.get("weighted_temp") is not None else old_n0.get("weighted_temp"),
        "weighted_feel": new_n0.get("weighted_feel") if new_n0.get("weighted_feel") is not None else old_n0.get("weighted_feel"),
        "seoul_temp": new_n0.get("seoul_temp") if new_n0.get("seoul_temp") is not None else old_n0.get("seoul_temp"),
        "cities": n0_cities,
    }

    cities: dict[str, dict[str, list[float | None]]] = {}
    old_cities = existing.get("cities") if isinstance(existing.get("cities"), dict) else {}
    new_cities = fresh.get("cities") if isinstance(fresh.get("cities"), dict) else {}
    for city in CITY_ORDER:
        oc = old_cities.get(city) if isinstance(old_cities.get(city), dict) else {}
        nc = new_cities.get(city) if isinstance(new_cities.get(city), dict) else {}
        cities[city] = {
            k: merge_list(oc.get(k, [None] * 24), nc.get(k, [None] * 24))
            for k in ("temp", "feel", "wsd", "reh")
        }
    merged["cities"] = cities
    return merged


def _observations(verif: Path, days: set[str]) -> dict:
    """월별 KST ASOS 자료를 한 번씩 읽고 해당 발표일의 8개 지점만 남긴다."""
    stations = {str(CITY_OBS_STN[c]): c for c in CITY_ORDER}
    obs = {}
    for month in sorted({d[:6] for d in days}):
        path = verif / "obs" / f"{month[:4]}-{month[4:]}.csv"
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                city = stations.get(row.get("STN"))
                stamp = (row.get("TM") or "")[:13].replace("-", "").replace(" ", "")
                if city and stamp[:8] in days and len(stamp) == 10:
                    obs[stamp, city] = (row.get("TA"), row.get("WS"), row.get("HM"))
    return obs


def hourly_rows(issue: str, raw: dict, obs: dict, prior=None) -> list:
    """D 01~24, D+1 01~24. 각 행은 전국기온, 가중체감, 서울기온 순서."""
    result = []
    for hour in range(1, 49):
        temps, feels = {}, {}
        for city in CITY_ORDER:
            if hour <= int(issue[8:]):
                t, w, r = obs.get((issue[:8] + f"{hour:02d}", city), (None,) * 3)
            else:
                key = f"D{hour:02d}" if hour < 24 else f"{hour - 24:02d}"
                fields = raw.get(city, {})
                t, w, r = (fields.get(cat, {}).get(key) for cat in CATS)
            temps[city] = _valid_number(t, -60, 60)
            feels[city] = city_feel_temp_rounded(temps[city], r, w)
        values = [weighted_8city(temps, "0.1"), weighted_8city(feels), round_half_up_1(temps["서울"])]
        # 고속 발표와 정시 관측 작업이 엇갈려도 동일 발표의 기존 값은 보존한다.
        if prior and len(prior) == 48:
            values = [old if new is None else new for new, old in zip(values, prior[hour - 1])]
        result.append(values)
    return result


def export(site_dir: str | Path, verif_dir: str | Path = VERIF_DIR, kmafcst_fallback_days: int = 32) -> dict:
    """verification/vilage_d1 (+ 최근 kmafcst 보조) → site_build/vilage_d1/{index.json, days/YYYYMMDD.json}."""
    verif = Path(verif_dir)
    dest = Path(site_dir) / ARCHIVE_SUBDIR
    days_dir = dest / "days"
    days_dir.mkdir(parents=True, exist_ok=True)

    raw_by_issue: dict[str, dict] = {}

    # 1) 기존 kmafcst 원캐시(최근 N일)에서 과거 05/11/17시 발표분 보조 적재
    kmafcst_files = sorted((verif / "kmafcst").glob("????????.json"))
    if kmafcst_fallback_days > 0:
        kmafcst_files = kmafcst_files[-kmafcst_fallback_days:]
    for fp in kmafcst_files:
        doc = _read_json(fp)
        for issue, entry in doc.items():
            if re.fullmatch(r"\d{10}", issue):
                extracted = _raw_from_kmafcst_entry(issue, entry)
                if extracted:
                    raw_by_issue[issue] = _merge_raw_issue(raw_by_issue.get(issue), extracted)

    # 2) 전용 8회 아카이브(verification/vilage_d1/*.json) 병합 (REH 포함, 최우선)
    for fp in sorted((verif / ARCHIVE_SUBDIR).glob("????????.json")):
        doc = _read_json(fp)
        for issue, entry in doc.items():
            if re.fullmatch(r"\d{10}", issue) and isinstance(entry, dict):
                raw_by_issue[issue] = _merge_raw_issue(raw_by_issue.get(issue), entry)

    grouped_new: dict[str, dict[str, dict]] = {}
    for issue in sorted(raw_by_issue):
        summary = build_issue_summary(issue, raw_by_issue[issue])
        if summary is not None:
            grouped_new.setdefault(issue[:8], {})[issue] = summary

    # 3) 이미 site-data 에 발행되어 있던 일자별 JSON 과 무회귀 병합
    all_base_dates = sorted(
        set(grouped_new.keys())
        | {p.stem for p in days_dir.glob("????????.json") if re.fullmatch(r"\d{8}", p.stem)}
    )

    obs = _observations(verif, set(all_base_dates))
    day_entries: list[dict] = []
    total_issues = 0
    for base_date in all_base_dates:
        day_path = days_dir / f"{base_date}.json"
        existing_doc = _read_json(day_path)
        existing_issues = existing_doc.get("issues") if isinstance(existing_doc.get("issues"), dict) else {}
        fresh_issues = grouped_new.get(base_date, {})

        merged_issues: dict[str, dict] = {}
        for issue in sorted(set(existing_issues.keys()) | set(fresh_issues.keys())):
            if not re.fullmatch(r"\d{10}", issue) or issue[:8] != base_date:
                continue
            m = _merge_published_summary(existing_issues.get(issue), fresh_issues.get(issue))
            if m is not None:
                prior = existing_issues.get(issue, {}).get("rows48")
                m["rows48"] = hourly_rows(issue, raw_by_issue.get(issue, {}), obs, prior)
                merged_issues[issue] = m

        if not merged_issues:
            continue

        target_date = target_date_for_issue(base_date + "00")
        payload = {
            "schema": SCHEMA_VERSION,
            "base_date": base_date,
            "target_date": target_date,
            "hour_rule": "rows48: D 및 D+1 각 01~24시 KST, 발표시각까지 실적",
            "city_order": list(CITY_ORDER),
            "weights": {c: float(w) for c, w in WEIGHTS.items()},
            "issues": merged_issues,
        }
        _write_json(day_path, payload)
        issue_list = sorted(merged_issues.keys())
        total_issues += len(issue_list)
        day_entries.append({
            "base_date": base_date,
            "target_date": target_date,
            "issues": issue_list,
            "file": f"days/{base_date}.json",
        })

    index_payload = {
        "schema": SCHEMA_VERSION,
        "timezone": "Asia/Seoul",
        "base_hours": list(BASE_HOURS),
        "hour_rule": "rows48: D 및 D+1 각 01~24시 KST, 발표시각까지 실적",
        "city_order": list(CITY_ORDER),
        "weights": {c: float(w) for c, w in WEIGHTS.items()},
        "days": day_entries,
    }
    _write_json(dest / "index.json", index_payload)
    print(f"[동네예보 D+1] 사이트 내보내기: 발표일 {len(day_entries)}일, 발표 {total_issues}건")
    return index_payload


# ── 표준 OpenXML (.xlsx) 생성기 (외부 패키지 불필요, 로컬 CLI·검증 공용) ──

def _xml_esc(text: str) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _col_ref(col_idx_1: int) -> str:
    s = ""
    n = col_idx_1
    while n > 0:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def _stats(vals: list[float | None], places: str = "0.01") -> tuple[float | None, float | None, float | None]:
    valid = [v for v in vals if v is not None and math.isfinite(v)]
    if not valid:
        return None, None, None
    avg = round_half_up(sum(valid) / len(valid), places)
    return avg, round_half_up(min(valid), places), round_half_up(max(valid), places)


def _fmt_ymd(ymd: str) -> str:
    return f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"


def _sheet_xml(rows: list[list[tuple[object, int]]], col_widths: list[float], freeze_row: int = 5) -> str:
    cols_xml = "".join(
        f'<col min="{i}" max="{i}" width="{w}" customWidth="1"/>'
        for i, w in enumerate(col_widths, start=1)
    )
    rows_xml: list[str] = []
    for r_idx, row in enumerate(rows, start=1):
        cells_xml: list[str] = []
        for c_idx, (val, style) in enumerate(row, start=1):
            ref = f"{_col_ref(c_idx)}{r_idx}"
            if val is None or val == "":
                cells_xml.append(f'<c r="{ref}" s="{style}"/>')
            elif isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val):
                cells_xml.append(f'<c r="{ref}" s="{style}"><v>{val}</v></c>')
            else:
                cells_xml.append(
                    f'<c r="{ref}" s="{style}" t="inlineStr"><is><t xml:space="preserve">{_xml_esc(str(val))}</t></is></c>'
                )
        rows_xml.append(f'<row r="{r_idx}">{"".join(cells_xml)}</row>')

    pane_xml = ""
    if freeze_row > 0:
        pane_xml = (
            f'<sheetViews><sheetView workbookViewId="0">'
            f'<pane ySplit="{freeze_row}" topLeftCell="A{freeze_row + 1}" activePane="bottomLeft" state="frozen"/>'
            f"</sheetView></sheetViews>"
        )
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f"{pane_xml}"
        f"<cols>{cols_xml}</cols>"
        f'<sheetData>{"".join(rows_xml)}</sheetData>'
        "</worksheet>"
    )


def _issue_summary_rows(rec_raw: dict, hour_mode: str = "00_23") -> tuple[list[list[tuple[object, int]]], list[float]]:
    rec = slice_issue_for_mode(rec_raw, hour_mode)
    issue = rec["issue"]
    base_fmt = f"{_fmt_ymd(issue[:8])} {issue[8:10]}:00 KST"
    target_fmt = _fmt_ymd(rec["target_date"])
    rule_label = "1~24시 = 01:00~익일00:00" if hour_mode == "01_24" else "1~24시 = 00:00~23:00"
    span_label = "01:00~24:00" if hour_mode == "01_24" else "00:00~23:00"
    rows: list[list[tuple[object, int]]] = [
        [(f"기상청 동네예보(단기예보) D+1 시간별 기온 데이터 ({issue[8:10]}시 발표)", 1), ("", 0), ("", 0), ("", 0), ("", 0)],
        [(f"발표시각: {base_fmt}", 0), ("", 0), (f"예보 대상일(D+1): {target_fmt}", 0), ("", 0), (f"시간기준: {rule_label}", 0)],
        [("가중치: 서울 43.76% · 부산 21.94% · 대구 8.38% · 광주 6.47% · 대전 6.33% · 인천 5.58% · 수원 4.48% · 원주 3.06%", 0), ("", 0), ("", 0), ("", 0), ("", 0)],
        [("", 0), ("", 0), ("", 0), ("", 0), ("", 0)],
        [("시간(1~24시)", 2), ("예보시각(KST)", 2), ("8대도시 가중기온(℃)", 2), ("8대도시 가중체감온도(℃)", 2), ("서울기온(℃)", 2)],
    ]
    wt = rec["weighted_temp"]
    wf = rec["weighted_feel"]
    st = rec["seoul_temp"]
    ft = rec.get("fcst_times") or [f"{h:02d}:00" for h in range(24)]
    for idx in range(24):
        rows.append([
            (idx + 1, 3),
            (ft[idx], 4),
            (wt[idx], 8),
            (wf[idx], 8),
            (st[idx], 5),
        ])
    wt_avg, wt_min, wt_max = _stats(wt, "0.01")
    wf_avg, wf_min, wf_max = _stats(wf, "0.01")
    st_avg, st_min, st_max = _stats(st, "0.1")
    rows.append([("평균", 6), (span_label, 6), (wt_avg, 9), (wf_avg, 9), (st_avg, 7)])
    rows.append([("최저", 6), (span_label, 6), (wt_min, 9), (wf_min, 9), (st_min, 7)])
    rows.append([("최고", 6), (span_label, 6), (wt_max, 9), (wf_max, 9), (st_max, 7)])
    return rows, [14.0, 17.0, 22.0, 24.0, 16.0]


def _issue_detail_rows(rec_raw: dict, hour_mode: str = "00_23") -> tuple[list[list[tuple[object, int]]], list[float]]:
    rec = slice_issue_for_mode(rec_raw, hour_mode)
    issue = rec["issue"]
    target_fmt = _fmt_ymd(rec["target_date"])
    header = [("시간(1~24시)", 2), ("예보시각(KST)", 2)]
    for city in CITY_ORDER:
        pct = float(WEIGHTS[city] * Decimal("100"))
        header.append((f"{city} 기온(℃) [{pct:.2f}%]", 2))
    for city in CITY_ORDER:
        header.append((f"{city} 체감(℃)", 2))
    for city in CITY_ORDER:
        header.append((f"{city} 풍속(m/s)", 2))
    for city in CITY_ORDER:
        header.append((f"{city} 습도(%)", 2))

    ncols = len(header)
    pad = lambda items: items + [("", 0)] * (ncols - len(items))
    rows: list[list[tuple[object, int]]] = [
        pad([(f"8대도시 상세 원자료 및 도시별 체감온도 — {_fmt_ymd(issue[:8])} {issue[8:10]}시 발표 (대상일 D+1: {target_fmt})", 1)]),
        pad([("체감온도: 기상청 공식 도시별 산출(0.1℃ 반올림) 후 8대도시 가중합(0.01℃ 반올림)", 0)]),
        pad([("", 0)]),
        pad([("", 0)]),
        header,
    ]
    cities = rec["cities"]
    ft = rec.get("fcst_times") or [f"{h:02d}:00" for h in range(24)]
    for idx in range(24):
        r: list[tuple[object, int]] = [(idx + 1, 3), (ft[idx], 4)]
        for city in CITY_ORDER:
            r.append((cities[city]["temp"][idx], 5))
        for city in CITY_ORDER:
            r.append((cities[city]["feel"][idx], 5))
        for city in CITY_ORDER:
            r.append((cities[city]["wsd"][idx], 5))
        for city in CITY_ORDER:
            r.append((cities[city]["reh"][idx], 3))
        rows.append(r)
    widths = [13.0, 16.0] + [18.0] * 8 + [14.0] * 24
    return rows, widths


def _day_compare_rows(base_date: str, target_date: str, issues_map: dict[str, dict], hour_mode: str = "00_23") -> tuple[list[list[tuple[object, int]]], list[float]]:
    ordered = [slice_issue_for_mode(issues_map[k], hour_mode) for k in sorted(issues_map)]
    header: list[tuple[object, int]] = [("시간(1~24시)", 2), ("예보시각(KST)", 2)]
    for metric_label in ("8대도시 가중기온(℃)", "8대도시 가중체감온도(℃)", "서울기온(℃)"):
        for rec in ordered:
            header.append((f"{rec['issue'][8:10]}시발표 {metric_label}", 2))
    ncols = len(header)
    pad = lambda items: items + [("", 0)] * (ncols - len(items))
    rule_label = "1~24시 = D+1 01:00~익일 00:00 KST" if hour_mode == "01_24" else "1~24시 = D+1 00:00~23:00 KST"
    rows: list[list[tuple[object, int]]] = [
        pad([(f"기상청 동네예보 발표시각별 D+1 비교 — 발표일 {_fmt_ymd(base_date)} / 대상일(D+1) {_fmt_ymd(target_date)}", 1)]),
        pad([(f"수록 발표시각({len(ordered)}건): " + ", ".join(f"{r['issue'][8:10]}시" for r in ordered), 0)]),
        pad([(f"시간기준: {rule_label}", 0)]),
        pad([("", 0)]),
        header,
    ]
    ft = ordered[0].get("fcst_times") if ordered else [f"{h:02d}:00" for h in range(24)]
    for idx in range(24):
        r: list[tuple[object, int]] = [(idx + 1, 3), (ft[idx], 4)]
        for field, style in (("weighted_temp", 8), ("weighted_feel", 8), ("seoul_temp", 5)):
            for rec in ordered:
                r.append((rec[field][idx], style))
        rows.append(r)
    widths = [13.0, 16.0] + [23.0] * (3 * len(ordered))
    return rows, widths


def build_xlsx_bytes(sheets: list[tuple[str, list[list[tuple[object, int]]], list[float]]]) -> bytes:
    """표준 OpenXML .xlsx 바이트 생성."""
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<numFmts count="2">'
        '<numFmt numFmtId="164" formatCode="0.0"/>'
        '<numFmt numFmtId="165" formatCode="0.00"/>'
        '</numFmts>'
        '<fonts count="3">'
        '<font><sz val="10"/><name val="맑은 고딕"/></font>'
        '<font><b/><sz val="12"/><name val="맑은 고딕"/></font>'
        '<font><b/><sz val="10"/><name val="맑은 고딕"/></font>'
        "</fonts>"
        '<fills count="4">'
        '<fill><patternFill patternType="none"/></fill>'
        '<fill><patternFill patternType="gray125"/></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFEAF1FB"/></patternFill></fill>'
        '<fill><patternFill patternType="solid"><fgColor rgb="FFF4F6F9"/></patternFill></fill>'
        "</fills>"
        '<borders count="2">'
        "<border><left/><right/><top/><bottom/><diagonal/></border>"
        '<border>'
        '<left style="thin"><color rgb="FFD0D7DE"/></left>'
        '<right style="thin"><color rgb="FFD0D7DE"/></right>'
        '<top style="thin"><color rgb="FFD0D7DE"/></top>'
        '<bottom style="thin"><color rgb="FFD0D7DE"/></bottom>'
        "<diagonal/>"
        "</border>"
        "</borders>"
        '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
        '<cellXfs count="10">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/>'
        '<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="1" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
        '<xf numFmtId="164" fontId="2" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        '<xf numFmtId="165" fontId="2" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>'
        "</cellXfs>"
        '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
        "</styleSheet>"
    )

    wb_sheets = []
    wb_rels = []
    ct_overrides = [
        '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
        '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ]

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for idx, (name, rows, widths) in enumerate(sheets, start=1):
            safe_name = re.sub(r"[:\\/?*\[\]]", "_", name)[:31] or f"Sheet{idx}"
            wb_sheets.append(f'<sheet name="{_xml_esc(safe_name)}" sheetId="{idx}" r:id="rId{idx}"/>')
            wb_rels.append(
                f'<Relationship Id="rId{idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{idx}.xml"/>'
            )
            ct_overrides.append(
                f'<Override PartName="/xl/worksheets/sheet{idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            )
            zf.writestr(f"xl/worksheets/sheet{idx}.xml", _sheet_xml(rows, widths))

        wb_rels.append(
            f'<Relationship Id="rId{len(sheets) + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
        )
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            f'{"".join(ct_overrides)}'
            "</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        zf.writestr(
            "xl/workbook.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets>{"".join(wb_sheets)}</sheets>'
            "</workbook>",
        )
        zf.writestr(
            "xl/_rels/workbook.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'{"".join(wb_rels)}'
            "</Relationships>",
        )
        zf.writestr("xl/styles.xml", styles_xml)
    return buf.getvalue()


def build_issue_xlsx(rec: dict, hour_mode: str = "00_23") -> bytes:
    s1_rows, s1_w = _issue_summary_rows(rec, hour_mode)
    s2_rows, s2_w = _issue_detail_rows(rec, hour_mode)
    return build_xlsx_bytes([
        ("D+1_요약(1-24시)", s1_rows, s1_w),
        ("8대도시_상세", s2_rows, s2_w),
    ])


def build_day_bundle_xlsx(day_doc: dict, hour_mode: str = "00_23") -> bytes:
    issues_map = day_doc["issues"]
    cmp_rows, cmp_w = _day_compare_rows(day_doc["base_date"], day_doc["target_date"], issues_map, hour_mode)
    sheets = [("발표시각별_비교", cmp_rows, cmp_w)]
    for issue in sorted(issues_map):
        s_rows, s_w = _issue_summary_rows(issues_map[issue], hour_mode)
        sheets.append((f"{issue[8:10]}시발표", s_rows, s_w))
    return build_xlsx_bytes(sheets)


def publish_site_data(verif_dir: str | Path = VERIF_DIR, attempts: int = 6) -> bool:
    """site-data 전체 체크아웃·R2 동기화 없이 vilage_d1/* 경로만 낙관적 잠금으로 고속 갱신한다."""
    import random
    import subprocess
    import sys
    import tempfile
    import time

    def git(*args: str, env: dict | None = None) -> str:
        return subprocess.check_output(["git", *args], env=env, text=True).strip()

    for attempt in range(1, attempts + 1):
        fetched = subprocess.run(
            ["git", "fetch", "-q", "--depth=1", "origin", "site-data"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        base = git("rev-parse", "FETCH_HEAD") if fetched.returncode == 0 else ""

        with tempfile.TemporaryDirectory(prefix="vilage-d1-site-") as td:
            td_path = Path(td)
            stage_site = td_path / "site"
            stage_site.mkdir()

            old_blobs: dict[str, str] = {}
            if base:
                listing = git("ls-tree", "-r", base, "--", ARCHIVE_SUBDIR)
                for line in listing.splitlines():
                    if not line.strip():
                        continue
                    meta, rel_path = line.split("\t", 1)
                    sha = meta.split()[2]
                    old_blobs[rel_path] = sha
                    target_file = stage_site / rel_path
                    target_file.parent.mkdir(parents=True, exist_ok=True)
                    blob_bytes = subprocess.check_output(["git", "cat-file", "blob", sha])
                    target_file.write_bytes(blob_bytes)

            export(stage_site, verif_dir)

            new_blobs: dict[str, str] = {}
            for fp in sorted((stage_site / ARCHIVE_SUBDIR).rglob("*")):
                if fp.is_file():
                    rel = fp.relative_to(stage_site).as_posix()
                    new_blobs[rel] = git("hash-object", "-w", str(fp))

            if new_blobs == old_blobs:
                print("[동네예보 D+1] site-data 변경 없음 — 부분 발행 생략")
                return False

            idx_env = dict(os.environ, GIT_INDEX_FILE=str(td_path / "git-index"))
            if base:
                git("read-tree", base, env=idx_env)
            for rel, sha in sorted(new_blobs.items()):
                git("update-index", "--add", "--cacheinfo", "100644", sha, rel, env=idx_env)

            tree = git("write-tree", env=idx_env)
            stamp = dt.datetime.now(KST).strftime("%Y-%m-%d %H:%M KST")
            commit = git("commit-tree", tree, "-m", f"vilage-d1 {stamp}")
            push_res = subprocess.run(
                [
                    "git",
                    "push",
                    "-q",
                    f"--force-with-lease=refs/heads/site-data:{base}",
                    "origin",
                    f"{commit}:refs/heads/site-data",
                ]
            )
            if push_res.returncode == 0:
                print(f"[동네예보 D+1] site-data 고속 부분 발행 완료 ({commit[:7]}, 시도 {attempt})")
                mirror = Path(__file__).resolve().parent / "tools" / "mirror_pages.py"
                if mirror.is_file():
                    subprocess.run([sys.executable, str(mirror)], check=True)
                return True
            print(f"::warning::[동네예보 D+1] site-data 경합 — 재시도 {attempt}/{attempts}")
            if attempt < attempts:
                time.sleep(random.uniform(3.0, 8.0))
    raise RuntimeError("site-data 부분 발행 실패 (경합 재시도 초과)")


def main() -> None:
    p = argparse.ArgumentParser(description="기상청 동네예보(단기) 8회 발표별 D+1 가중기온 수집·내보내기")
    p.add_argument("--collect", action="store_true", help="가용한 최신 발표분 수집 후 verification/vilage_d1 에 저장")
    p.add_argument("--lookback-days", type=int, default=1, help="수집 확인 과거 일수 (기본 1 = 어제+오늘)")
    p.add_argument("--grace-minutes", type=int, default=15, help="발표 후 가용 판정 최소 유예 분 (기본 15, 고속 수집은 10)")
    p.add_argument("--wait-latest-sec", type=int, default=0, help="최신 발표 NODATA 시 개방 대기 최대 초 (기본 0)")
    p.add_argument("--export-site", metavar="SITE_DIR", help="사이트 배포 폴더로 JSON 내보내기")
    p.add_argument("--publish-site-data", action="store_true", help="site-data 브랜치의 vilage_d1/* 경로만 고속 부분 발행")
    p.add_argument("--xlsx", metavar="OUT_XLSX", help="특정 발표(--issue) 또는 발표일(--base-date) 엑셀 파일 저장")
    p.add_argument("--issue", help="엑셀 출력할 발표시각 YYYYMMDDHH")
    p.add_argument("--base-date", help="전 발표 묶음 엑셀을 출력할 발표일 YYYYMMDD")
    p.add_argument("--hour-mode", choices=("00_23", "01_24"), default="00_23", help="1~24시 매핑 기준 (기본 00_23)")
    args = p.parse_args()

    if args.collect:
        collect(
            VERIF_DIR,
            lookback_days=args.lookback_days,
            grace_minutes=args.grace_minutes,
            wait_latest_sec=args.wait_latest_sec,
        )
    if args.export_site:
        export(args.export_site, VERIF_DIR)
    if args.publish_site_data:
        publish_site_data(VERIF_DIR)
    if args.xlsx:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            export(tmp, VERIF_DIR)
            if args.issue:
                day_doc = _read_json(Path(tmp) / ARCHIVE_SUBDIR / "days" / f"{args.issue[:8]}.json")
                rec = (day_doc.get("issues") or {}).get(args.issue)
                if not rec:
                    raise SystemExit(f"발표시각 자료 없음: {args.issue}")
                Path(args.xlsx).write_bytes(build_issue_xlsx(rec, args.hour_mode))
            elif args.base_date:
                day_doc = _read_json(Path(tmp) / ARCHIVE_SUBDIR / "days" / f"{args.base_date}.json")
                if not day_doc.get("issues"):
                    raise SystemExit(f"발표일 자료 없음: {args.base_date}")
                Path(args.xlsx).write_bytes(build_day_bundle_xlsx(day_doc, args.hour_mode))
            else:
                raise SystemExit("--xlsx 사용 시 --issue 또는 --base-date 를 지정하세요.")


if __name__ == "__main__":
    main()
