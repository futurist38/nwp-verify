# -*- coding: utf-8 -*-
"""에너지기상 메인 탭(V2) 정적 데이터 조립 및 풍력단지·서울 평년 보조 수집 모듈.

원칙:
  · 런타임 유료 API·LLM·DB 호출 0건 — 사이트 발행 시 `energy_main/latest.json` 정적 파일 1개로 조립.
  · 모든 수치는 기상청 공식 단기·중기예보 및 ASOS 실측 원자료만 사용하며 결측을 추정·보간하지 않는다.
  · 8대도시 전국가중기온은 8개 도시 값이 모두 유효할 때만 Decimal ROUND_HALF_UP(0.1℃)으로 산출한다.
  · 예비특보는 반드시 '발표'로 표기하며('발효' 금지), 전력수요·태양광·풍력과 무관하거나 특보가 없는 평시에는
    빈 배열을 내보내 화면에서 배너가 0px로 완전히 숨겨지게 한다.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import datetime as dt
from decimal import Decimal, ROUND_HALF_UP
from functools import lru_cache
import json
import math
import os
from pathlib import Path
import re
from statistics import median

from config import BASE_DIR, CITIES, VERIF_DIR
from energy_runtime.mid_cycle import scheduled_issue

KST = dt.timezone(dt.timedelta(hours=9))
SCHEMA_VERSION = 1

CITY_ORDER = ("서울", "인천", "수원", "원주", "대전", "대구", "부산", "광주")
MAP_CITIES = (*CITY_ORDER, "제주")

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

CITY_STN: dict[str, int] = {
    "서울": 108,
    "인천": 112,
    "수원": 119,
    "원주": 114,
    "대전": 133,
    "대구": 143,
    "광주": 156,
    "부산": 159,
    "제주": 184,
}

# 전력거래소 『2025년도 발전설비현황』(2025.12.31 기준) 풍력 5대 권역·9대 집적권 인접 ASOS 지점
WIND_STATIONS_META: dict[str, dict] = {
    "평창·대관령": {"stn": 100, "stn_name": "대관령", "lat": 37.67713, "lon": 128.71834},
    "태백·정선":   {"stn": 216, "stn_name": "태백",   "lat": 37.17038, "lon": 128.98929},
    "영양·봉화":   {"stn": 276, "stn_name": "청송",   "lat": 36.43510, "lon": 129.04005},
    "영덕·울진":   {"stn": 277, "stn_name": "영덕",   "lat": 36.53337, "lon": 129.40926},
    "양산·경남":   {"stn": 257, "stn_name": "양산",   "lat": 35.30737, "lon": 129.02009},
    "영광·서남해": {"stn": 252, "stn_name": "영광",   "lat": 35.28366, "lon": 126.47784},
    "신안·자은":   {"stn": 165, "stn_name": "목포",   "lat": 34.81732, "lon": 126.38151},
    "제주서부":    {"stn": 185, "stn_name": "고산",   "lat": 33.29382, "lon": 126.16283},
    "제주동부":    {"stn": 188, "stn_name": "성산",   "lat": 33.38677, "lon": 126.88020},
}

DIR16 = (
    "북", "북북동", "북동", "동북동", "동", "동남동", "남동", "남남동",
    "남", "남남서", "남서", "서남서", "서", "서북서", "북서", "북북서",
)

ENERGY_WARNING_ORDER = ("태풍", "한파", "폭염", "열대야", "대설", "강풍", "호우")
TERCILE_Z = 0.4307272992954576  # Φ⁻¹(2/3): 일평년 평균 ± 0.43σ


def now_kst() -> dt.datetime:
    return dt.datetime.now(KST).replace(tzinfo=None)


def finite_num(value, lo: float = -80.0, hi: float = 120.0) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) and lo <= v <= hi else None


def round_half_up_1(value: float | None) -> float | None:
    if value is None or not math.isfinite(value):
        return None
    return float(Decimal(str(value)).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def round_half_up_0(value: float | None) -> int | None:
    if value is None or not math.isfinite(value):
        return None
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def weighted_8city_1(values: dict[str, float | None]) -> float | None:
    """8대도시 전체 값이 유효할 때만 Decimal 가중합(0.1℃ ROUND_HALF_UP). 결측 시 재정규화 금지."""
    cleaned: dict[str, Decimal] = {}
    for city, w in WEIGHTS.items():
        v = finite_num(values.get(city), -80.0, 80.0)
        if v is None:
            return None
        cleaned[city] = Decimal(str(v))
    total = sum(cleaned[c] * WEIGHTS[c] for c in WEIGHTS)
    return float(total.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def deg_to_dir16(deg: float | None) -> str | None:
    v = finite_num(deg, -360.0, 720.0)
    if v is None:
        return None
    return DIR16[int(((v % 360.0) + 11.25) // 22.5) % 16]


def _read_json(path: Path) -> dict | list | None:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def _atomic_write_json(path: Path, payload: dict, *, compact: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        if compact
        else json.dumps(payload, ensure_ascii=False, indent=2)
    ) + "\n"
    if path.is_file():
        try:
            if path.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


# ── 1. 육상 기상특보 조건부 1줄 배너 정제 ─────────────────────────────────
def _compact_area_name(area: str) -> str:
    s = area.strip()
    for suffix in ("특별시", "광역시", "특별자치시", "특별자치도"):
        if s.endswith(suffix) and len(s) > len(suffix):
            return s[: -len(suffix)]
    return s


_REGION_ORDER = ("수도권", "강원", "충청", "호남", "경북", "경남", "제주")
_MTN_ISLAND_KEYWORDS = (
    "산지", "산간", "중산간", "울릉도", "독도",
    "서해5도", "백령도", "흑산도", "홍도", "추자도", "거문도", "초도", "가거도",
)
_AREA_REGION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("강원", (
        "강원", "춘천", "원주", "강릉", "동해", "태백", "속초", "삼척", "홍천", "횡성",
        "영월", "평창", "정선", "철원", "화천", "양구", "인제", "고성군산지", "고성군평지", "양양", "대관령",
    )),
    ("수도권", (
        "서울", "인천", "경기", "서해5도", "백령도", "수원", "용인", "성남", "고양", "화성",
        "평택", "파주", "포천", "연천", "가평", "양평", "이천", "여주", "안산", "안양",
        "부천", "광명", "시흥", "김포", "의정부", "남양주", "구리", "하남", "오산", "군포",
        "의왕", "과천", "동두천", "양주", "안성", "강화", "옹진",
    )),
    ("충청", (
        "대전", "세종", "충북", "충남", "충청", "청주", "충주", "제천", "보은", "옥천",
        "영동", "증평", "진천", "괴산", "음성", "단양", "천안", "공주", "보령", "아산",
        "서산", "논산", "계룡", "당진", "금산", "부여", "서천", "청양", "홍성", "예산", "태안",
    )),
    ("호남", (
        "광주", "전북", "전남", "전라", "전주", "군산", "익산", "정읍", "남원", "김제",
        "완주", "진안", "무주", "장수", "임실", "순창", "고창", "부안", "목포", "여수",
        "순천", "나주", "광양", "담양", "곡성", "구례", "고흥", "보성", "화순", "장흥",
        "강진", "해남", "영암", "무안", "함평", "영광", "장성", "완도", "진도", "신안",
        "흑산도", "홍도", "거문도",
    )),
    ("경북", (
        "대구", "경북", "경상북", "포항", "경주", "김천", "안동", "구미", "영주", "영천",
        "상주", "문경", "경산", "의성", "청송", "영양", "영덕", "청도", "고령", "성주",
        "칠곡", "예천", "봉화", "울진", "울릉도", "독도", "군위",
    )),
    ("경남", (
        "부산", "울산", "경남", "경상남", "창원", "진주", "통영", "사천", "김해", "밀양",
        "거제", "양산", "의령", "함안", "창녕", "고성", "남해", "하동", "산청", "함양",
        "거창", "합천",
    )),
    ("제주", ("제주", "서귀포", "추자도")),
)
_PARENT_REGION_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("강원", ("강원",)),
    ("수도권", ("서울", "인천", "경기")),
    ("충청", ("대전", "세종", "충청", "충북", "충남")),
    ("호남", ("광주", "전라", "전북", "전남")),
    ("경북", ("대구", "경북", "경상북")),
    ("경남", ("부산", "울산", "경남", "경상남")),
    ("제주", ("제주",)),
)


def _classify_warning_area(area: str, parent: str = "") -> tuple[str, bool]:
    """특보 구역의 광역 권역과 산지·도서 여부를 판정한다."""
    a = area.strip()
    p = parent.strip()
    is_mtn_island = any(k in a for k in _MTN_ISLAND_KEYWORDS)

    if p:
        for reg, tokens in _PARENT_REGION_RULES:
            if any(tok in p for tok in tokens):
                return reg, is_mtn_island

    for reg, tokens in _AREA_REGION_RULES:
        if any(tok in a for tok in tokens):
            return reg, is_mtn_island

    return "", is_mtn_island


def _summarize_region_label(regions: set[str]) -> str:
    """권역 집합을 1~2개 대표 라벨(경북+경남은 영남)로 요약. 3개 이상이면 빈 문자열."""
    ordered = [r for r in _REGION_ORDER if r in regions]
    if not ordered:
        return ""
    if "경북" in ordered and "경남" in ordered:
        collapsed: list[str] = []
        for r in ordered:
            if r == "경북":
                collapsed.append("영남")
            elif r == "경남":
                continue
            else:
                collapsed.append(r)
        ordered = collapsed
    if len(ordered) <= 2:
        return "·".join(ordered)
    return ""


def _build_warning_impacts(areas_by_kind: dict[str, list[tuple[str, str]]]) -> str:
    """특보 종류 × 발효 권역에 맞춘 전력수요·발전설비 영향 문구를 생성한다."""
    if not areas_by_kind:
        return ""

    solar_regions = {"충청", "호남", "경북", "경남", "제주"}
    wind_regions = {"경북", "호남", "강원", "제주", "경남"}
    demand_core = {"수도권", "경북", "경남"}

    def analyze(items: list[tuple[str, str]]) -> dict:
        classified = [_classify_warning_area(a, p) for a, p in items]
        regions = {r for r, _mtn in classified if r}
        has_mtn = any(mtn for _r, mtn in classified)
        all_mtn = bool(classified) and all(mtn for _r, mtn in classified)
        non_mtn_solar = {
            r for r, mtn in classified
            if r in solar_regions and not mtn
        }
        return {
            "regions": regions,
            "has_mtn": has_mtn,
            "all_mtn": all_mtn,
            "non_mtn_solar": non_mtn_solar,
            "label": _summarize_region_label(regions),
        }

    impacts: list[str] = []

    if "한파" in areas_by_kind:
        st = analyze(areas_by_kind["한파"])
        regs = st["regions"]
        lbl = st["label"]
        if regs == {"강원"} or st["all_mtn"]:
            msg = (
                "강원 한파에 따른 설비 동파 및 조간 난방수요 유의"
                if "강원" in regs
                else "산지 한파에 따른 설비 동파 및 조간 난방수요 유의"
            )
        elif len(regs) >= 3 or ("수도권" in regs and bool(regs & {"경북", "경남"})):
            msg = "조간·석간 난방 총수요 증가 유의"
        elif lbl:
            msg = (
                f"{lbl} 중심 조간·석간 난방 총수요 증가 유의"
                if (regs & demand_core)
                else f"{lbl} 중심 조간·석간 난방수요 증가 유의"
            )
        else:
            msg = "조간·석간 난방 총수요 증가 유의"
        impacts.append(msg)

    if "폭염" in areas_by_kind:
        st = analyze(areas_by_kind["폭염"])
        regs = st["regions"]
        lbl = st["label"]
        if regs and regs <= {"강원", "제주"} and lbl:
            msg = f"{lbl} 폭염에 따른 냉방수요 증가 및 설비 과열 유의"
        elif len(regs) >= 3 or ("수도권" in regs and bool(regs & {"경북", "경남"})):
            msg = "주간·석간 냉방 총수요 증가 유의"
        elif lbl:
            msg = f"{lbl} 중심 주간·석간 냉방 총수요 증가 유의"
        else:
            msg = "주간·석간 냉방 총수요 증가 유의"
        impacts.append(msg)

    if "열대야" in areas_by_kind:
        st = analyze(areas_by_kind["열대야"])
        lbl = st["label"]
        msg = f"{lbl} 중심 야간·심야 냉방수요 지속 유의" if lbl else "야간·심야 냉방수요 지속 유의"
        impacts.append(msg)

    if "대설" in areas_by_kind:
        st = analyze(areas_by_kind["대설"])
        regs = st["regions"]
        non_mtn_solar = st["non_mtn_solar"]
        if not non_mtn_solar and (regs == {"강원"} or st["all_mtn"]):
            if "강원" in regs and st["has_mtn"]:
                msg = "강원 산지 적설·결빙에 따른 송배전·풍력 설비 유의"
            elif "강원" in regs:
                msg = "강원 적설에 따른 송배전·발전설비 유의"
            else:
                msg = "산지·도서 적설에 따른 송배전·발전설비 유의"
        elif regs == {"수도권"}:
            msg = "수도권 적설에 따른 송배전 설비·주간 태양광 유의"
        elif non_mtn_solar:
            solar_lbl = _summarize_region_label(non_mtn_solar)
            if "강원" in regs or st["has_mtn"]:
                msg = "적설에 따른 태양광 감소 및 산지·송배전 설비 유의"
            elif solar_lbl:
                msg = f"{solar_lbl} 적설·운량에 따른 태양광 감소 유의"
            else:
                msg = "적설·운량에 따른 태양광 감소 및 설비 유의"
        elif "강원" in regs:
            msg = (
                "강원 산지 적설·결빙에 따른 송배전·풍력 설비 유의"
                if st["has_mtn"]
                else "강원 적설에 따른 송배전·발전설비 유의"
            )
        else:
            msg = "적설에 따른 설비 운영 및 태양광 감소 유의"
        impacts.append(msg)
    elif "호우" in areas_by_kind:
        st = analyze(areas_by_kind["호우"])
        regs = st["regions"]
        non_mtn_solar = st["non_mtn_solar"]
        if not non_mtn_solar and "강원" in regs:
            msg = "강원 호우에 따른 송배전·발전설비 운영 유의"
        elif not non_mtn_solar and st["all_mtn"]:
            msg = "산지·도서 호우에 따른 설비 운영 유의"
        elif regs == {"수도권"}:
            msg = "수도권 강수·운량에 따른 설비 운영·주간 태양광 유의"
        elif non_mtn_solar:
            solar_lbl = _summarize_region_label(non_mtn_solar)
            if "강원" in regs or st["has_mtn"] or not solar_lbl:
                msg = "강수·운량에 따른 주간 태양광 감소 및 설비 유의"
            else:
                msg = f"{solar_lbl} 강수·운량에 따른 주간 태양광 감소 유의"
        else:
            msg = "강수·운량에 따른 주간 태양광 감소 및 설비 유의"
        impacts.append(msg)

    if "태풍" in areas_by_kind:
        st = analyze(areas_by_kind["태풍"])
        if len(st["regions"]) <= 2 and st["label"]:
            msg = f"{st['label']} 태풍 영향 송배전 설비 점검 및 재생에너지 변동 유의"
        else:
            msg = "태풍 영향 송배전 설비 점검 및 풍력·태양광 변동 유의"
        impacts.append(msg)
    elif "강풍" in areas_by_kind:
        st = analyze(areas_by_kind["강풍"])
        regs = st["regions"]
        w_hit = regs & wind_regions
        if w_hit:
            w_lbl = _summarize_region_label(w_hit)
            msg = (
                f"{w_lbl} 풍력 변동 및 송배전 설비 유의"
                if w_lbl
                else "풍력 단지권 출력 변동 및 송배전 설비 유의"
            )
        else:
            msg = (
                f"{st['label']} 강풍에 따른 송배전·태양광 설비 유의"
                if st["label"]
                else "강풍에 따른 송배전·발전설비 유의"
            )
        impacts.append(msg)

    dedup: list[str] = []
    for msg in impacts:
        if msg not in dedup:
            dedup.append(msg)
    return " · ".join(dedup[:3])


def format_warnings(raw_warnings: list[dict] | None, basis_time: str = "") -> dict:
    """전력수요·태양광·풍력 영향 육상특보만 추려 조건부 1줄 배너 구조로 반환한다.
    예비특보는 반드시 '발표'로 표기한다('발효' 금지). 해당 특보가 없으면 active=False, items=[].
    """
    if not raw_warnings:
        return {"active": False, "severe": False, "items": [], "impact": "", "basis": ""}

    grouped: dict[tuple[str, bool, str], list[str]] = {}
    has_severe = False
    areas_by_kind: dict[str, list[tuple[str, str]]] = {}

    for rec in raw_warnings:
        if not isinstance(rec, dict):
            continue
        wrn = str(rec.get("종류", "")).strip()
        if wrn not in ENERGY_WARNING_ORDER:
            continue
        cmd = str(rec.get("명령", "")).strip()
        if "해제" in cmd:
            continue
        lvl = str(rec.get("수준", "")).strip()
        area = str(rec.get("구역", "")).strip()
        parent = str(rec.get("상위구역", "")).strip()
        if not area:
            continue

        is_pre = ("예비" in lvl) or ("예비" in cmd)
        if is_pre:
            kind_label = f"{wrn}예비특보 발표"
            cls = "pre"
        else:
            is_warn_high = "경" in lvl
            if is_warn_high or wrn in ("태풍", "한파"):
                has_severe = True
            lvl_word = "경보" if is_warn_high else ("주의보" if "주의" in lvl or lvl else "특보")
            kind_label = f"{wrn}{lvl_word} 발효"
            cls = "cold" if wrn == "한파" else ("hot" if wrn in ("폭염", "열대야") else "active")

        key = (wrn, is_pre, kind_label + "|" + cls)
        bucket = grouped.setdefault(key, [])
        if area not in bucket:
            bucket.append(area)
        areas_by_kind.setdefault(wrn, []).append((area, parent))

    if not grouped:
        return {"active": False, "severe": False, "items": [], "impact": "", "basis": ""}

    def sort_key(item_key: tuple[str, bool, str]) -> tuple[int, int, int]:
        wrn, is_pre, label_cls = item_key
        is_advisory = 0 if "경보" in label_cls else 1
        return (1 if is_pre else 0, ENERGY_WARNING_ORDER.index(wrn), is_advisory)

    items = []
    for (wrn, _is_pre, label_cls) in sorted(grouped.keys(), key=sort_key):
        kind_label, cls = label_cls.split("|", 1)
        areas = grouped[(wrn, _is_pre, label_cls)]
        short_areas = [_compact_area_name(a) for a in areas]
        if len(short_areas) <= 3:
            area_summary = "·".join(short_areas)
        else:
            area_summary = f"{'·'.join(short_areas[:3])} 외 {len(short_areas) - 3}곳"
        items.append({
            "cls": cls,
            "kind": kind_label,
            "area": area_summary,
            "count": len(areas),
            "detail": ", ".join(areas),
        })

    impact = _build_warning_impacts(areas_by_kind)
    basis = f"기상청 육상특보 현황{f' · {basis_time}' if basis_time else ''}"
    return {
        "active": True,
        "severe": has_severe,
        "items": items,
        "impact": impact,
        "basis": basis,
    }


# ── 2. 평년범위 (전국가중 energy_normals.json + 서울 ASOS 108 1991~2020) ─────
def _percentile_linear(sorted_vals: list[float], q: float) -> float:
    n = len(sorted_vals)
    if n == 1:
        return sorted_vals[0]
    pos = (n - 1) * (q / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


def compute_normals_from_samples(samples_by_mmdd: dict[str, dict[str, list[float]]], min_years: int = 15) -> dict:
    """일별 표본(1991~2020)에서 energy_normals.json 과 동일한 {mean, lower, upper, p10, p90} 산출."""
    out: dict[str, dict] = {}
    for mmdd in sorted(samples_by_mmdd):
        entry = {}
        for key in ("min", "max"):
            vals = sorted(float(v) for v in samples_by_mmdd[mmdd].get(key, []) if finite_num(v) is not None)
            min_req = 5 if mmdd == "02-29" else min_years
            if len(vals) < min_req:
                continue
            mean = sum(vals) / len(vals)
            variance = sum((x - mean) ** 2 for x in vals) / max(1, len(vals) - 1)
            std = math.sqrt(variance)
            entry[key] = {
                "mean": mean,
                "lower": mean - TERCILE_Z * std,
                "upper": mean + TERCILE_Z * std,
                "p10": _percentile_linear(vals, 10.0),
                "p90": _percentile_linear(vals, 90.0),
            }
        if "min" in entry and "max" in entry:
            out[mmdd] = entry
    return out


def collect_seoul_normals(verif_dir: Path) -> bool:
    """verification/seoul_normals.json 이 없을 때만 ASOS 108(서울) 1991~2020 일자료를 1회 조회해 생성."""
    dest = verif_dir / "seoul_normals.json"
    existing = _read_json(dest)
    if isinstance(existing, dict) and len(existing) >= 365:
        return False

    import requests
    import sslfix
    from kma_vilage import auth_key

    key = auth_key()
    url = "https://apihub-pub.kma.go.kr/api/typ01/url/kma_sfcdd3.php"
    missing_tokens = {"-9", "-9.0", "-99", "-99.0", "-999", "-999.0"}

    def fetch_year(year: int) -> list[tuple[str, float | None, float | None]]:
        r = requests.get(
            url,
            params={"tm1": f"{year}0101", "tm2": f"{year}1231", "stn": "108", "help": 0, "authKey": key},
            timeout=30,
        )
        r.raise_for_status()
        if "#START7777" not in r.text:
            raise RuntimeError(f"kma_sfcdd3 unexpected body ({year})")
        rows = []
        for line in r.text.splitlines():
            if not line or line.startswith("#"):
                continue
            f = line.split()
            if len(f) < 15 or f[1] != "108":
                continue
            tm = f[0]
            mmdd = f"{tm[4:6]}-{tm[6:8]}"
            tmax = None if f[11] in missing_tokens else finite_num(f[11], -60.0, 60.0)
            tmin = None if f[13] in missing_tokens else finite_num(f[13], -60.0, 60.0)
            rows.append((mmdd, tmin, tmax))
        return rows

    try:
        samples: dict[str, dict[str, list[float]]] = {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            for year_rows in pool.map(fetch_year, range(1991, 2021)):
                for mmdd, tmin, tmax in year_rows:
                    slot = samples.setdefault(mmdd, {"min": [], "max": []})
                    if tmin is not None:
                        slot["min"].append(tmin)
                    if tmax is not None:
                        slot["max"].append(tmax)
        computed = compute_normals_from_samples(samples)
        if len(computed) < 365:
            raise RuntimeError(f"insufficient Seoul normal days ({len(computed)})")
        _atomic_write_json(dest, computed, compact=True)
        print(f"[energy-main] 서울(108) 1991~2020 평년범위 저장 완료: {len(computed)}일")
        return True
    except Exception as exc:
        print(f"[energy-main] 서울 평년범위 원천 조회 건너뜀(폴백 사용): {sslfix.redact_secrets(exc, key)}")
        return False


def load_normals_pair(verif_dir: Path, target_iso_dates: list[str]) -> tuple[dict, dict, str]:
    """(전국가중 평년 dict, 서울 평년 dict, 서울 평년 출처) — target_iso_dates 날짜만 0.1℃ 반올림 슬라이스."""
    en_path = Path(BASE_DIR) / "energy_runtime" / "energy_normals.json"
    nat_all = _read_json(en_path) or {}
    seoul_exact = _read_json(verif_dir / "seoul_normals.json")

    daily_csv_108: dict[str, tuple[float, float]] = {}
    csv_path = verif_dir / "normals_daily.csv"
    if not isinstance(seoul_exact, dict) or len(seoul_exact) < 365:
        if csv_path.is_file():
            with open(csv_path, encoding="utf-8-sig") as f:
                for r in csv.DictReader(f):
                    if str(r.get("stn", "")).strip() == "108":
                        mmdd = str(r.get("mmdd", "")).strip()
                        tmin = finite_num(r.get("tmin"))
                        tmax = finite_num(r.get("tmax"))
                        if len(mmdd) == 4 and tmin is not None and tmax is not None:
                            daily_csv_108[f"{mmdd[:2]}-{mmdd[2:]}"] = (tmin, tmax)

    def round_band(band: dict) -> dict:
        return {
            k: {m: round_half_up_1(finite_num(v)) for m, v in band[k].items()}
            for k in ("min", "max")
            if isinstance(band.get(k), dict)
        }

    nat_slice: dict[str, dict] = {}
    seoul_slice: dict[str, dict] = {}
    source = "exact_1991_2020" if (isinstance(seoul_exact, dict) and len(seoul_exact) >= 365) else "normals_daily_108"

    for iso in sorted(set(target_iso_dates)):
        mmdd = iso[5:10]
        if mmdd in nat_all:
            nat_slice[iso] = round_band(nat_all[mmdd])
        if isinstance(seoul_exact, dict) and mmdd in seoul_exact:
            seoul_slice[iso] = round_band(seoul_exact[mmdd])
        elif mmdd in daily_csv_108 and mmdd in nat_all:
            # 1회 원천 생성 전 폴백: ASOS 108 실제 1991~2020 일평년 평균 + 전국 일별 변동폭 적용
            s_min, s_max = daily_csv_108[mmdd]
            ref = nat_all[mmdd]
            seoul_slice[iso] = {}
            for key, s_mean in (("min", s_min), ("max", s_max)):
                r_mean = float(ref[key]["mean"])
                half_band = (float(ref[key]["upper"]) - float(ref[key]["lower"])) / 2.0
                p10_off = float(ref[key]["p10"]) - r_mean
                p90_off = float(ref[key]["p90"]) - r_mean
                seoul_slice[iso][key] = {
                    "mean": round_half_up_1(s_mean),
                    "lower": round_half_up_1(s_mean - half_band),
                    "upper": round_half_up_1(s_mean + half_band),
                    "p10": round_half_up_1(s_mean + p10_off),
                    "p90": round_half_up_1(s_mean + p90_off),
                }
    return nat_slice, seoul_slice, source


# ── 3. ASOS 시간 관측 로더 (조간 최저·오늘 시간별 기온/운량·풍력 지점 실황) ──
def load_recent_obs(verif_dir: Path, days: list[dt.date]) -> dict[int, dict[str, dict[str, float | None]]]:
    """{stn: {'YYYYMMDDHH': {'TA': float|None, 'CA_TOT': float|None, 'WS': float|None}}}"""
    months = sorted({d.strftime("%Y-%m") for d in days})
    min_ymd = min(d.strftime("%Y%m%d") for d in days)
    want_stns = set(CITY_STN.values()) | {m["stn"] for m in WIND_STATIONS_META.values()}
    out: dict[int, dict[str, dict[str, float | None]]] = {}

    for ym in months:
        fp = verif_dir / "obs" / f"{ym}.csv"
        if not fp.is_file():
            continue
        with open(fp, encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    stn = int(row["STN"])
                except (KeyError, TypeError, ValueError):
                    continue
                if stn not in want_stns:
                    continue
                tm_raw = str(row.get("TM", "")).strip()
                if len(tm_raw) < 13:
                    continue
                ymdh = tm_raw[:4] + tm_raw[5:7] + tm_raw[8:10] + tm_raw[11:13]
                if not (len(ymdh) == 10 and ymdh.isdigit()) or ymdh[:8] < min_ymd:
                    continue
                out.setdefault(stn, {})[ymdh] = {
                    "TA": finite_num(row.get("TA"), -60.0, 60.0),
                    "RN": finite_num(row.get("RN"), 0, 999),
                    "CA_TOT": finite_num(row.get("CA_TOT"), 0.0, 10.0),
                    "WS": finite_num(row.get("WS"), 0.0, 90.0),
                }
    return out


# ── 4. 10일 예보 스냅샷 조립 (금일 + D-1/D-2/D-3 · 8대도시 + 제주) ──────────
def _load_fc_archive(site_dir: Path, verif_dir: Path) -> tuple[dict[str, dict], dict[str, dict]]:
    """저장된 forecast_compare 단기·중기 문서를 모두 읽는다 (배포본 + verification 병합)."""
    shorts: dict[str, dict] = {}
    mids: dict[str, dict] = {}
    folders = [verif_dir / "forecast_compare", site_dir / "forecast_compare" / "issues"]
    for folder in folders:
        if not folder.is_dir():
            continue
        for fp in sorted(folder.glob("*.json")):
            doc = _read_json(fp)
            if not isinstance(doc, dict) or doc.get("schema") != 1:
                continue
            issue = str(doc.get("issue", ""))
            kind = doc.get("kind")
            if not re.fullmatch(r"\d{10}", issue):
                continue
            if kind == "short":
                shorts[issue] = doc
            elif kind == "mid" and scheduled_issue(issue):
                mids[issue] = doc
    return shorts, mids


def _extract_fc_city_day(doc: dict | None, city: str, ymd: str) -> dict | None:
    if not doc:
        return None
    rec = doc.get("cities", {}).get(city, {}).get(ymd)
    if not isinstance(rec, dict):
        return None
    tmin = finite_num((rec.get("tmin") or {}).get("value"), -60.0, 60.0) if isinstance(rec.get("tmin"), dict) else None
    tmax = finite_num((rec.get("tmax") or {}).get("value"), -60.0, 60.0) if isinstance(rec.get("tmax"), dict) else None
    wx_am = (rec.get("wx_am") or {}).get("label") if isinstance(rec.get("wx_am"), dict) else None
    wx_pm = (rec.get("wx_pm") or {}).get("label") if isinstance(rec.get("wx_pm"), dict) else None
    wx_day = (rec.get("wx_day") or {}).get("label") if isinstance(rec.get("wx_day"), dict) else None
    if tmin is None and tmax is None and not (wx_am or wx_pm or wx_day):
        return None
    return {
        "min": round_half_up_1(tmin) if tmin is not None else None,
        "max": round_half_up_1(tmax) if tmax is not None else None,
        "wx_am": wx_am,
        "wx_pm": wx_pm,
        "wx_day": wx_day,
    }


def _morning_obs_min(obs: dict[int, dict[str, dict[str, float | None]]], city: str, ymd: str) -> float | None:
    stn = CITY_STN.get(city)
    if not stn or stn not in obs:
        return None
    vals = [
        obs[stn][f"{ymd}{h:02d}"]["TA"]
        for h in range(0, 9)
        if f"{ymd}{h:02d}" in obs[stn] and obs[stn][f"{ymd}{h:02d}"]["TA"] is not None
    ]
    return round_half_up_1(min(vals)) if vals else None


def build_report_snapshot(
    ref_day: dt.date,
    *,
    is_today: bool,
    now_ymdh: str,
    site_dir: Path,
    shorts: dict[str, dict],
    mids: dict[str, dict],
    obs: dict[int, dict[str, dict[str, float | None]]],
) -> dict | None:
    """기준일(ref_day)의 10일 예보 스냅샷(8대도시 + 제주)을 실제 보관 자료로 조립한다.

    · 과거 기준일(D-1, D-2, D-3): 해당일 07시 보고서(05시 단기 + 전일 18시 중기) 기준 고정.
      따라서 금일 아침(07시)에도 전일 대비 단기·중기 변동이 모두 공정하게 산출된다.
    · 금일(today): 07시 보고서(있을 때)를 기저로 삼고, 당일 신규 단기(11/17시)·중기(18시)가
      도착하면 이미 지나간 당일 아침 최저·오전 개황을 보존한 채 최신 발표분으로 갱신한다.
    """
    ref_ymd = ref_day.strftime("%Y%m%d")
    target_days = [ref_day + dt.timedelta(days=k) for k in range(10)]

    short_keys = sorted(shorts)
    mid_keys = sorted(mids)

    morning_cutoff = ref_ymd + "08"
    morning_shorts = [k for k in short_keys if k <= morning_cutoff]
    prev_eve_shorts = [k for k in short_keys if k < ref_ymd + "00"]
    morning_mids = [k for k in mid_keys if k <= morning_cutoff]

    morning_short_key = morning_shorts[-1] if morning_shorts else None
    prev_eve_short_key = prev_eve_shorts[-1] if prev_eve_shorts else None
    morning_mid_key = morning_mids[-1] if morning_mids else None

    latest_short_key = morning_short_key
    latest_mid_key = morning_mid_key
    if is_today:
        cand_s = [k for k in short_keys if k <= now_ymdh]
        cand_m = [k for k in mid_keys if k <= now_ymdh]
        if cand_s:
            latest_short_key = cand_s[-1]
        if cand_m:
            latest_mid_key = cand_m[-1]

    # 07시 공식 에너지기상 report.json 확인 (site-data 복원본 또는 로컬 energy_reports)
    energy_rep = (
        _read_json(site_dir / "energy" / ref_ymd / "report.json")
        or _read_json(Path(BASE_DIR) / "energy_reports" / ref_ymd / "report.json")
    )

    seeded_by_iso: dict[str, dict] = {}
    used_short = morning_short_key
    used_mid = morning_mid_key
    has_07_report = False

    if isinstance(energy_rep, dict):
        table = energy_rep.get("forecast_table") or energy_rep.get("forecast") or []
        if isinstance(table, list) and table:
            has_07_report = True
            used_short = str(energy_rep.get("short_issue_kst") or used_short or "")
            used_mid = str(energy_rep.get("mid_issue_kst") or used_mid or "")
            for item in table:
                if not isinstance(item, dict) or not item.get("date"):
                    continue
                iso = str(item["date"])
                c_map = {}
                day_only = False
                for city, crec in (item.get("cities") or {}).items():
                    if city not in CITY_ORDER or not isinstance(crec, dict):
                        continue
                    wx_list = crec.get("weather") or []
                    w0 = str(wx_list[0]).strip() if len(wx_list) >= 1 and wx_list[0] else ""
                    w1 = str(wx_list[1]).strip() if len(wx_list) >= 2 and wx_list[1] else w0
                    if crec.get("weather_resolution") == "day":
                        day_only = True
                    c_map[city] = {
                        "min": round_half_up_1(finite_num(crec.get("min"), -60.0, 60.0)),
                        "max": round_half_up_1(finite_num(crec.get("max"), -60.0, 60.0)),
                        "wx": [w0, w1] if (w0 or w1) else None,
                    }
                seeded_by_iso[iso] = {"cities": c_map, "day_only": day_only}

    rows = []
    for idx, t_day in enumerate(target_days):
        iso = t_day.isoformat()
        ymd = t_day.strftime("%Y%m%d")
        seed = seeded_by_iso.get(iso, {"cities": {}, "day_only": False})
        cities_out: dict[str, dict] = {}
        day_only_flag = bool(seed.get("day_only"))

        for city in MAP_CITIES:
            cur = dict(seed["cities"].get(city, {})) if city in seed["cities"] else {"min": None, "max": None, "wx": None}

            # 1) 시드가 없거나 제주(report.json 미포함)인 경우: 아침 기준 단기 + 중기로 채움
            if cur.get("min") is None or cur.get("max") is None or not cur.get("wx"):
                s_rec = _extract_fc_city_day(shorts.get(morning_short_key or ""), city, ymd)
                p_rec = _extract_fc_city_day(shorts.get(prev_eve_short_key or ""), city, ymd) if idx == 0 else None
                m_rec = _extract_fc_city_day(mids.get(morning_mid_key or ""), city, ymd)

                # 단기 유효 범위(D+0..D+3)는 단기 우선, 그 밖(D+4..D+9)은 중기 사용
                if idx <= 3 and (s_rec or p_rec):
                    lo = cur.get("min")
                    if lo is None:
                        lo = s_rec["min"] if (s_rec and s_rec["min"] is not None) else None
                    if lo is None and idx == 0:
                        lo = _morning_obs_min(obs, city, ymd)
                    if lo is None and p_rec and p_rec["min"] is not None:
                        lo = p_rec["min"]

                    hi = cur.get("max")
                    if hi is None:
                        hi = s_rec["max"] if (s_rec and s_rec["max"] is not None) else (p_rec["max"] if p_rec else None)

                    wx = cur.get("wx")
                    if not wx:
                        w_am = (s_rec and s_rec["wx_am"]) or (p_rec and p_rec["wx_am"]) or (s_rec and s_rec["wx_pm"])
                        w_pm = (s_rec and s_rec["wx_pm"]) or (p_rec and p_rec["wx_pm"]) or w_am
                        if w_am or w_pm:
                            wx = [w_am or w_pm, w_pm or w_am]
                    cur = {"min": lo, "max": hi, "wx": wx}
                elif m_rec:
                    lo = cur.get("min") if cur.get("min") is not None else m_rec["min"]
                    hi = cur.get("max") if cur.get("max") is not None else m_rec["max"]
                    wx = cur.get("wx")
                    if not wx:
                        if m_rec["wx_am"] or m_rec["wx_pm"]:
                            w_am = m_rec["wx_am"] or m_rec["wx_pm"]
                            w_pm = m_rec["wx_pm"] or m_rec["wx_am"]
                            wx = [w_am, w_pm]
                        elif m_rec["wx_day"]:
                            wx = [m_rec["wx_day"], m_rec["wx_day"]]
                            day_only_flag = True
                    cur = {"min": lo, "max": hi, "wx": wx}

            # 2) 금일(today) 한정: 당일 11시·17시 단기 또는 18시 중기 신규 발표가 있으면 비결측 항목만 최신화
            if is_today:
                if latest_short_key and latest_short_key != morning_short_key:
                    ls = _extract_fc_city_day(shorts.get(latest_short_key), city, ymd)
                    if ls and (ls["min"] is not None or ls["max"] is not None or ls["wx_am"] or ls["wx_pm"]):
                        used_short = latest_short_key
                        if ls["min"] is not None:
                            cur["min"] = ls["min"]
                        if ls["max"] is not None:
                            cur["max"] = ls["max"]
                        old_wx = cur.get("wx") or [None, None]
                        w_am = ls["wx_am"] or old_wx[0] or ls["wx_pm"]
                        w_pm = ls["wx_pm"] or old_wx[1] or w_am
                        if w_am or w_pm:
                            cur["wx"] = [w_am or w_pm, w_pm or w_am]
                            day_only_flag = False

                if latest_mid_key and latest_mid_key != morning_mid_key:
                    # 최신 단기에 해당 날짜 기온이 없을 때만 최신 중기 적용 (단기↔중기 경계 보호)
                    ls_check = _extract_fc_city_day(shorts.get(latest_short_key or ""), city, ymd)
                    has_short_temp = bool(ls_check and (ls_check["min"] is not None or ls_check["max"] is not None))
                    if idx >= 4 and not has_short_temp:
                        lm = _extract_fc_city_day(mids.get(latest_mid_key), city, ymd)
                        if lm and (lm["min"] is not None or lm["max"] is not None):
                            used_mid = latest_mid_key
                            if lm["min"] is not None:
                                cur["min"] = lm["min"]
                            if lm["max"] is not None:
                                cur["max"] = lm["max"]
                            if lm["wx_am"] or lm["wx_pm"]:
                                w_am = lm["wx_am"] or lm["wx_pm"]
                                w_pm = lm["wx_pm"] or lm["wx_am"]
                                cur["wx"] = [w_am, w_pm]
                                day_only_flag = False
                            elif lm["wx_day"]:
                                cur["wx"] = [lm["wx_day"], lm["wx_day"]]
                                day_only_flag = True

            if cur.get("min") is not None or cur.get("max") is not None or cur.get("wx"):
                cities_out[city] = {
                    "min": cur.get("min"),
                    "max": cur.get("max"),
                    "wx": cur.get("wx") or ["", ""],
                }

        w_min = weighted_8city_1({c: cities_out.get(c, {}).get("min") for c in CITY_ORDER})
        w_max = weighted_8city_1({c: cities_out.get(c, {}).get("max") for c in CITY_ORDER})
        if w_min is None and w_max is None and not cities_out:
            continue

        row_obj = {
            "date": iso,
            "min": w_min,
            "max": w_max,
            "cities": cities_out,
        }
        if day_only_flag:
            row_obj["display_only_day_wx"] = True
        rows.append(row_obj)

    if not rows:
        return None

    return {
        "date": ref_day.isoformat(),
        "short_issue": used_short or "",
        "mid_issue": used_mid or "",
        "has_07_report": has_07_report,
        "rows": rows,
    }


# ── 5. 풍력 5대 권역·9대 단지 집적권 단기예보(WSD·VEC) 수집 및 요약 ─────────
def collect_wind_clusters(verif_dir: Path, now: dt.datetime | None = None) -> int:
    """9대 풍력단지 집적권 격자의 단기예보 WSD·VEC를 verification/wind_clusters/YYYYMMDD.json 에 캐시."""
    from kma_vilage import auth_key, fetch, latlon_to_grid
    import sslfix

    now = now or now_kst()
    today = now.date()
    avail = now - dt.timedelta(minutes=15)
    key = auth_key()

    grids = {
        name: latlon_to_grid(meta["lat"], meta["lon"])
        for name, meta in WIND_STATIONS_META.items()
    }

    # 수집 대상 발표시각: 금일 가용 05/11/17시(+ 05시 전이면 전일 17시) 및 최근 D-1..D-3 05시 기준분
    want_issues: list[tuple[str, bool]] = []
    for h in (5, 11, 17):
        if dt.datetime.combine(today, dt.time(h)) <= avail:
            want_issues.append((f"{today:%Y%m%d}{h:02d}", True))
    prev_day = today - dt.timedelta(days=1)
    if not want_issues:
        want_issues.append((f"{prev_day:%Y%m%d}17", True))
    for back in (1, 2, 3):
        d = today - dt.timedelta(days=back)
        want_issues.append((f"{d:%Y%m%d}05", False))

    cache_dir = verif_dir / "wind_clusters"
    cache_dir.mkdir(parents=True, exist_ok=True)
    updated_issues = 0

    for issue, is_current in want_issues:
        ymd = issue[:8]
        fp = cache_dir / f"{ymd}.json"
        day_cache = _read_json(fp)
        if not isinstance(day_cache, dict):
            day_cache = {}
        got = day_cache.get(issue)
        if not isinstance(got, dict):
            got = {}

        missing_names = [
            n for n in grids
            if not (isinstance(got.get(n), dict) and got[n].get("WSD") and got[n].get("VEC"))
        ]
        if not missing_names:
            continue

        changed = False
        for idx, name in enumerate(missing_names):
            nx, ny = grids[name]
            try:
                res = fetch(nx, ny, issue, key, cats=("WSD", "VEC"), retries=2 if is_current else 1)
                if not res.get("WSD"):
                    if idx == 0 and not is_current:
                        break
                    continue
                got[name] = {"WSD": res.get("WSD", {}), "VEC": res.get("VEC", {})}
                day_cache[issue] = got
                _atomic_write_json(fp, day_cache, compact=True)
                changed = True
            except Exception as exc:
                msg = sslfix.redact_secrets(exc, key)
                if not is_current and idx == 0:
                    # 과거 발표분(D-2, D-3 등) API 보관기간 만료 시 즉시 건너뜀
                    print(f"[energy-main] 풍력 과거 발표 {issue} 미제공/만료 — 건너뜀")
                    break
                print(f"[energy-main] 풍력 {issue} {name} 수신 실패: {msg}")
        if changed:
            updated_issues += 1

    return updated_issues


def _summarize_wind_issue(
    issue_data: dict,
    *,
    today_iso: str,
    obs: dict[int, dict[str, dict[str, float | None]]] | None = None,
    attach_obs: bool = False,
) -> dict[str, dict[str, dict]]:
    """단일 단기예보 발표분의 지점별 시간별 WSD·VEC → 일별 {avg, max, deg, dir, obsMax?, obsAvg?}."""
    all_dates = sorted({
        k[:8]
        for cluster in issue_data.values()
        if isinstance(cluster, dict)
        for k in (cluster.get("WSD") or {})
        if isinstance(k, str) and len(k) == 10 and k.isdigit()
    })
    days_out: dict[str, dict[str, dict]] = {}
    for ymd in all_dates:
        iso = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
        min_hours = 4 if iso == today_iso else 6
        per_cluster: dict[str, dict] = {}
        for name, meta in WIND_STATIONS_META.items():
            c_raw = issue_data.get(name)
            if not isinstance(c_raw, dict):
                continue
            wsd_map = c_raw.get("WSD") or {}
            vec_map = c_raw.get("VEC") or {}
            pts = [
                (k, finite_num(v, 0.0, 90.0))
                for k, v in sorted(wsd_map.items())
                if isinstance(k, str) and k[:8] == ymd
            ]
            pts = [(k, v) for k, v in pts if v is not None]
            if len(pts) < min_hours:
                continue
            vals = [v for _, v in pts]
            peak_k, peak_v = max(pts, key=lambda item: item[1])
            deg_raw = finite_num(vec_map.get(peak_k), 0.0, 360.0)
            rec = {
                "avg": round_half_up_1(sum(vals) / len(vals)),
                "max": round_half_up_1(peak_v),
                "deg": int(round(deg_raw)) if deg_raw is not None else 0,
                "dir": deg_to_dir16(deg_raw) or "—",
            }
            if attach_obs and iso == today_iso and obs:
                stn = meta["stn"]
                obs_ws = [
                    v["WS"]
                    for k, v in (obs.get(stn) or {}).items()
                    if k[:8] == ymd and v.get("WS") is not None
                ]
                if obs_ws:
                    rec["obsMax"] = round_half_up_1(max(obs_ws))
                    rec["obsAvg"] = round_half_up_1(sum(obs_ws) / len(obs_ws))
            per_cluster[name] = rec
        if per_cluster:
            days_out[iso] = per_cluster
    return days_out


def build_wind_section(
    today: dt.date,
    base_ymds: list[str],
    now_ymdh: str,
    verif_dir: Path,
    obs: dict[int, dict[str, dict[str, float | None]]],
) -> dict[str, dict]:
    cache_dir = verif_dir / "wind_clusters"
    all_issues: dict[str, dict] = {}
    if cache_dir.is_dir():
        for fp in sorted(cache_dir.glob("????????.json"))[-10:]:
            doc = _read_json(fp)
            if isinstance(doc, dict):
                for iss, payload in doc.items():
                    if re.fullmatch(r"\d{10}", str(iss)) and isinstance(payload, dict) and payload:
                        all_issues[str(iss)] = payload

    today_ymd = today.strftime("%Y%m%d")
    today_iso = today.isoformat()
    out: dict[str, dict] = {}

    # 금일 최신 풍력 단기예보
    cur_cands = [k for k in sorted(all_issues) if k <= now_ymdh and k >= (today - dt.timedelta(days=1)).strftime("%Y%m%d") + "17"]
    if cur_cands:
        cur_iss = cur_cands[-1]
        out[today_ymd] = {
            "issue": cur_iss,
            "days": _summarize_wind_issue(all_issues[cur_iss], today_iso=today_iso, obs=obs, attach_obs=True),
        }
    else:
        out[today_ymd] = {"issue": "", "days": {}}

    # D-1, D-2, D-3 아침 기준 풍력 단기예보
    for b_ymd in base_ymds:
        b_cands = [k for k in sorted(all_issues) if k[:8] == b_ymd and k <= b_ymd + "08"]
        if not b_cands:
            b_cands = [k for k in sorted(all_issues) if k[:8] == b_ymd]
        if b_cands:
            b_iss = b_cands[0]
            out[b_ymd] = {
                "issue": b_iss,
                "days": _summarize_wind_issue(all_issues[b_iss], today_iso=today_iso, attach_obs=False),
            }
        else:
            out[b_ymd] = {"issue": "", "days": {}}

    return out


# ── 6. 오늘(01~24시) 전국가중 · 서울 시간별 예보-관측 조립 ───────────────────
def _weighted_hourly_sky(raw_issue: dict, key: str) -> tuple[int | None, int | None, int | None]:
    """8대도시 시간별 SKY·PTY·POP 가중 요약 → (sky_code 1|3|4, pty_code 0..4, pop_int)."""
    precip_w = Decimal("0")
    overcast_w = Decimal("0")
    clear_w = Decimal("0")
    pop_sum = Decimal("0")
    has_all_sky = True
    has_all_pop = True
    has_snow = False
    has_rain = False

    for city, w in WEIGHTS.items():
        sky = finite_num((raw_issue.get(f"{city}#SKY") or {}).get(key), 1, 4)
        pty = finite_num((raw_issue.get(f"{city}#PTY") or {}).get(key), 0, 4)
        pop = finite_num((raw_issue.get(f"{city}#POP") or {}).get(key), 0, 100)
        if sky is None and pty is None:
            has_all_sky = False
        else:
            p_int = int(pty or 0)
            s_int = int(sky or 1)
            if p_int > 0:
                precip_w += w
                if p_int in (2, 3):
                    has_snow = True
                if p_int in (1, 2, 4):
                    has_rain = True
            elif s_int >= 4:
                overcast_w += w
            elif s_int == 1:
                clear_w += w
        if pop is None:
            has_all_pop = False
        else:
            pop_sum += Decimal(str(pop)) * w

    out_pty = None
    out_sky = None
    if has_all_sky:
        if precip_w >= Decimal("0.35"):
            out_pty = 2 if (has_snow and has_rain) else (3 if has_snow else 1)
        else:
            out_pty = 0
        if precip_w + overcast_w >= Decimal("0.55"):
            out_sky = 4
        elif clear_w >= Decimal("0.60"):
            out_sky = 1
        else:
            out_sky = 3

    out_pop = round_half_up_0(float(pop_sum)) if has_all_pop else None
    return out_sky, out_pty, out_pop


def build_hourly_kmaf(
    today: dt.date,
    verif_dir: Path,
    obs: dict[int, dict[str, dict[str, float | None]]],
) -> dict:
    """오늘 01시~24시(익일 00시) 24개 정시 격자 기준 전국가중·서울 예보-관측."""
    prev_day = today - dt.timedelta(days=1)
    next_day = today + dt.timedelta(days=1)
    today_ymd = today.strftime("%Y%m%d")
    prev_ymd = prev_day.strftime("%Y%m%d")
    next_ymd = next_day.strftime("%Y%m%d")

    hour_keys = [f"{today_ymd}{h:02d}" for h in range(1, 24)] + [f"{next_ymd}00"]

    raw_issues: dict[str, dict] = {}
    for ymd in (prev_ymd, today_ymd):
        doc = _read_json(verif_dir / "kmafcst" / f"{ymd}.json")
        if isinstance(doc, dict):
            for iss, payload in doc.items():
                if re.fullmatch(r"\d{10}", str(iss)) and isinstance(payload, dict) and payload:
                    raw_issues[str(iss)] = payload

    issue_specs = [
        {"key": f"{prev_ymd}17", "label": "전일 17시 발표", "short": "전일 17시", "vlineIdx": None},
        {"key": f"{today_ymd}05", "label": "당일 05시 발표", "short": "05시", "vlineIdx": 4},
        {"key": f"{today_ymd}11", "label": "당일 11시 발표", "short": "11시", "vlineIdx": 10},
        {"key": f"{today_ymd}17", "label": "당일 17시 발표", "short": "17시", "vlineIdx": 16},
    ]

    obs_ta = {"전국가중": [None] * 24, "서울": [None] * 24}
    obs_ca = {"전국가중": [None] * 24, "서울": [None] * 24}
    obs_rn = {"서울": [None] * 24, "전국가중": [None] * 24}
    last_obs_hour = 0

    for i, hk in enumerate(hour_keys):
        s_rec = (obs.get(108) or {}).get(hk) or {}
        obs_rn["서울"][i] = s_rec.get("RN")
        wet = [w for c, w in WEIGHTS.items()
               if ((obs.get(CITY_STN[c], {}).get(hk, {}) or {}).get("RN") or 0) > 0]
        if wet:
            obs_rn["전국가중"][i] = float(sum(wet) * 100)
        if s_rec.get("TA") is not None:
            obs_ta["서울"][i] = round_half_up_1(s_rec["TA"])
            last_obs_hour = i + 1
        if s_rec.get("CA_TOT") is not None:
            obs_ca["서울"][i] = int(round(s_rec["CA_TOT"]))

        w_ta = weighted_8city_1({c: ((obs.get(CITY_STN[c]) or {}).get(hk) or {}).get("TA") for c in CITY_ORDER})
        w_ca = weighted_8city_1({c: ((obs.get(CITY_STN[c]) or {}).get(hk) or {}).get("CA_TOT") for c in CITY_ORDER})
        if w_ta is not None:
            obs_ta["전국가중"][i] = w_ta
            last_obs_hour = max(last_obs_hour, i + 1)
        if w_ca is not None:
            obs_ca["전국가중"][i] = w_ca

    fcst_out: dict[str, dict[str, list]] = {}
    sky_out: dict[str, dict[str, list]] = {}
    pty_out: dict[str, dict[str, list]] = {}
    pop_out: dict[str, dict[str, list]] = {}
    issues_meta = []

    for spec in issue_specs:
        ikey = spec["key"]
        raw = raw_issues.get(ikey)
        nat_t, seo_t = [None] * 24, [None] * 24
        nat_s, seo_s = [None] * 24, [None] * 24
        nat_p, seo_p = [None] * 24, [None] * 24
        nat_pop, seo_pop = [None] * 24, [None] * 24
        has_any = False

        if isinstance(raw, dict):
            for i, hk in enumerate(hour_keys):
                st = finite_num((raw.get("서울") or {}).get(hk), -60.0, 60.0)
                if st is not None:
                    seo_t[i] = round_half_up_1(st)
                    has_any = True
                ss = finite_num((raw.get("서울#SKY") or {}).get(hk), 1, 4)
                sp = finite_num((raw.get("서울#PTY") or {}).get(hk), 0, 4)
                spop = finite_num((raw.get("서울#POP") or {}).get(hk), 0, 100)
                if ss is not None:
                    seo_s[i] = int(ss)
                if sp is not None:
                    seo_p[i] = int(sp)
                if spop is not None:
                    seo_pop[i] = int(round(spop))

                wt = weighted_8city_1({c: (raw.get(c) or {}).get(hk) for c in CITY_ORDER})
                if wt is not None:
                    nat_t[i] = wt
                    has_any = True
                ws, wp, wpop = _weighted_hourly_sky(raw, hk)
                nat_s[i], nat_p[i], nat_pop[i] = ws, wp, wpop

        fcst_out[ikey] = {"전국가중": nat_t, "서울": seo_t}
        sky_out[ikey] = {"전국가중": nat_s, "서울": seo_s}
        pty_out[ikey] = {"전국가중": nat_p, "서울": seo_p}
        pop_out[ikey] = {"전국가중": nat_pop, "서울": seo_pop}
        issues_meta.append({**spec, "available": has_any})

    return {
        "date": today.isoformat(),
        "lastObsHour": last_obs_hour,
        "issues": issues_meta,
        "obs": obs_ta,
        "obs_ca": obs_ca,
        "obs_rn": obs_rn,  # 서울 mm, 전국은 강수 관측 도시 가중치 합(%)
        "fcst": fcst_out,
        "sky": sky_out,
        "pty": pty_out,
        "pop": pop_out,
    }


SOLAR_LAND_STATIONS = ("수원", "대전", "전주", "광주", "대구")
SOLAR_LOCATIONS = {
    name: (lat, lon) for name, lat, lon, _ in CITIES if name in (*SOLAR_LAND_STATIONS, "제주")
}
SOLAR_MODELS = ("ECMWF", "GFS", "KIM")
LOW_SOLAR_PCT = 30


def load_latest_ens(verif_p: Path, now: dt.datetime) -> dict | None:
    """Read a fresh UTC ensemble run. Naive bundle timestamps are KST."""
    now_utc = (now if now.tzinfo else now.replace(tzinfo=KST)).astimezone(dt.timezone.utc)
    latest = None
    latest_run = None
    for path in (verif_p / "ens").glob("*.json"):
        if path.stem.startswith("ssrd_"):  # 일사 앙상블은 PV 예측 전용
            continue
        if re.fullmatch(r"[0-9]{10}", path.stem):
            try:
                stem_run = dt.datetime.strptime(path.stem, "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
            except ValueError:
                continue
            if not dt.timedelta(0) <= now_utc - stem_run <= dt.timedelta(hours=48):
                continue
        try:
            # Older city summaries can contain NaN, which browsers cannot parse as JSON.
            doc = json.loads(path.read_text(encoding="utf-8-sig"), parse_constant=lambda _: None)
            if not isinstance(doc, dict) or not re.fullmatch(r"[0-9]{10}", str(doc.get("run"))) or doc.get("param", "2t") != "2t":
                continue
            run = dt.datetime.strptime(str(doc["run"]), "%Y%m%d%H").replace(tzinfo=dt.timezone.utc)
        except (OSError, ValueError, RecursionError):
            continue
        if not dt.timedelta(0) <= now_utc - run <= dt.timedelta(hours=48):
            continue
        if latest_run is None or run > latest_run:
            latest_run, latest = run, doc
    if latest is None:
        return None
    cities = latest.get("cities")
    seoul = cities.get("서울") if isinstance(cities, dict) else None
    national = latest.get("national")
    return {
        "run": str(latest["run"]), "param": latest.get("param"),
        "n_members": latest.get("n_members"),
        "national": national if isinstance(national, dict) else None,
        "cities": {"서울": seoul} if isinstance(seoul, dict) else {},
    }


def extraterrestrial_irradiance(
    day: dt.date, latitude: float, longitude: float, start_hour: float, end_hour: float
) -> float:
    """FAO-56 eq. 23–24 and 28–32. Mean horizontal W/m² over a KST interval."""
    julian = day.timetuple().tm_yday
    phase = 2 * math.pi * julian / 365
    distance = 1 + 0.033 * math.cos(phase)
    declination = 0.409 * math.sin(phase - 1.39)
    latitude = math.radians(latitude)
    b = 2 * math.pi * (julian - 81) / 364
    seasonal_correction = 0.1645 * math.sin(2 * b) - 0.1255 * math.cos(b) - 0.025 * math.sin(b)
    solar_time = (longitude - 135) / 15 + seasonal_correction
    sunset = math.acos(max(-1, min(1, -math.tan(latitude) * math.tan(declination))))
    start = max(-sunset, math.pi / 12 * (start_hour + solar_time - 12))
    end = min(sunset, math.pi / 12 * (end_hour + solar_time - 12))
    if start >= end:
        return 0.0
    energy = (720 / math.pi) * 0.0820 * distance * (
        (end - start) * math.sin(latitude) * math.sin(declination)
        + math.cos(latitude) * math.cos(declination) * (math.sin(end) - math.sin(start))
    )
    return energy * 1e6 / (3600 * (end_hour - start_hour))


def _forecast_time(value: str | None, zone: dt.timezone) -> dt.datetime:
    parsed = dt.datetime.fromisoformat(value or "")
    return parsed.astimezone(zone).replace(tzinfo=None) if parsed.tzinfo else parsed


def build_solar_outlook(verif_p: Path, today: dt.date) -> dict:
    """Summarize D+0 through D+4 from the most recent archived run of each model."""
    days = {today + dt.timedelta(days=offset) for offset in range(5)}
    # Archive filenames describe UTC run month, which can precede the valid month.
    months = {(today - dt.timedelta(days=7)).strftime("%Y-%m"), *(day.strftime("%Y-%m") for day in days)}
    latest_runs = {}
    samples = {}
    for path in sorted((verif_p / "forecast").glob("*.csv")):
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", path.stem) and path.stem not in months:
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    model = (row.get("model") or "").strip().upper()
                    station = row.get("city")
                    if model not in SOLAR_MODELS or station not in SOLAR_LOCATIONS:
                        continue
                    try:
                        valid = _forecast_time(row.get("valid_kst") or row.get("valid"), KST)
                        run = _forecast_time(row.get("run_utc"), dt.timezone.utc)
                    except (ValueError, OverflowError):
                        continue
                    day = valid.date()
                    if day not in days or (model in latest_runs and run < latest_runs[model]):
                        continue
                    if latest_runs.get(model) != run:
                        latest_runs[model] = run
                        samples[model] = {}
                    flux = finite_num(row.get("dswrf_avg_Wm2"), 0, 2000)
                    hour = valid.hour + valid.minute / 60 + valid.second / 3600
                    window = finite_num(row.get("win_h"), 1, 24)
                    if flux is None:
                        continue
                    if window is not None:
                        if not 9 <= hour - window < hour <= 15:
                            continue
                        start, end = hour - window, hour
                    elif 9 <= hour <= 15:
                        # Older rows without a window use the labeled valid hour.
                        start, end = hour - 0.5, hour + 0.5
                    else:
                        continue
                    reference = extraterrestrial_irradiance(day, *SOLAR_LOCATIONS[station], start, end)
                    samples[model].setdefault(day, {}).setdefault(station, {})[valid] = (
                        flux * (end - start), reference * (end - start)
                    )
        except (OSError, UnicodeError, csv.Error):
            continue

    outlook = {}
    for day in sorted(days):
        land, jeju = [], []
        for model_samples in samples.values():
            ratios = {}
            for station, windows in model_samples.get(day, {}).items():
                forecast, reference = map(sum, zip(*windows.values()))
                if reference > 0 and math.isfinite(forecast):
                    ratios[station] = 100 * (forecast / reference)
            if all(station in ratios for station in SOLAR_LAND_STATIONS):
                land.append([ratios[station] for station in SOLAR_LAND_STATIONS])
            if "제주" in ratios:
                jeju.append(ratios["제주"])
        if not land:
            continue
        outlook[day.isoformat()] = {
            "transPct": round_half_up_0(median(map(median, land))),
            "modelsAgree": sum(sum(p <= LOW_SOLAR_PCT for p in model) >= 4 for model in land),
            "modelsTotal": len(land),
            "lowStations": sum(median(station) <= LOW_SOLAR_PCT for station in zip(*land)),
            "jejuLow": (sum(p <= LOW_SOLAR_PCT for p in jeju) >= 2) if len(jeju) >= 2 else None,
            "jejuTransPct": round_half_up_0(median(jeju)) if jeju else None,
        }
    return outlook


# ── PV v9: 학습(tools/train_pv_forecast.py)과 추론이 아래 연산자를 그대로 공유한다 ──────
PV_MODELS = ("ECMWF", "GFS", "KIM")
PV_END_HOURS = (9, 12, 15, 18, 21)
PV_KIM_1H = "KIM_1H"  # samples 안의 KIM 매시 일사: {(도시, 날짜, 끝시각): W/m²}
PV_TILT_DEG = 20.0
PV_TREE_CLAMP = 0.15
PV_ENS_BLEND = {2: 0.25, 3: 0.35}  # D+2/D+3 에서 ENS p50 이 차지하는 비중
PV_SI_WEIGHT = 0.5  # 도심 ASOS 일사는 발전단지 대표성이 낮아 잔차의 절반만 반영 (2026-10–12 검증)
PV_STN = {**CITY_STN, "전주": 146, "제주": 184}
PV_FEATURES = (
    "poa_ecmwf", "poa_gfs", "poa_kim", "poa_temp", "ghi_mean",
    "belt_honam", "belt_chungcheong", "belt_yeongnam",
    "poa_lcc", "poa_mcc", "poa_hcc", "poa_tcc_ecmwf", "poa_log1p_tp",
    "poa_ha_sin", "poa_sin_doy", "poa_cos_doy", "poa_sq",
    "poa_kma_sky", "poa_kma_pop",
)
PV_KMA_FEATURES = ("poa_kma_sky", "poa_kma_pop")
PV_TREE_FEATURES = (
    "hour", "kc", "poa_mean", "t2m", "lcc", "mcc", "hcc", "tcc_ecmwf", "log1p_tp",
    "sin_doy", "cos_doy", "spread", "lead", "cf_linear", "belt_honam", "belt_yeongnam",
)


@lru_cache(maxsize=1 << 18)
def _pv_hour_geometry(day: dt.date, hour: int, lat_deg: float, lon_deg: float) -> tuple[float, float, float]:
    """(clear-sky GHI W/m², 외기권 수평일사 W/m², 직달 POA/GHI 환산계수) — hour-1시부터 hour시까지 평균.

    직달 환산계수 = min(2.6, cos_aoi / max(0.08, cos_z)) × Martin-Ruiz IAM (20° 남향).
    일출·일몰이 낀 시간도 표현하도록 15분 간격 4점을 청천일사로 가중 평균한다.
    """
    doy = day.timetuple().tm_yday
    lat = math.radians(lat_deg)
    lat_t = lat - math.radians(PV_TILT_DEG)
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    b = 2 * math.pi * (doy - 81) / 364
    eot = 0.1645 * math.sin(2 * b) - 0.1255 * math.cos(b) - 0.025 * math.sin(b)
    clr_sum = beam_sum = 0.0
    for q in range(4):
        solar_hr = hour - 1 + (q + 0.5) / 4 + (lon_deg - 135.0) / 15.0 + eot
        cos_ha = math.cos(math.radians(15.0 * (solar_hr - 12.0)))
        cos_z = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * cos_ha
        if cos_z <= 0.0:
            continue
        clr = 1098.0 * cos_z * math.exp(-0.059 / cos_z)
        cos_aoi = max(0.0, math.sin(lat_t) * math.sin(decl) + math.cos(lat_t) * math.cos(decl) * cos_ha)
        iam = (1.0 - math.exp(-cos_aoi / 0.16)) / (1.0 - math.exp(-1.0 / 0.16))
        clr_sum += clr
        beam_sum += clr * min(2.6, cos_aoi / max(0.08, cos_z)) * iam
    ext = extraterrestrial_irradiance(day, lat_deg, lon_deg, hour - 1, hour)
    return clr_sum / 4, ext, (beam_sum / clr_sum if clr_sum > 0 else 0.0)


def _pv_erbs_diffuse_fraction(kt: float) -> float:
    kt = min(1.0, max(0.0, kt))
    if kt <= 0.22:
        return 1.0 - 0.09 * kt
    if kt <= 0.80:
        return 0.9511 - 0.1604 * kt + 4.388 * kt ** 2 - 16.638 * kt ** 3 + 12.336 * kt ** 4
    return 0.165


def _pv_poa_eff(ghi: float, ext: float, beam_ratio: float, t2m: float) -> float:
    """GHI → 20° 남향 경사면 유효일사(W/m², 셀온도 -0.38%/℃ 보정)."""
    if ghi <= 0.0:
        return 0.0
    dhi = ghi * _pv_erbs_diffuse_fraction(ghi / ext if ext > 0 else 0.0)
    cos_t = math.cos(math.radians(PV_TILT_DEG))
    poa = (ghi - dhi) * beam_ratio + 0.95 * dhi * (1 + cos_t) / 2 + 0.20 * ghi * (1 - cos_t) / 2
    return max(0.0, poa * (1.0 - 0.0038 * (t2m + 0.028 * poa - 25.0)))


def _pv_interp_opt(a: float, b: float, f: float) -> float:
    fa, fb = math.isfinite(a), math.isfinite(b)
    if fa and fb:
        return a * (1.0 - f) + b * f
    return a if fa else (b if fb else math.nan)


def _pv_disaggregate_3h(
    slots: dict[int, tuple[float, ...]], day: dt.date, lat: float, lon: float
) -> dict[int, tuple[float, ...]]:
    """3시간 평균 슬롯 → 1시간 값 (h: 7–21시). 일사는 3시간 합계를 정확히 보존한다.

    slots[끝시각] = (dswrf_avg, t2m, lcc, mcc, hcc, tcc, tp). 청천지수 kc 를 블록의 청천일사
    무게중심 시각에 놓고 선형 보간한 뒤 블록별로 재정규화한다. 배율이 0.75–1.25 를 벗어나면
    보간 형상을 버리고 블록 내 kc 를 상수로 두어, 과도한 왜곡 없이 합계를 그대로 지킨다.
    """
    clr = {h: _pv_hour_geometry(day, h, lat, lon)[0] for h in range(7, 22)}
    knots: list[tuple[float, float, tuple[float, ...]]] = []
    for end_h in PV_END_HOURS:
        row = slots.get(end_h)
        block = [(h, clr[h]) for h in range(end_h - 2, end_h + 1)]
        total = sum(c for _h, c in block)
        if row is not None and total > 60.0:
            center = sum((h - 0.5) * c for h, c in block) / total
            knots.append((center, min(1.4, max(0.0, 3.0 * row[0] / total)), row[1:]))
    if len(knots) < 2:
        return {}
    raw: dict[int, tuple[float, tuple[float, ...]]] = {}
    for h in range(7, 22):
        x = h - 0.5
        if x <= knots[0][0]:
            kc, met = knots[0][1:]
        elif x >= knots[-1][0]:
            kc, met = knots[-1][1:]
        else:
            i = next(i for i in range(len(knots) - 1) if x <= knots[i + 1][0])
            (x0, k0, m0), (x1, k1, m1) = knots[i], knots[i + 1]
            f = (x - x0) / (x1 - x0)
            kc = k0 * (1.0 - f) + k1 * f
            met = tuple(_pv_interp_opt(a, b, f) for a, b in zip(m0, m1))
        raw[h] = (kc * clr[h], met)
    flux = {h: v[0] for h, v in raw.items()}
    for end_h in PV_END_HOURS:
        row = slots.get(end_h)
        hrs = range(end_h - 2, end_h + 1)
        clr_total = sum(clr[h] for h in hrs)
        if row is None or clr_total <= 0.0:
            continue
        target, raw_total = 3.0 * max(0.0, row[0]), sum(flux[h] for h in hrs)
        scale = target / raw_total if raw_total > 0 else 0.0
        for h in hrs:
            flux[h] = flux[h] * scale if 0.75 <= scale <= 1.25 else target * clr[h] / clr_total
    return {h: (flux[h], *raw[h][1]) for h in raw}


def _pv_city_hours(
    samples: dict[str, dict[tuple[str, str, int], tuple[float, ...]]],
    city: str, day: dt.date, lat: float, lon: float,
) -> dict[tuple[str, int], tuple[float, ...]]:
    iso = day.isoformat()
    out: dict[tuple[str, int], tuple[float, ...]] = {}
    for m in PV_MODELS:
        got = samples.get(m) or {}
        slots = {e: got[(city, iso, e)] for e in PV_END_HOURS if (city, iso, e) in got}
        for h, row in _pv_disaggregate_3h(slots, day, lat, lon).items():
            out[(m, h)] = row
    # KIM 매시 일사가 있으면 3시간 분해값 대신 그대로 쓴다. 기온·구름은 3시간 자료에서 온다.
    native = samples.get(PV_KIM_1H) or {}
    for h in range(7, 22) if native else ():
        flux = native.get((city, iso, h))
        if flux is not None:
            out[("KIM", h)] = (flux, *out.get(("KIM", h), (math.nan,) * 7)[1:])
    return out


def _pv_day_hours(samples: dict, city_geo: dict[str, dict], day: dt.date) -> dict[str, dict]:
    """도시별 1시간 자료. 설비 비중 70% 미만이면 빈 dict."""
    out, cov = {}, 0.0
    for c, cg in city_geo.items():
        hn = _pv_city_hours(samples, c, day, float(cg["lat"]), float(cg["lon"]))
        if hn:
            out[c] = hn
            cov += float(cg.get("share") or 0.0)
    return out if cov >= 0.70 else {}


def _pv_hour_state(
    city_hn: dict[str, dict], city_geo: dict[str, dict], day: dt.date, h: int,
    kma_sky: dict[tuple[str, str, int], tuple[float, float, float]], lead: int,
) -> dict | None:
    """설비 비중 가중 전국 기상 상태. 비중 70% 미만 또는 GHI 5 W/m² 미만이면 None."""
    iso = day.isoformat()
    w_sum = kw = ks_s = kp_s = 0.0
    ghi, poa = [0.0] * 3, [0.0] * 3
    acc = dict.fromkeys(("t2m", "lcc", "mcc", "hcc", "tcc", "tp", "clr", "ext", "sa"), 0.0)
    belt: dict[str, list[tuple[float, float]]] = {}
    reg_irr: dict[str, int] = {}
    nat_ghi = nat_clr = honam_ghi = honam_clr = 0.0

    def mean(vals: list[float], default: float) -> float:
        ok = [v for v in vals if math.isfinite(v)]
        return sum(ok) / len(ok) if ok else default

    for c, hn in city_hn.items():
        cg = city_geo[c]
        sh, lat, lon = float(cg.get("share") or 0.0), float(cg["lat"]), float(cg["lon"])
        rows = [hn.get((m, h)) for m in PV_MODELS]
        avail = [r for r in rows if r is not None]
        if not avail:
            continue
        clr, ext, beam_ratio = _pv_hour_geometry(day, h, lat, lon)
        avg = sum(r[0] for r in avail) / len(avail)
        g3 = [r[0] if r is not None else avg for r in rows]
        temps = [r[1] for r in avail]
        if (c, iso, h) in kma_sky:
            ktmp, ks, kp = kma_sky[(c, iso, h)]
            temps.append(ktmp)
            ks_s += sh * ks
            kp_s += sh * kp
            kw += sh
        t2m = mean(temps, 20.0)
        layers = [mean([r[i] for r in avail], 0.0) / 100.0 for i in (2, 3, 4)]
        # ECMWF 전운량이 없으면 0.0 (안전 폴백)
        tcc = rows[0][5] / 100.0 if rows[0] is not None and math.isfinite(rows[0][5]) else 0.0
        w_sum += sh
        for i in range(3):
            ghi[i] += sh * g3[i]
            poa[i] += sh * _pv_poa_eff(g3[i], ext, beam_ratio, t2m)
        vals = (t2m, *layers, tcc, math.log1p(max(0.0, mean([r[6] for r in avail], 0.0))),
                clr, ext, _pv_solar_sin_alt_1h(day, h, lat))
        for key, v in zip(acc, vals):
            acc[key] += sh * v
        ens_c = sum(g3) / 3.0
        if c != "제주":
            nat_ghi += sh * ens_c
            nat_clr += sh * clr
        if c in ("광주", "전주"):
            honam_ghi += sh * ens_c
            honam_clr += sh * clr
        name = {"광주": "honam", "전주": "honam", "대전": "cc", "대구": "yn", "부산": "yn"}.get(c)
        if name:
            belt.setdefault(name, []).append((sh, ens_c))
        if ens_c >= 5.0:
            reg_irr[cg.get("label") or c] = round_half_up_0(ens_c) or 0

    if w_sum < 0.70 or sum(ghi) / 3.0 / w_sum < 5.0:
        return None
    s = {k: v / w_sum for k, v in acc.items()}
    ghi, poa = [v / w_sum for v in ghi], [v / w_sum for v in poa]
    ens = sum(ghi) / 3.0
    for name in ("honam", "cc", "yn"):
        pts = belt.get(name) or []
        sw = sum(w for w, _ in pts)
        s[name] = (sum(w * v for w, v in pts) / sw - ens) / 1000.0 if sw > 0 else 0.0
    phase = 2.0 * math.pi * day.timetuple().tm_yday / 365.25
    s.update(
        h=h, lead=lead, ghi=ghi, poa=poa, regions=reg_irr,
        kc_nat=(nat_ghi / nat_clr) if nat_clr >= 20.0 else None,
        kc_honam=(honam_ghi / honam_clr) if honam_clr >= 20.0 else None,
        has_k=kw >= 0.4, ks=ks_s / kw if kw > 0 else 0.0, kp=kp_s / kw if kw > 0 else 0.0,
        ha_sin=math.sin(math.radians(15.0 * ((h - 0.5) - 12.5))),
        sin_doy=math.sin(phase), cos_doy=math.cos(phase),
    )
    return s


def _pv_features(s: dict, pick: int | None = None) -> list[float]:
    """PV_FEATURES 순서의 선형 백본 입력. pick 을 주면 그 모델 일사만 사용한다(불확실성 밴드)."""
    pe, pg, pk = (v / 1000.0 for v in (s["poa"] if pick is None else [s["poa"][pick]] * 3))
    gm = (sum(s["ghi"]) / 3.0 if pick is None else s["ghi"][pick]) / 1000.0
    em = (pe + pg + pk) / 3.0
    return [
        pe, pg, pk, em * (s["t2m"] - 20.0) / 30.0, gm,
        s["honam"], s["cc"], s["yn"],
        em * s["lcc"], em * s["mcc"], em * s["hcc"], em * s["tcc"], em * s["tp"],
        em * s["ha_sin"], em * s["sin_doy"], em * s["cos_doy"], em * em,
        em * s["ks"] if s["has_k"] else 0.0, em * s["kp"] if s["has_k"] else 0.0,
    ]


def _pv_tree_features(s: dict, cf_linear: float, pick: int | None = None) -> list[float]:
    g3 = s["ghi"] if pick is None else [s["ghi"][pick]] * 3
    p3 = s["poa"] if pick is None else [s["poa"][pick]] * 3
    gm = sum(g3) / 3.0
    return [
        s["h"], gm / max(20.0, s["clr"]), sum(p3) / 3000.0, s["t2m"],
        s["lcc"], s["mcc"], s["hcc"], s["tcc"], s["tp"], s["sin_doy"], s["cos_doy"],
        (max(s["ghi"]) - min(s["ghi"])) / max(20.0, gm), s["lead"], cf_linear, s["honam"], s["yn"],
    ]


def _pv_tree_adjust(trees: list, x: list[float]) -> float:
    """잔차 트리 합. 노드=[피처번호, 임계값, 왼쪽(<=), 오른쪽], 리프=숫자."""
    total = 0.0
    try:
        for node in trees:
            while isinstance(node, list):
                node = node[2] if x[node[0]] <= node[1] else node[3]
            total += node
    except (IndexError, TypeError):
        return 0.0
    return max(-PV_TREE_CLAMP, min(PV_TREE_CLAMP, total)) if math.isfinite(total) else 0.0


def _pv_legacy_features(s: dict, pick: int | None = None) -> list[float]:
    """version < 8 모델(가중치 15개)용 피처."""
    ev, gv, kv = (v / 1000.0 for v in (s["ghi"] if pick is None else [s["ghi"][pick]] * 3))
    em = (ev + gv + kv) / 3.0
    kt = min(1.0, em * 1000.0 / (max(20.0, s["ext"]) * 0.78))
    ks, kp = (s["ks"], s["kp"]) if s["has_k"] else (0.0, 0.0)
    return [
        ev, gv, kv, em * (s["t2m"] - 20.0) / 30.0, em / s["sa"] * 0.25,
        s["honam"], s["cc"], s["yn"], em * s["lcc"], em * s["mcc"], em * s["hcc"],
        em * s["ha_sin"], em * ks, em * kp, em * kt ** 2 * max(0.0, 1.0 / s["sa"] - 1.0) * 0.5,
    ]


def _pv_predict_cf(tm: dict, s: dict, version: float, pick: int | None = None) -> float:
    """이용률 0–1. v8 은 KMA 가용 여부에 따라 별도 헤드를 쓰고 잔차 트리를 더한다."""
    if version < 8:
        weights, x = tm.get("weights") or [], _pv_legacy_features(s, pick)
    else:
        head = tm.get("weights_kma") if s["has_k"] else tm.get("weights_nokma")
        weights, x = head or tm.get("weights") or [], _pv_features(s, pick)
    # zip 이 짧은 쪽에 맞추므로 피처·가중치 길이가 달라도 예외가 나지 않는다.
    cf = sum(a * b for a, b in zip(weights, x))
    if version >= 8 and tm.get("residual_trees"):
        cf += _pv_tree_adjust(tm["residual_trees"], _pv_tree_features(s, cf, pick))
    return max(0.0, min(1.0, cf)) if math.isfinite(cf) else 0.0


def _pv_lead_shrink(model: dict, lead: int) -> float:
    """model["lead_shrink"] = {"2": α, "3": α}. 없거나 잘못된 값이면 0(축소 없음)."""
    table = model.get("lead_shrink")
    return finite_num(table.get(str(lead)), 0.0, 1.0) or 0.0 if isinstance(table, dict) else 0.0


def _pv_shrink_day(cf: dict[int, float], clr: dict[int, float], alpha: float) -> dict[int, float]:
    """하루 안의 청천 대비 이용률을 그날 평균으로 α 만큼 당긴다.

    먼 리드에서는 구름의 시간 위치가 맞지 않으므로 시간별 요철만 줄인다. 하루 발전량은 보존된다.
    """
    total = sum(clr[h] for h in cf)
    if alpha <= 0.0 or total <= 0.0:
        return cf
    ratio = sum(cf.values()) / total
    return {h: (1.0 - alpha) * v + alpha * ratio * clr[h] for h, v in cf.items()}


def _pv_solar_sin_alt_1h(day: dt.date, hour: int, lat_deg: float) -> float:
    doy = day.timetuple().tm_yday
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    ha = math.radians(15.0 * ((hour - 0.5) - 12.5))
    lat_r = math.radians(lat_deg)
    return max(0.28, math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha))


def _pv_load_latest_kma_sky(
    verif_p: Path, today: dt.date, target_cities: set[str], now: dt.datetime | None = None,
) -> tuple[str | None, dict[tuple[str, str, int], tuple[float, float, float]]]:
    """기상청 단기예보 TMP·SKY·POP. 시각별로 가장 최신 발표를 남긴다(오후 발표가 오전을 지우지 않음)."""
    kdir = verif_p / "kmafcst"
    limit = now.strftime("%Y%m%d%H") if now is not None else "9" * 10
    issues: dict[str, dict] = {}
    for offset in (-2, -1, 0):
        p = kdir / f"{today + dt.timedelta(days=offset):%Y%m%d}.json"
        doc = _read_json(p) if p.is_file() else None
        if isinstance(doc, dict):
            for iss_k, body in doc.items():
                if isinstance(body, dict) and re.fullmatch(r"[0-9]{10}", str(iss_k)) and iss_k <= limit:
                    issues[iss_k] = body
    out: dict[tuple[str, str, int], tuple[float, float, float]] = {}
    for iss_k in sorted(issues):
        for city in target_cities:
            tmp_m, sky_m, pop_m = (issues[iss_k].get(f"{city}{suffix}") for suffix in ("", "#SKY", "#POP"))
            if not isinstance(sky_m, dict):
                continue
            tmp_m = tmp_m if isinstance(tmp_m, dict) else {}
            pop_m = pop_m if isinstance(pop_m, dict) else {}
            for ymdh, sv in sky_m.items():
                # 발표 이전 시각에 채워진 값은 예보가 아니므로 제외한다.
                if not isinstance(ymdh, str) or len(ymdh) != 10 or ymdh < iss_k:
                    continue
                try:
                    hh = int(ymdh[8:10])
                    if 7 <= hh <= 19:
                        tv = tmp_m.get(ymdh)
                        out[(city, f"{ymdh[:4]}-{ymdh[4:6]}-{ymdh[6:8]}", hh)] = (
                            float(tv) if tv is not None else math.nan,
                            (float(sv) - 1.0) / 3.0,
                            float(pop_m.get(ymdh) or 0.0) / 100.0,
                        )
                except (TypeError, ValueError):
                    continue
    last = max(issues, default="")
    return (f"{last[4:6]}/{last[6:8]} {last[8:10]}KST" if out else None), out


def _pv_slot_row(row: dict) -> tuple[float, ...] | None:
    """예보 CSV 한 행 → (dswrf, t2m, lcc, mcc, hcc, tcc, tp). 일사가 없으면 None."""
    dswrf = finite_num(row.get("dswrf_avg_Wm2"), -5.0, 2000.0)
    if dswrf is None:
        return None
    rest = [finite_num(row.get(k), lo, hi) for k, lo, hi in (
        ("t2m_C", -60.0, 60.0), ("lcc_pct", 0.0, 100.0), ("mcc_pct", 0.0, 100.0),
        ("hcc_pct", 0.0, 100.0), ("tcc_pct", 0.0, 100.0), ("tp_mm", 0.0, 1000.0),
    )]
    return (max(0.0, dswrf), *(math.nan if v is None else v for v in rest))


def _pv_load_slots(
    verif_p: Path,
    days: set[dt.date],
    target_cities: set[str],
    now: dt.datetime | None = None,
    enable_kim_solar_1h: bool = True,
) -> tuple[dict[str, dict[tuple[str, str, int], tuple[float, ...]]], dict[str, dt.datetime]]:
    """(도시, 날짜, 끝시각) 슬롯마다 가장 최신 런을 남긴다.

    00/06UTC 런이 도착해도 그 런이 다루지 않는 당일 오전 슬롯은 이전 런 값을 유지한다.
    KIM 매시 일사는 같은 시각의 3시간 슬롯보다 오래되지 않은 런일 때만 samples[PV_KIM_1H] 에 넣는다.
    """
    first = min(days)
    months = {f"{first - dt.timedelta(days=7):%Y-%m}", *(f"{d:%Y-%m}" for d in days)}
    limit = now - dt.timedelta(hours=9) if now is not None else None
    slot_run: dict[tuple[str, str, str, int], dt.datetime] = {}
    samples: dict[str, dict[tuple[str, str, int], tuple[float, ...]]] = {}
    for path in sorted((verif_p / "forecast").glob("*.csv")):
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", path.stem) and path.stem not in months:
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    m = (row.get("model") or "").strip().upper()
                    city = (row.get("city") or "").strip()
                    if m not in PV_MODELS or city not in target_cities:
                        continue
                    if (row.get("win_h") or "").strip() not in ("3", "3.0"):
                        continue
                    try:
                        valid = _forecast_time(row.get("valid_kst") or row.get("valid"), KST)
                        run = _forecast_time(row.get("run_utc"), dt.timezone.utc)
                    except (ValueError, OverflowError):
                        continue
                    if valid.date() not in days or valid.hour not in PV_END_HOURS or valid.minute != 0:
                        continue
                    key = (city, valid.date().isoformat(), valid.hour)
                    if (limit is not None and run > limit) or run < slot_run.get((m, *key), run):
                        continue
                    vals = _pv_slot_row(row)
                    if vals is not None:
                        slot_run[(m, *key)] = run
                        samples.setdefault(m, {})[key] = vals
        except (OSError, UnicodeError, csv.Error):
            continue
    latest: dict[str, dt.datetime] = {}
    for (m, *_key), run in slot_run.items():
        latest[m] = max(run, latest.get(m, run))
    if enable_kim_solar_1h:
        native = {}
        for (city, iso, h), (run, flux) in _pv_load_kim_1h(verif_p, days, target_cities, now).items():
            slot = slot_run.get(("KIM", city, iso, (h + 2) // 3 * 3))
            if slot is None or run >= slot:
                native[(city, iso, h)] = flux
                latest["KIM"] = max(run, latest.get("KIM", run))
        if native:
            samples[PV_KIM_1H] = native
    return samples, latest


def _pv_load_kim_1h(
    verif_p: Path, days: set[dt.date], target_cities: set[str], now: dt.datetime | None = None,
) -> dict[tuple[str, str, int], tuple[dt.datetime, float]]:
    """KIM (h-1, h] 평균 일사 {(도시, 날짜, 끝시각 h): (런, W/m²)}. 시각별 최신 런, 파일이 없으면 빈 dict."""
    first = min(days)
    months = {f"{first - dt.timedelta(days=7):%Y-%m}", *(f"{d:%Y-%m}" for d in days)}
    limit = now - dt.timedelta(hours=9) if now is not None else None
    out: dict[tuple[str, str, int], tuple[dt.datetime, float]] = {}
    for month in sorted(months):
        try:
            with (verif_p / "kim_solar_1h" / f"{month}.csv").open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    city = (row.get("city") or "").strip()
                    flux = finite_num(row.get("dswrf_1h_Wm2"), -5.0, 2000.0)
                    if city not in target_cities or flux is None:
                        continue
                    try:
                        valid = _forecast_time(row.get("valid_kst"), KST)
                        run = _forecast_time(row.get("run_utc"), dt.timezone.utc)
                    except (ValueError, OverflowError):
                        continue
                    if valid.date() not in days or not 7 <= valid.hour <= 21 or valid.minute != 0:
                        continue
                    key = (city, valid.date().isoformat(), valid.hour)
                    if (limit is not None and run > limit) or (key in out and run < out[key][0]):
                        continue
                    out[key] = (run, max(0.0, flux))
        except (OSError, UnicodeError, csv.Error):
            continue
    return out


def _pv_blend_kim_1h(
    native: dict[tuple[str, str, int], float], q: float, blend: float, key: tuple[str, str, int], cg: dict,
) -> None:
    """3시간 슬롯에 쓰는 ENS p50 블렌딩을 매시 일사에도 적용한다. p50 은 블록 안에서 청천일사 모양으로 나눈다."""
    city, iso, end_h = key
    day = dt.date.fromisoformat(iso)
    clr = {h: _pv_hour_geometry(day, h, float(cg["lat"]), float(cg["lon"]))[0] for h in range(end_h - 2, end_h + 1)}
    total = sum(clr.values())
    for h, c in clr.items():
        if (city, iso, h) in native and total > 0.0:
            native[(city, iso, h)] = (1.0 - blend) * native[(city, iso, h)] + blend * 3.0 * q * c / total


def _pv_load_ens_ssrd(verif_p: Path, now: dt.datetime) -> tuple[str | None, dict[tuple[str, str, int], tuple[float, float, float]]]:
    """최신 ECMWF ENS 3시간 평균 일사 (도시, 날짜, 끝시각) → (p10, p50, p90). 없으면 (None, {})."""
    now_utc = now - dt.timedelta(hours=9)
    docs = []
    for path in (verif_p / "ens").glob("ssrd_*.json"):
        try:
            run = dt.datetime.strptime(path.stem[5:], "%Y%m%d%H")
        except ValueError:
            continue
        if dt.timedelta(0) <= now_utc - run <= dt.timedelta(hours=60):
            docs.append((run, path))
    for run, path in sorted(docs, reverse=True):
        doc = _read_json(path)
        if not isinstance(doc, dict) or doc.get("param") != "ssrd_Wm2" or doc.get("win_h") != 3:
            continue
        out: dict[tuple[str, str, int], tuple[float, float, float]] = {}
        cities = doc.get("cities")
        for city, body in (cities.items() if isinstance(cities, dict) else ()):
            if not isinstance(body, dict):
                continue
            series = [body.get(k) for k in ("valid_kst", "p10", "p50", "p90")]
            if not all(isinstance(v, list) for v in series):
                continue
            for vk, *raw in zip(*series):
                q = [finite_num(v, 0.0, 1500.0) for v in raw]
                vk = str(vk)
                if None in q or not q[0] <= q[1] <= q[2] or not re.fullmatch(r"[0-9]{10}", vk):
                    continue
                out[(city, f"{vk[:4]}-{vk[4:6]}-{vk[6:8]}", int(vk[8:]))] = tuple(q)
        if out:
            return f"{run:%m/%d %HUTC}", out
    return None, {}


def _pv_load_actuals(
    verif_p: Path, first: dt.date, now: dt.datetime, caps: dict[str, float],
) -> dict[tuple[str, int], dict[str, float]]:
    """확정된 시간 실적 {(날짜, 시각): {target: MW}}.

    5분 자료(YYYY-MM.csv)는 (h-1시, h시] 구간의 유효 패킷이 6건 이상인 시간만 인정한다.
    시간 자료(kpx_hourly*.csv)는 당일 미확정 값이 섞일 수 있어 어제까지만 쓴다.
    """
    cols = {"ppabtm": "ppabtm_mw", "total": "total_pv_mw", "market": ("market_pv_mw", "market_mw")}
    packets: dict[dt.datetime, dict[str, float]] = {}
    out: dict[tuple[str, int], dict[str, float]] = {}

    def values(row: dict) -> dict[str, float]:
        got = {}
        for tgt, col in cols.items():
            raw = row.get(col) if isinstance(col, str) else (row.get(col[0]) or row.get(col[1]))
            v = finite_num(raw, 0.0, 1.2 * caps.get(tgt, 0.0))
            if v:  # 수집기는 결측을 0 으로 적으므로 0 은 실적으로 보지 않는다.
                got[tgt] = v
        # 5분 패킷에서 ppa_mw·btm_mw 중 한쪽이 0/결측이면 부분 누락으로 보고 ppabtm·total 제외
        if (row.get("ppa_mw") is not None or row.get("btm_mw") is not None):
            ppa_v = finite_num(row.get("ppa_mw"), 0.0, 1.2 * caps.get("ppabtm", 0.0))
            btm_v = finite_num(row.get("btm_mw"), 0.0, 1.2 * caps.get("ppabtm", 0.0))
            if not ppa_v or not btm_v:
                got.pop("ppabtm", None)
                got.pop("total", None)
        if "ppabtm" not in got or "market" not in got:
            got.pop("total", None)
        return got

    lo, hi = f"{first:%Y%m%d}", f"{now:%Y%m%d%H%M%S}"
    for path in sorted((verif_p / "ppabtm").glob("*.csv")):
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}", path.stem) and not f"{first:%Y-%m}" <= path.stem <= f"{now:%Y-%m}":
            continue
        try:
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    stamp = (row.get("baseDateTime") or "").strip()
                    try:
                        if stamp:
                            if lo <= stamp <= hi:
                                packets[dt.datetime.strptime(stamp, "%Y%m%d%H%M%S")] = values(row)
                        elif lo <= (row.get("date") or "").replace("-", "") < f"{now:%Y%m%d}":
                            out[(row["date"], int(row["hour"]))] = values(row)
                    except (KeyError, TypeError, ValueError):
                        continue
        except (OSError, UnicodeError, csv.Error):
            continue
    grouped: dict[dt.datetime, dict[str, list[float]]] = {}
    for stamp, vals in packets.items():
        end = stamp.replace(minute=0, second=0)
        if end != stamp:
            end += dt.timedelta(hours=1)
        if end <= now:
            for tgt, v in vals.items():
                grouped.setdefault(end, {}).setdefault(tgt, []).append(v)
    for end, by_tgt in grouped.items():
        confirmed = {t: sum(v) / len(v) for t, v in by_tgt.items() if len(v) >= 6}
        if confirmed and end.hour:
            out[(end.date().isoformat(), end.hour)] = confirmed
    return out


def _pv_nowcast_factor(ratio: float, h: int, h0: int) -> float:
    """h0 시 잔차 비율(0.6–1.5)을 exp(-(h-h0)/4) 로 감쇠한 배율."""
    return 1.0 + (max(0.6, min(1.5, ratio)) - 1.0) * math.exp(-(h - h0) / 4.0) if h > h0 else 1.0


def _pv_capacity_scaler(ratios: list[float]) -> float:
    """최근 14일 청천 평일 정오 실적/예측 비율 → 유효설비용량 배율. 8슬롯 미만이면 1.0."""
    return max(0.92, min(1.12, median(ratios))) if len(ratios) >= 8 else 1.0


def _pv_si_ratio(verif_p: Path, now: dt.datetime, states: dict[int, dict], hours: dict[str, dict], city_geo: dict) -> tuple[int, float] | None:
    """PPABTM 미수신 시 쓰는 ASOS 일사(SI, MJ/m²) 실측/예보 비율(절반 반영). (h0, ratio) 또는 None."""
    path = verif_p / "obs" / f"{now:%Y-%m}.csv"
    stns = {str(PV_STN[c]): c for c in hours if c in PV_STN}
    got: dict[int, dict[str, float]] = {}
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                tm, city = str(row.get("TM") or ""), stns.get((row.get("STN") or "").strip())
                si = finite_num(row.get("SI"), 0.0, 5.0)
                if city and si is not None and tm[:10] == now.date().isoformat() and tm[11:13].isdigit():
                    got.setdefault(int(tm[11:13]), {})[city] = si / 0.0036
    except (OSError, UnicodeError, csv.Error):
        return None
    for h0 in sorted((h for h in got if 11 <= h <= now.hour and h in states), reverse=True):
        obs = fc = share = 0.0
        for city, wm2 in got[h0].items():
            rows = [hours[city][(m, h0)][0] for m in PV_MODELS if (m, h0) in hours[city]]
            if rows:
                sh = float(city_geo[city].get("share") or 0.0)
                obs, fc, share = obs + sh * wm2, fc + sh * sum(rows) / len(rows), share + sh
        if share >= 0.5 and fc >= 50.0 * share:
            return h0, 1.0 + PV_SI_WEIGHT * (obs / fc - 1.0)
    return None


# ── 한국형 재생e 수급압박지수(K-RSI, D+0–D+4) ──────────────────────────────────
# 월 중순(15일) 정오대 기대 이용률(%) — 반올림한 계절 대표값만 싣고 일별 실적은 저장소에 두지 않는다.
KRSI_EXPECTED_CF = (44.7, 51.9, 58.3, 59.7, 61.6, 54.8, 48.2, 51.5, 48.7, 48.7, 44.2, 34.5)
KRSI_HOURS = (12, 13, 14, 15)  # 끝시각 기준 = 11:00–15:00 KST (2022–2026 보정과 동일 구간)
KRSI_HORIZON_DAYS = 5  # 시간별 차트(hourly)는 D+0–D+3 그대로 두고 지수만 D+4 까지 낸다.
# 양력 고정 공휴일(MM-DD)과 2021–2027년 음력·대체·임시공휴일·선거일(주말과 겹치는 날은 생략).
# 음력·대체공휴일은 해마다 추가해야 한다.
KRSI_FIXED_HOLIDAYS = frozenset((
    "01-01", "03-01", "05-01", "05-05", "06-06", "07-17", "08-15", "10-03", "10-09", "12-25",
))
KRSI_EXTRA_HOLIDAYS = frozenset((
    "2021-02-11", "2021-02-12", "2021-05-19", "2021-08-16", "2021-09-20", "2021-09-21", "2021-09-22",
    "2021-10-04", "2021-10-11",
    "2022-01-31", "2022-02-01", "2022-02-02", "2022-03-09", "2022-06-01", "2022-09-09", "2022-09-12", "2022-10-10",
    "2023-01-23", "2023-01-24", "2023-05-29", "2023-09-28", "2023-09-29", "2023-10-02",
    "2024-02-09", "2024-02-12", "2024-04-10", "2024-05-06", "2024-05-15", "2024-09-16", "2024-09-17", "2024-09-18",
    "2024-10-01",
    "2025-01-27", "2025-01-28", "2025-01-29", "2025-01-30", "2025-03-03", "2025-05-06", "2025-06-03",
    "2025-10-06", "2025-10-07", "2025-10-08",
    "2026-02-16", "2026-02-17", "2026-02-18", "2026-03-02", "2026-05-25", "2026-06-03", "2026-08-17",
    "2026-09-24", "2026-09-25", "2026-10-05",
    "2027-02-08", "2027-02-09", "2027-05-13", "2027-08-16", "2027-09-14", "2027-09-15", "2027-09-16",
    "2027-10-04", "2027-10-11", "2027-12-27",
))


def _krsi_expected_gw(day: dt.date, total_cap_mw: float) -> float:
    """12개 월 중순 이용률을 날짜로 선형보간(12월↔1월 연결)한 정오대 기대 출력(GW)."""
    first = day.replace(day=1)
    left = first if day.day >= 15 else first - dt.timedelta(days=1)
    start = left.replace(day=15)
    end = (start + dt.timedelta(days=31)).replace(day=15)
    a, b = KRSI_EXPECTED_CF[start.month - 1], KRSI_EXPECTED_CF[end.month - 1]
    cf = a + (b - a) * (day - start).days / (end - start).days
    return cf / 100.0 * total_cap_mw / 1000.0


def _krsi_offday(day: dt.date) -> bool:
    if day.year < 2026 and (day.month, day.day) == (7, 17):  # 제헌절은 2026년에 공휴일로 재지정됐다.
        return day.weekday() >= 5
    return day.weekday() >= 5 or f"{day:%m-%d}" in KRSI_FIXED_HOLIDAYS or day.isoformat() in KRSI_EXTRA_HOLIDAYS


def _pv_load_latest_sukub(verif_p: Path, today: dt.date, now: dt.datetime | None = None) -> dict | None:
    """now(KST) 이전 24시간 안의 가장 최근 전력수급현황(Sukub5mToday). 공급예비력이 없는 행은 건너뛴다."""
    if now is None:
        now = dt.datetime.combine(today, dt.time(23, 59, 59))
    elif now.tzinfo is not None:
        now = now.astimezone(KST).replace(tzinfo=None)
    since = now - dt.timedelta(hours=24)
    best: tuple[dt.datetime, dict] | None = None
    for month in sorted({f"{since:%Y-%m}", f"{now:%Y-%m}"}):
        try:
            with (Path(verif_p) / "sukub" / f"{month}.csv").open(encoding="utf-8-sig", newline="") as stream:
                for row in csv.DictReader(stream):
                    try:
                        stamp = dt.datetime.strptime((row.get("baseDateTime") or "").strip(), "%Y%m%d%H%M%S")
                    except ValueError:
                        continue
                    if since <= stamp <= now and (best is None or stamp >= best[0]) \
                            and finite_num(row.get("supp_reserve_mw"), 0.0, 200000.0) is not None:
                        best = (stamp, row)
        except (OSError, UnicodeError, csv.Error):
            continue
    if best is None:
        return None
    stamp, row = best

    def gw(col: str) -> float | None:
        v = finite_num(row.get(col), 0.0, 200000.0)
        return None if v is None else round(v / 1000.0, 3)

    return {
        "kst_iso": f"{stamp:%Y-%m-%d %H:%M}",
        "supp_ability_gw": gw("supp_ability_mw"),
        "curr_pwr_tot_gw": gw("curr_pwr_tot_mw"),
        "forecast_load_gw": gw("forecast_load_mw"),
        "supp_reserve_gw": gw("supp_reserve_mw"),
        "supp_reserve_rate": finite_num(row.get("supp_reserve_rate"), 0.0, 1000.0),
        "oper_reserve_gw": gw("oper_reserve_mw"),
    }


def _krsi_temp_anomalies(verif_p: Path, day_list: list[dt.date], now: dt.datetime | None = None) -> dict[str, float]:
    """단기예보 전국가중 일평균((TMN+TMX)/2) − 1991–2020 평년(℃). 최저·최고가 갖춰지지 않은 날은 뺀다."""
    limit = now.strftime("%Y%m%d%H") if now is not None else "9" * 10
    issues: dict[str, dict] = {}
    for offset in (-2, -1, 0):
        doc = _read_json(Path(verif_p) / "kmafcst" / f"{day_list[0] + dt.timedelta(days=offset):%Y%m%d}.json")
        for key, body in (doc.items() if isinstance(doc, dict) else ()):
            if isinstance(body, dict) and re.fullmatch(r"[0-9]{10}", str(key)) and key <= limit:
                issues[key] = body
    temps: dict[tuple[str, str, str], float] = {}  # 최신 발표가 이전 발표를 덮는다(당일 최저는 이전 발표에만 있음)
    for key in sorted(issues):
        for city in CITY_ORDER:
            for kind in ("TMN", "TMX"):
                series = issues[key].get(f"{city}#{kind}")
                for ymdh, raw in (series.items() if isinstance(series, dict) else ()):
                    v = finite_num(raw, -60.0, 60.0)
                    if v is not None:
                        temps[(city, kind, str(ymdh)[:8])] = v
    normals = _read_json(Path(BASE_DIR) / "energy_runtime" / "energy_normals.json") or {}
    out: dict[str, float] = {}
    for day in day_list:
        norm = normals.get(f"{day:%m-%d}") or {}
        vals = [weighted_8city_1({c: temps.get((c, kind, f"{day:%Y%m%d}")) for c in CITY_ORDER}) for kind in ("TMN", "TMX")]
        vals += [finite_num((norm.get(k) or {}).get("mean")) for k in ("min", "max")]
        if None not in vals:
            out[day.isoformat()] = round((vals[0] + vals[1] - vals[2] - vals[3]) / 2.0, 1) + 0.0  # -0.0 방지
    return out


def _krsi_tier(score: int) -> str:
    # KPX 전력수급 비상단계(관심·주의·경계·심각)와 혼동하지 않도록 '태양광'을 붙인다.
    return "태양광 경고" if score >= 80 else "태양광 유의" if score >= 60 else "태양광 관심" if score >= 40 else "정상"


def _krsi_prior_streak(
    verif_p: Path,
    today: dt.date,
    total_cap_mw: float,
    now: dt.datetime | None = None,
    max_lookback: int = 7,
) -> int:
    """직전 실적(verification/ppabtm)에서 어제까지 이어진 정오대 40% 이상 저출력 연속일수를 센다."""
    if total_cap_mw <= 0.0:
        return 0
    start = today - dt.timedelta(days=max_lookback)
    cutoff = now if now is not None else dt.datetime.combine(today, dt.time(0, 0))
    actuals = _pv_load_actuals(verif_p, start, cutoff, {"total": total_cap_mw})
    if not actuals:
        return 0
    streak = 0
    for k in range(1, max_lookback + 1):
        day = today - dt.timedelta(days=k)
        iso = day.isoformat()
        vals = [actuals[(iso, h)]["total"] for h in KRSI_HOURS if (iso, h) in actuals and "total" in actuals[(iso, h)]]
        expected = _krsi_expected_gw(day, total_cap_mw)
        if len(vals) < len(KRSI_HOURS) or expected <= 0.0:
            break
        output = sum(vals) / len(vals) / 1000.0
        rel = 100.0 * max(0.0, expected - output) / expected
        if rel >= 40.0:
            streak += 1
        else:
            break
    return streak


def _build_krsi(
    hourly: list[dict],
    day_list: list[dt.date],
    total_cap_mw: float,
    sukub: dict | None = None,
    temp_anom_by_date: dict[str, float] | None = None,
    initial_streak: int = 0,
) -> dict:
    """총 태양광 예측으로 D+0–D+4 수급압박지수를 만든다: 공급결손 S(0–60) + 수요·정비 D(0–25) + 지속 P(0–18).

    공급예비력 항목은 참고값이며 점수에 넣지 않는다. 실시간 예비력에는 당일 태양광 결손이 이미
    반영돼 있으므로, 당일 결손을 되돌린 '평상 일사 예비력'에서 각 날의 결손을 한 번만 뺀다.
    """
    midday: dict[str, dict[int, float]] = {}
    midday_pp: dict[str, dict[int, float]] = {}
    for row in hourly:
        tgts = row.get("targets") or {}
        mw = finite_num((tgts.get("total") or {}).get("mw"), 0.0, 1e6)
        pp_mw = finite_num((tgts.get("ppabtm") or {}).get("mw"), 0.0, 1e6)
        # 기상 입력이 없는 시각은 0 MW 로 채워지므로(regions_wm2 가 빔) 결손으로 세지 않는다.
        if row.get("hour") in KRSI_HOURS and mw is not None and row.get("regions_wm2") != {}:
            midday.setdefault(row["date"], {})[row["hour"]] = mw
            if pp_mw is not None:
                midday_pp.setdefault(row["date"], {})[row["hour"]] = pp_mw
    reserve = finite_num((sukub or {}).get("supp_reserve_gw"), 0.0, 200.0)
    d0_deficit: float | None = None
    days: list[dict] = []
    streak = max(0, int(initial_streak))
    for lead, day in enumerate(day_list):
        iso = day.isoformat()
        got = midday.get(iso, {})
        expected = _krsi_expected_gw(day, total_cap_mw)
        if len(got) < len(KRSI_HOURS) or expected <= 0.0:
            streak = 0
            continue
        output = sum(got.values()) / len(got) / 1000.0
        peak_hour = max(got, key=got.get)
        peak_gw = got[peak_hour] / 1000.0
        pp_got = midday_pp.get(iso, {})
        ppabtm_peak_gw = (max(pp_got.values()) / 1000.0) if pp_got else None
        deficit = max(0.0, expected - output)
        rel = 100.0 * deficit / expected
        streak = streak + 1 if rel >= 40.0 else 0
        offday = _krsi_offday(day)
        anom = finite_num((temp_anom_by_date or {}).get(iso), -40.0, 40.0)

        s = min(40.0, 2.0 * deficit) + min(20.0, 0.25 * rel)
        d = 0.0
        if not offday and deficit >= 5.0:
            if day.month in (12, 1, 2):
                d = 15.0 - 1.5 * (anom or 0.0)
            elif day.month in (6, 7, 8):
                d = 5.0 + 3.0 * (anom or 0.0)
            else:
                d = 10.0
            d = max(0.0, min(25.0, d))
        p = 0.0 if streak < 2 else 8.0 if streak == 2 else 12.0 if streak == 3 else 15.0 if streak == 4 else 18.0
        raw = min(100, int(s + d + p + 0.5))
        score = min(raw, 59) if offday else raw
        if lead >= 2 and streak < 2:
            score = min(score, 79)

        if lead == 0:
            d0_deficit = deficit
        normal_reserve = expected_reserve = erosion = None
        if lead <= 1 and reserve and d0_deficit is not None:
            normal_reserve = reserve + d0_deficit
            expected_reserve = normal_reserve - deficit
            erosion = round(100.0 * deficit / normal_reserve, 1)
        days.append({
            "date": iso,
            "lead": lead,
            "offday": offday,
            "output_gw": round(output, 2),
            "peak_gw": round(peak_gw, 2),
            "ppabtm_peak_gw": None if ppabtm_peak_gw is None else round(ppabtm_peak_gw, 2),
            "peak_hour": peak_hour,
            "expected_gw": round(expected, 2),
            "deficit_gw": round(deficit, 2),
            "rel_drop_pct": round(rel, 1),
            "temp_anom": anom,
            "streak": streak,
            "s": round(s, 1),
            "d": round(d, 1),
            "p": round(p, 1),
            "score": score,
            "capped": score < raw,
            "tier": _krsi_tier(score),
            "normal_sun_reserve_gw": None if normal_reserve is None else round(normal_reserve, 2),
            "expected_reserve_gw": None if expected_reserve is None else round(expected_reserve, 2),
            "erosion_pct": erosion,
        })
    return {"version": 1, "days": days, "sukub": sukub, "scope": "total_pv_national"}


KCRI_TIERS = ("보통", "관심", "주의")


def _kcri_level(kc_eff: float, offday: bool, mild: bool) -> int:
    """육지 출력제어 잠재 리스크(K-CRI · 실험) 무학습 3단계 규칙: 0=보통, 1=관심, 2=주의."""
    if offday:
        return 2 if kc_eff >= 0.90 else 1 if kc_eff >= 0.80 else 0
    if kc_eff >= 0.98:
        return 2 if mild else 1
    return 1 if kc_eff >= 0.90 else 0


def _build_kcri(midday_states: dict[str, dict[int, dict]], day_list: list[dt.date]) -> dict:
    """D+0–D+4 육지 출력제어 잠재 리스크(K-CRI · 실험). 제주 Track 3 는 입찰제 보고 변경으로 비활성."""
    days: list[dict] = []
    for lead, day in enumerate(day_list):
        iso = day.isoformat()
        got = midday_states.get(iso, {})
        if len(got) < len(KRSI_HOURS):
            continue
        kc_h_vals = [finite_num(s.get("kc_honam"), 0.0, 2.5) for s in got.values()]
        kc_n_vals = [finite_num(s.get("kc_nat"), 0.0, 2.5) for s in got.values()]
        t_vals = [finite_num(s.get("t2m"), -60.0, 60.0) for s in got.values()]
        if None in kc_h_vals or None in kc_n_vals or None in t_vals:
            continue
        kc_honam = sum(kc_h_vals) / len(kc_h_vals)
        kc_nat = sum(kc_n_vals) / len(kc_n_vals)
        kc_eff = 0.5 * (kc_honam + kc_nat)
        temp_c = sum(t_vals) / len(t_vals)
        mild = abs(temp_c - 19.0) <= 9.0
        offday = _krsi_offday(day)
        level = _kcri_level(kc_eff, offday, mild)
        days.append({
            "date": iso,
            "lead": lead,
            "offday": offday,
            "kc_honam": round(kc_honam, 3),
            "kc_nat": round(kc_nat, 3),
            "kc_eff": round(kc_eff, 3),
            "temp_c": round(temp_c, 1),
            "mild": mild,
            "level": level,
            "tier": KCRI_TIERS[level],
            "temp_capped": (not offday) and kc_eff >= 0.98 and (not mild),
        })
    return {
        "version": 1,
        "status": "experimental",
        "scope": "mainland",
        "jeju_enabled": False,
        "days": days,
    }


def _krsi_extra_rows(
    samples: dict, city_geo: dict[str, dict], kma_sky: dict, model: dict, version: float,
    day: dt.date, lead: int, gain: float,
    kcri_states: dict[str, dict[int, dict]] | None = None,
) -> list[dict]:
    """hourly 에 싣지 않는 날(D+4)의 정오대 총 태양광 출력. 정오대 4시간이 다 없으면 _build_krsi 가 그날을 뺀다."""
    tm = model["target_models"].get("total")
    hours = _pv_day_hours(samples, city_geo, day) if tm else {}
    if not hours:
        return []
    states = {h: _pv_hour_state(hours, city_geo, day, h, kma_sky, lead) for h in range(7, 20)}
    states = {h: s for h, s in states.items() if s is not None}
    if kcri_states is not None:
        iso = day.isoformat()
        for h in KRSI_HOURS:
            if h in states:
                kcri_states.setdefault(iso, {})[h] = states[h]
    raw = {h: _pv_predict_cf(tm, s, version) for h, s in states.items()}
    # 축소 계수는 D+3 까지만 학습되므로 그 뒤는 D+3 값을 쓴다.
    cf = _pv_shrink_day(raw, {h: s["clr"] for h, s in states.items()}, _pv_lead_shrink(model, min(lead, 3)))
    cap = float(tm.get("capacity_mw") or 1.0)
    return [{"date": day.isoformat(), "hour": h, "regions_wm2": states[h]["regions"],
             "targets": {"total": {"mw": round_half_up_0(min(1.0, gain * cf[h]) * cap) or 0}}}
            for h in KRSI_HOURS if h in cf]


def build_pv_forecast(
    verif_p: Path,
    today: dt.date,
    model_path: Path | None = None,
    now: dt.datetime | None = None,
    enable_capacity_scaler: bool = False,
    enable_nowcast: bool = False,
    enable_kim_solar_1h: bool = False,
    temp_anom_by_date: dict[str, float] | None = None,
) -> dict | None:
    """D+0–D+3 1시간 이용률(CF %)·MW 예측 (PPABTM / 전체 / 시장內). krsi 만 D+4 까지 낸다.

    now(KST) 이후의 런·발표·실적은 쓰지 않는다. now 를 생략하면 현재 시각을 쓰되, today 가 오늘이
    아니면 시점 제한과 나우캐스팅·설비용량 보정을 모두 끈다.
    """
    verif_p = Path(verif_p)
    mp = Path(model_path) if model_path is not None else (Path(BASE_DIR) / "models" / "pv_forecast.json")
    model = _read_json(mp)
    if not isinstance(model, dict) or not isinstance(model.get("target_models"), dict):
        return None
    target_models: dict[str, dict] = model["target_models"]
    city_geo: dict[str, dict] = model.get("city_geo") or {}
    target_cities = set(city_geo)
    if not target_cities:
        return None
    version = finite_num(model.get("version"), 0, 1000) or 5
    caps = {t: float(tm.get("capacity_mw") or 1.0) for t, tm in target_models.items()}
    if now is None:
        now = now_kst()
        now = now if now.date() == today else None
    if now is not None and now.tzinfo is not None:
        now = now.astimezone(KST).replace(tzinfo=None)

    day_list = [today + dt.timedelta(days=offset) for offset in range(4)]
    krsi_days = [today + dt.timedelta(days=offset) for offset in range(KRSI_HORIZON_DAYS)]
    past = [today - dt.timedelta(days=k) for k in range(1, 15)]
    need_actuals = now is not None and (enable_capacity_scaler or enable_nowcast)
    actuals = _pv_load_actuals(verif_p, past[-1] if enable_capacity_scaler else today, now, caps) if need_actuals else {}
    recent = [d for d in past if enable_capacity_scaler and d.weekday() < 5 and any((d.isoformat(), h) in actuals for h in range(11, 15))]
    kma_issue, kma_sky = _pv_load_latest_kma_sky(verif_p, today, target_cities, now)
    samples, latest_runs = _pv_load_slots(
        verif_p, {*krsi_days, *recent}, target_cities, now, enable_kim_solar_1h=enable_kim_solar_1h,
    )
    horizon = {d.isoformat() for d in day_list}
    kim_1h_hours = len({k[1:] for k in samples.get(PV_KIM_1H, ()) if k[1] in horizon})

    # 최근 14일 청천 평일 정오(11–14시) 실적/예측 → 유효설비용량 배율 (기본 OFF: 선택 편향 방지)
    scaler = {t: 1.0 for t in target_models}
    if enable_capacity_scaler and recent:
        ratios: dict[str, list[float]] = {t: [] for t in target_models}
        for d in recent:
            hours = _pv_day_hours(samples, city_geo, d)
            for h in range(11, 15):
                got = actuals.get((d.isoformat(), h))
                s = _pv_hour_state(hours, city_geo, d, h, {}, 0) if got and hours else None
                if s is None or sum(s["ghi"]) / 3.0 < 0.80 * s["clr"]:
                    continue
                for tgt, tm in target_models.items():
                    pred = _pv_predict_cf(tm, s, version) * caps[tgt]
                    if tgt in got and pred > 0.1 * caps[tgt]:
                        ratios[tgt].append(got[tgt] / pred)
        scaler = {t: _pv_capacity_scaler(r) for t, r in ratios.items()}

    # D+2–D+3: ENS p50 블렌딩, p10/p90 은 밴드 계산용 별도 시나리오 (K-RSI 용 D+4 는 D+3 비중을 쓴다)
    ens_run, ens = _pv_load_ens_ssrd(verif_p, now or dt.datetime.combine(today, dt.time(23)))
    ens_bands: list[dict[str, dict]] = [{m: {} for m in PV_MODELS} for _ in range(2)]
    for lead, blend in (*PV_ENS_BLEND.items(), (4, PV_ENS_BLEND[3])):
        iso = krsi_days[lead].isoformat()
        for key in [k for k in ens if k[1] == iso and k[2] in PV_END_HOURS and k[0] in city_geo and PV_KIM_1H in samples]:
            _pv_blend_kim_1h(samples[PV_KIM_1H], ens[key][1], blend, key, city_geo[key[0]])
        for m, slots in ((m, samples[m]) for m in PV_MODELS if m in samples):
            for key in [k for k in slots if k[1] == iso]:
                q = ens.get(key)
                if q is not None:
                    row = slots[key]
                    slots[key] = ((1.0 - blend) * row[0] + blend * q[1], *row[1:])
                for band, flux in zip(ens_bands, (q[0], q[2]) if q else (None, None)):
                    band[m][key] = slots[key] if flux is None else (flux, *slots[key][1:])

    hourly: list[dict] = []
    kcri_states: dict[str, dict[int, dict]] = {}
    nowcast: dict | None = None
    ens_used = False
    for lead, day_obj in enumerate(day_list):
        iso = day_obj.isoformat()
        hours = _pv_day_hours(samples, city_geo, day_obj)
        if not hours:
            continue
        states = {h: _pv_hour_state(hours, city_geo, day_obj, h, kma_sky, lead) for h in range(7, 20)}
        states = {h: s for h, s in states.items() if s is not None}
        for h in KRSI_HOURS:
            if h in states:
                kcri_states.setdefault(iso, {})[h] = states[h]
        clear = {h: s["clr"] for h, s in states.items()}
        alpha = _pv_lead_shrink(model, lead)

        def day_cf(tm: dict, by_hour: dict[int, dict], pick: dict[int, int] | None = None) -> dict[int, float]:
            raw = {h: _pv_predict_cf(tm, s, version, pick=pick[h] if pick else None) for h, s in by_hour.items()}
            return _pv_shrink_day(raw, clear, alpha)

        base = {(t, h): scaler[t] * v for t, tm in target_models.items() for h, v in day_cf(tm, states).items()}

        # 당일 나우캐스팅 (기본 OFF: D+0–D+3 NWP 중심 운영, enable_nowcast=True 로 옵트인 가능)
        h0: dict[str, int] = {}
        ratio: dict[str, float] = {}
        if enable_nowcast and lead == 0 and now is not None and now.date() == today:
            for tgt in target_models:
                done = [h for h in states if h >= 11 and tgt in actuals.get((iso, h), {})
                        and base[(tgt, h)] >= 0.05]
                if done:
                    h0[tgt] = max(done)
                    ratio[tgt] = actuals[(iso, h0[tgt])][tgt] / caps[tgt] / base[(tgt, h0[tgt])]
            source = "ppabtm" if "ppabtm" in ratio else None
            if "ppabtm" not in ratio and (si := _pv_si_ratio(verif_p, now, states, hours, city_geo)):
                source = "asos_si"
                for t in target_models:
                    if t not in ratio:
                        h0[t], ratio[t] = si
            if ratio:
                ratio = {t: max(0.6, min(1.5, r)) for t, r in ratio.items()}
                nowcast = {"source": source, "h0": max(h0.values()),
                           "ratio": {t: round(r, 3) for t, r in ratio.items()}}

        ens_states: list[dict[int, dict]] = []
        if lead in PV_ENS_BLEND and any(k[1] == iso for k in ens):
            for band in ens_bands:
                hn = _pv_day_hours(band, city_geo, day_obj)
                ens_states.append({h: s for h in states if hn and (
                    s := _pv_hour_state(hn, city_geo, day_obj, h, kma_sky, lead)) is not None})
            ens_used = True
        order = {h: sorted(range(3), key=lambda i: s["ghi"][i]) for h, s in states.items()}
        members = {t: [*(day_cf(tm, states, {h: o[i] for h, o in order.items()}) for i in (0, -1)),
                       *(day_cf(tm, es) for es in ens_states)] for t, tm in target_models.items()}

        for h in range(1, 25):
            targets_out: dict[str, dict] = {}
            s = states.get(h)
            for tgt, tm in target_models.items():
                if s is None:
                    targets_out[tgt] = {"cf_pct": 0.0, "lo_cf_pct": 0.0, "hi_cf_pct": 0.0, "m3_cf_pct": 0.0, "mw": 0}
                    continue
                gain = _pv_nowcast_factor(ratio[tgt], h, h0[tgt]) if tgt in ratio else 1.0
                cf = min(1.0, base[(tgt, h)] * gain)
                band = [min(1.0, m[h] * scaler[tgt] * gain) for m in members[tgt] if h in m]
                cf_m3 = max(0.0, min(1.0, float(tm.get("mean3_slope") or 0.0) * sum(s["ghi"]) / 3000.0))
                targets_out[tgt] = {
                    "cf_pct": round_half_up_1(cf * 100.0) or 0.0,
                    "lo_cf_pct": round_half_up_1(min(cf, *band) * 100.0) or 0.0,
                    "hi_cf_pct": round_half_up_1(max(cf, *band) * 100.0) or 0.0,
                    "m3_cf_pct": round_half_up_1(cf_m3 * 100.0) or 0.0,
                    "mw": round_half_up_0(cf * caps[tgt]) or 0,
                }
            pp = targets_out.get("ppabtm") or next(iter(targets_out.values()))
            pp_cap = caps.get("ppabtm", 26000.0)
            hourly.append({
                "valid_kst": f"{iso} {h:02d}:00",
                "date": iso,
                "hour": h,
                "proposed_mw": pp["mw"],
                "mean3_mw": round_half_up_0(pp["m3_cf_pct"] / 100.0 * pp_cap) or 0,
                "band_lo_mw": round_half_up_0(pp["lo_cf_pct"] / 100.0 * pp_cap) or 0,
                "band_hi_mw": round_half_up_0(pp["hi_cf_pct"] / 100.0 * pp_cap) or 0,
                "cf_pct": pp["cf_pct"],
                "targets": targets_out,
                "regions_wm2": s["regions"] if s else {},
            })

    if temp_anom_by_date is None:
        temp_anom_by_date = _krsi_temp_anomalies(verif_p, krsi_days, now)
    prior_streak = _krsi_prior_streak(verif_p, today, caps.get("total", 0.0), now)
    extra = [row for lead in range(len(day_list), len(krsi_days)) for row in _krsi_extra_rows(
        samples, city_geo, kma_sky, model, version, krsi_days[lead], lead, scaler.get("total", 1.0),
        kcri_states=kcri_states)]
    krsi = _build_krsi(
        [*hourly, *extra], krsi_days, caps.get("total", 0.0),
        _pv_load_latest_sukub(verif_p, today, now), temp_anom_by_date,
        initial_streak=prior_streak,
    )
    kcri = _build_kcri(kcri_states, krsi_days)

    return {
        "model_version": model.get("version", 5),
        "architecture": model.get("architecture", "direct_cf_1h_kpx_ppabtm"),
        "resolution": model.get("resolution", "1h"),
        "horizon_days": 4,
        "capacities_mw": model.get("capacities_mw") or {"ppabtm": 26000.0, "total": 36500.0, "market": 10500.0},
        "peaks": model.get("peaks") or {},
        "peak_mw": model.get("peak_mw"),
        "runs": {m: run_dt.strftime("%m/%d %HUTC") for m, run_dt in sorted(latest_runs.items())},
        "kim_solar_1h_hours": kim_1h_hours,
        "kma_issue": kma_issue,
        "ens_run": ens_run if ens_used else None,
        "capacity_scaler": {t: round(v, 4) for t, v in scaler.items()},
        "nowcast": nowcast,
        "hourly": hourly,
        "krsi": krsi,
        "kcri": kcri,
        "backtest": {
            "data_range": model.get("data_range"),
            "eval_range": model.get("eval_range"),
            "eval_slots": model.get("eval_slots"),
            "benchmarks": model.get("benchmarks"),
            "benchmarks_by_target": model.get("benchmarks_by_target"),
            "monthly": model.get("monthly"),
            "daily_eval_series": model.get("daily_eval_series"),
            "lead_benchmarks": model.get("lead_benchmarks"),
        },
    }


def copy_krsi_history(site_dir: str | Path, *verif_dirs: str | Path) -> bool:
    """tools/build_krsi_history.py 가 만든 공개 이력을 site_dir/energy_main/ 에 싣는다. 먼저 찾은 유효본을 쓴다."""
    for verif_dir in verif_dirs:
        doc = _read_json(Path(verif_dir) / "krsi_history.json")
        if isinstance(doc, dict) and isinstance(doc.get("days"), list):
            _atomic_write_json(Path(site_dir) / "energy_main" / "krsi_history.json", doc, compact=True)
            return True
    return False


# ── 7. 전체 정적 번들 생성 (site_dir/energy_main/latest.json) ─────────────────
def build_bundle(
    site_dir: str | Path,
    verif_dir: str | Path = VERIF_DIR,
    now: dt.datetime | None = None,
) -> dict:
    site_p = Path(site_dir)
    verif_p = Path(verif_dir)
    now = now or now_kst()
    today = now.date()
    now_ymdh = now.strftime("%Y%m%d%H")

    today_ymd = today.strftime("%Y%m%d")
    base_days = [today - dt.timedelta(days=k) for k in (1, 2, 3)]
    base_ymds = [d.strftime("%Y%m%d") for d in base_days]

    # 육상특보: export_briefing 이 방금 만든 briefing/latest.json 재사용 (네트워크 중복 호출 0)
    briefing_doc = _read_json(site_p / "briefing" / "latest.json")
    raw_warnings = briefing_doc.get("warnings") if isinstance(briefing_doc, dict) else None
    warn_time = str(briefing_doc.get("generated_kst", "")) if isinstance(briefing_doc, dict) else ""
    warnings_block = format_warnings(raw_warnings if isinstance(raw_warnings, list) else [], warn_time)

    obs_days = [today - dt.timedelta(days=k) for k in range(0, 4)] + [today + dt.timedelta(days=1)]
    obs = load_recent_obs(verif_p, obs_days)
    shorts, mids = _load_fc_archive(site_p, verif_p)

    reports: dict[str, dict] = {}
    cur_rep = build_report_snapshot(
        today,
        is_today=True,
        now_ymdh=now_ymdh,
        site_dir=site_p,
        shorts=shorts,
        mids=mids,
        obs=obs,
    )
    if cur_rep:
        reports[today_ymd] = cur_rep

    for b_day, b_ymd in zip(base_days, base_ymds):
        b_rep = build_report_snapshot(
            b_day,
            is_today=False,
            now_ymdh=now_ymdh,
            site_dir=site_p,
            shorts=shorts,
            mids=mids,
            obs=obs,
        )
        if b_rep:
            reports[b_ymd] = b_rep

    all_iso_dates = sorted({
        r["date"]
        for rep in reports.values()
        for r in rep.get("rows", [])
        if r.get("date")
    })
    normals, seoul_normals, seoul_norm_src = load_normals_pair(verif_p, all_iso_dates)
    wind = build_wind_section(today, base_ymds, now_ymdh, verif_p, obs)
    hourly_kmaf = build_hourly_kmaf(today, verif_p, obs)
    copy_krsi_history(site_p, verif_p, Path(BASE_DIR) / "verification")

    return {
        "schema": SCHEMA_VERSION,
        "generated_kst": now.strftime("%Y-%m-%d %H:%M"),
        "today": today.isoformat(),
        "today_ymd": today_ymd,
        "base_presets": [
            {"key": base_ymds[0], "tag": "D-1", "label": f"D-1({base_days[0]:%m/%d})"},
            {"key": base_ymds[1], "tag": "D-2", "label": f"D-2({base_days[1]:%m/%d})"},
            {"key": base_ymds[2], "tag": "D-3", "label": f"D-3({base_days[2]:%m/%d})"},
        ],
        "seoul_normals_source": seoul_norm_src,
        "warnings": warnings_block,
        "reports": reports,
        "normals": normals,
        "seoul_normals": seoul_normals,
        "wind": wind,
        "hourly_kmaf": hourly_kmaf,
        "ens": load_latest_ens(verif_p, now),
        "solar_outlook": build_solar_outlook(verif_p, today),
        "pv_forecast": build_pv_forecast(verif_p, today, now=now),
    }


def export(site_dir: str | Path, verif_dir: str | Path = VERIF_DIR, now: dt.datetime | None = None) -> Path:
    bundle = build_bundle(site_dir, verif_dir=verif_dir, now=now)
    dest = Path(site_dir) / "energy_main" / "latest.json"
    _atomic_write_json(dest, bundle, compact=True)
    n_rows = len((bundle.get("reports", {}).get(bundle["today_ymd"], {}) or {}).get("rows", []))
    print(f"[energy-main] 발행 번들 생성: {dest} (금일 {n_rows}일, 특보 {len(bundle['warnings']['items'])}건)")
    return dest


def collect(verif_dir: str | Path = VERIF_DIR, now: dt.datetime | None = None) -> None:
    vp = Path(verif_dir)
    collect_seoul_normals(vp)
    n_wind = collect_wind_clusters(vp, now=now)
    print(f"[energy-main] 보조 수집 완료 (풍력 신규 발표 {n_wind}건)")


def main() -> None:
    parser = argparse.ArgumentParser(description="에너지기상 메인(V2) 수집 및 정적 번들 생성")
    parser.add_argument("--collect", action="store_true", help="풍력 9대 단지권 단기예보 및 서울 평년 보조 수집")
    parser.add_argument("--export", action="store_true", help="site_dir/energy_main/latest.json 번들 내보내기")
    parser.add_argument("--site-dir", default=os.path.join(BASE_DIR, "site_build"))
    parser.add_argument("--verif-dir", default=VERIF_DIR)
    args = parser.parse_args()

    if args.collect:
        collect(args.verif_dir)
    if args.export or not args.collect:
        export(args.site_dir, args.verif_dir)


if __name__ == "__main__":
    main()
