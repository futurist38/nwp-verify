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
            if not isinstance(doc, dict) or not re.fullmatch(r"[0-9]{10}", str(doc.get("run"))):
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


def _pv_clear_sky_poa_eff(
    day: dt.date,
    hour: int,
    lat_deg: float,
    lon_deg: float,
    t2m: float,
    tilt_deg: float = 18.0,
) -> tuple[float, float]:
    """Return (ghi_clear, poa_clear_eff) in W/m2 for a south-facing tilted panel."""
    doy = day.timetuple().tm_yday
    lat = math.radians(lat_deg)
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    b = 2 * math.pi * (doy - 81) / 364
    eot = 0.1645 * math.sin(2 * b) - 0.1255 * math.cos(b) - 0.025 * math.sin(b)
    solar_hr = (hour - 0.5) + (lon_deg - 135.0) / 15.0 + eot
    ha = math.radians(15.0 * (solar_hr - 12.0))
    cos_z = math.sin(lat) * math.sin(decl) + math.cos(lat) * math.cos(decl) * math.cos(ha)
    if cos_z <= 0.06:
        return 0.0, 0.0
    ghi_clr = 1098.0 * cos_z * math.exp(-0.059 / cos_z)
    tilt = math.radians(tilt_deg)
    lat_t = lat - tilt
    cos_aoi = max(0.0, math.sin(lat_t) * math.sin(decl) + math.cos(lat_t) * math.cos(decl) * math.cos(ha))
    rb = min(2.0, cos_aoi / max(0.15, cos_z))
    dhi_clr = ghi_clr * 0.18
    poa_clr = (ghi_clr - dhi_clr) * rb + dhi_clr * (1.0 + math.cos(tilt)) / 2.0 + ghi_clr * 0.20 * (1.0 - math.cos(tilt)) / 2.0
    t_cell = t2m + 0.028 * poa_clr
    return ghi_clr, max(0.0, poa_clr * (1.0 - 0.0038 * (t_cell - 25.0)))


def _pv_load_latest_kma_sky(verif_p: Path, today: dt.date, target_cities: set[str]) -> tuple[str | None, dict[tuple[str, str, int], tuple[float, float, float]]]:
    """Load latest KMA short-term hourly TMP, SKY & POP for D+0..D+3 from verification/kmafcst."""
    kdir = verif_p / "kmafcst"
    if not kdir.is_dir():
        return None, {}
    best_issue = ""
    best_doc: dict | None = None
    for offset in (0, -1, -2):
        ymd = (today + dt.timedelta(days=offset)).strftime("%Y%m%d")
        p = kdir / f"{ymd}.json"
        if not p.is_file():
            continue
        doc = _read_json(p)
        if not isinstance(doc, dict) or not doc:
            continue
        for iss_k in sorted(doc.keys(), reverse=True):
            if iss_k > best_issue and isinstance(doc.get(iss_k), dict):
                best_issue = iss_k
                best_doc = doc[iss_k]
                break
        if best_doc:
            break
    if not best_doc:
        return None, {}
    out: dict[tuple[str, str, int], tuple[float, float, float]] = {}
    for city in target_cities:
        tmp_m = best_doc.get(city) or {}
        sky_m = best_doc.get(f"{city}#SKY") or {}
        pop_m = best_doc.get(f"{city}#POP") or {}
        if not isinstance(sky_m, dict):
            continue
        for ymdh, sv in sky_m.items():
            if not isinstance(ymdh, str) or len(ymdh) != 10:
                continue
            iso = f"{ymdh[:4]}-{ymdh[4:6]}-{ymdh[6:8]}"
            try:
                hh = int(ymdh[8:10])
                if 7 <= hh <= 19:
                    tv = tmp_m.get(ymdh) if isinstance(tmp_m, dict) else None
                    t_val = float(tv) if tv is not None else math.nan
                    out[(city, iso, hh)] = (t_val, (float(sv) - 1.0) / 3.0, float(pop_m.get(ymdh, 0.0) or 0.0) / 100.0)
            except (TypeError, ValueError):
                continue
    iss_label = f"{best_issue[4:6]}/{best_issue[6:8]} {best_issue[8:10]}KST" if len(best_issue) == 10 else None
    return iss_label, out


def _pv_interp_opt(a: float, b: float, f: float) -> float:
    fa, fb = math.isfinite(a), math.isfinite(b)
    if fa and fb:
        return a * (1.0 - f) + b * f
    return a if fa else (b if fb else math.nan)


_PV_CITY_LON: dict[str, float] = {
    "서울": 126.97, "인천": 126.70, "수원": 127.01, "원주": 127.95,
    "대전": 127.38, "전주": 127.15, "광주": 126.85, "대구": 128.60,
    "부산": 129.07, "제주": 126.53,
}


def _pv_solar_sin_alt_1h(day: dt.date, hour: int, lat_deg: float) -> float:
    doy = day.timetuple().tm_yday
    decl = math.radians(23.44 * math.sin(2.0 * math.pi * (284 + doy) / 365.0))
    ha = math.radians(15.0 * ((hour - 0.5) - 12.5))
    lat_r = math.radians(lat_deg)
    return max(0.28, math.sin(lat_r) * math.sin(decl) + math.cos(lat_r) * math.cos(decl) * math.cos(ha))


def build_pv_forecast(
    verif_p: Path,
    today: dt.date,
    model_path: Path | None = None,
) -> dict | None:
    """Build D+0~D+3 24h direct Capacity-Factor (CF %) & MW forecast for PPABTM / Total / Market."""
    mp = Path(model_path) if model_path is not None else (Path(BASE_DIR) / "models" / "pv_forecast.json")
    model = _read_json(mp)
    if not isinstance(model, dict) or not isinstance(model.get("target_models"), dict):
        return None
    target_models: dict[str, dict] = model["target_models"]
    city_geo: dict[str, dict] = model.get("city_geo") or {}
    target_cities = set(city_geo.keys())
    if not target_cities:
        return None
    day_list = [today + dt.timedelta(days=offset) for offset in range(4)]
    days = set(day_list)
    months = {(today - dt.timedelta(days=7)).strftime("%Y-%m"), *(d.strftime("%Y-%m") for d in days)}
    kma_issue, kma_sky = _pv_load_latest_kma_sky(verif_p, today, target_cities)

    latest_runs: dict[str, dt.datetime] = {}
    samples: dict[str, dict[tuple[str, str, int], tuple[float, float, float, float, float]]] = {}
    fcst_dir = verif_p / "forecast"
    if fcst_dir.is_dir():
        for path in sorted(fcst_dir.glob("*.csv")):
            if re.fullmatch(r"[0-9]{4}-[0-9]{2}", path.stem) and path.stem not in months:
                continue
            try:
                with path.open(encoding="utf-8-sig", newline="") as stream:
                    for row in csv.DictReader(stream):
                        m = (row.get("model") or "").strip().upper()
                        if m not in ("ECMWF", "GFS", "KIM"):
                            continue
                        city = (row.get("city") or "").strip()
                        if city not in target_cities:
                            continue
                        win = (row.get("win_h") or "").strip()
                        if win not in ("3", "3.0"):
                            continue
                        try:
                            valid = _forecast_time(row.get("valid_kst") or row.get("valid"), KST)
                            run = _forecast_time(row.get("run_utc"), dt.timezone.utc)
                        except (ValueError, OverflowError):
                            continue
                        if valid.date() not in days or valid.hour not in (9, 12, 15, 18, 21) or valid.minute != 0:
                            continue
                        if m in latest_runs and run < latest_runs[m]:
                            continue
                        if latest_runs.get(m) != run:
                            latest_runs[m] = run
                            samples[m] = {}
                        dswrf = finite_num(row.get("dswrf_avg_Wm2"), 0.0, 2000.0)
                        if dswrf is None:
                            continue
                        t2m = finite_num(row.get("t2m_C"), -60.0, 60.0)
                        lcc = finite_num(row.get("lcc_pct"), 0.0, 100.0)
                        mcc = finite_num(row.get("mcc_pct"), 0.0, 100.0)
                        hcc = finite_num(row.get("hcc_pct"), 0.0, 100.0)
                        samples[m][(city, valid.date().isoformat(), valid.hour)] = (
                            dswrf,
                            t2m if t2m is not None else 20.0,
                            lcc if lcc is not None else math.nan,
                            mcc if mcc is not None else math.nan,
                            hcc if hcc is not None else math.nan,
                        )
            except (OSError, UnicodeError, csv.Error):
                continue

    def _interp_city_day(city: str, day_obj: dt.date, lat_c: float, lon_c: float) -> dict[tuple[str, int], tuple[float, float, float, float, float]]:
        iso = day_obj.isoformat()
        out: dict[tuple[str, int], tuple[float, float, float, float, float]] = {}
        for m in ("ECMWF", "GFS", "KIM"):
            pts = []
            for end_h in (9, 12, 15, 18, 21):
                row = samples.get(m, {}).get((city, iso, end_h))
                if row is None:
                    continue
                ext3 = extraterrestrial_irradiance(day_obj, lat_c, lon_c, end_h - 3, end_h)
                if ext3 > 20.0:
                    kt = min(1.05, max(0.0, row[0] / ext3))
                    pts.append((end_h - 1.5, kt, row[1], row[2], row[3], row[4]))
            if len(pts) < 2:
                continue
            for h in range(7, 20):
                ext1 = extraterrestrial_irradiance(day_obj, lat_c, lon_c, h - 1, h)
                if ext1 <= 0.0:
                    out[(m, h)] = (0.0, pts[0][2], math.nan, math.nan, math.nan)
                    continue
                x = h - 0.5
                if x <= pts[0][0]:
                    _, kt, t2, lc, mc, hc = pts[0]
                elif x >= pts[-1][0]:
                    _, kt, t2, lc, mc, hc = pts[-1]
                else:
                    kt = t2 = lc = mc = hc = 0.0
                    for i in range(len(pts) - 1):
                        if pts[i][0] <= x <= pts[i + 1][0]:
                            f = (x - pts[i][0]) / (pts[i + 1][0] - pts[i][0])
                            kt = pts[i][1] * (1.0 - f) + pts[i + 1][1] * f
                            t2 = pts[i][2] * (1.0 - f) + pts[i + 1][2] * f
                            lc = _pv_interp_opt(pts[i][3], pts[i + 1][3], f)
                            mc = _pv_interp_opt(pts[i][4], pts[i + 1][4], f)
                            hc = _pv_interp_opt(pts[i][5], pts[i + 1][5], f)
                            break
                out[(m, h)] = (kt * ext1, t2, lc, mc, hc)
        return out

    hourly: list[dict] = []
    for day_obj in day_list:
        iso = day_obj.isoformat()
        city_hn = {}
        cov_share = 0.0
        for c, cg in city_geo.items():
            hn = _interp_city_day(c, day_obj, float(cg["lat"]), float(cg["lon"]))
            if hn:
                city_hn[c] = hn
                cov_share += float(cg.get("share") or 0.0)
        if cov_share < 0.70:
            continue

        for h in range(1, 25):
            targets_out: dict[str, dict] = {}
            reg_irr: dict[str, int] = {}
            if 7 <= h <= 19:
                w_sum = 0.0
                e_s = g_s = k_s = t_s = l_s = m_s = hc_s = sa_s = ext_s = 0.0
                ks_s = kp_s = kw = 0.0
                belt: dict[str, list[tuple[float, float]]] = {}
                for c, hn in city_hn.items():
                    cg = city_geo[c]
                    sh = float(cg.get("share") or 0.0)
                    e_row = hn.get(("ECMWF", h))
                    g_row = hn.get(("GFS", h))
                    k_row = hn.get(("KIM", h))
                    avail = [r for r in (e_row, g_row, k_row) if r is not None]
                    if not avail:
                        continue
                    avg_d = sum(r[0] for r in avail) / len(avail)
                    e_v = e_row[0] if e_row is not None else avg_d
                    g_v = g_row[0] if g_row is not None else avg_d
                    k_v = k_row[0] if k_row is not None else avg_d
                    ens_c = (e_v + g_v + k_v) / 3.0
                    t_vals = [r[1] for r in avail]
                    if (c, iso, h) in kma_sky:
                        ktmp_c, ks_c, kp_c = kma_sky[(c, iso, h)]
                        if math.isfinite(ktmp_c):
                            t_vals.append(ktmp_c)
                        ks_s += sh * ks_c
                        kp_s += sh * kp_c
                        kw += sh
                    t2m_c = sum(t_vals) / len(t_vals)
                    sa_c = _pv_solar_sin_alt_1h(day_obj, h, float(cg["lat"]))
                    ext1_c = extraterrestrial_irradiance(day_obj, float(cg["lat"]), float(cg["lon"]), h - 1, h)
                    w_sum += sh
                    e_s += sh * e_v
                    g_s += sh * g_v
                    k_s += sh * k_v
                    t_s += sh * t2m_c
                    sa_s += sh * sa_c
                    ext_s += sh * ext1_c
                    lccs = [r[2] for r in avail if math.isfinite(r[2])]
                    mccs = [r[3] for r in avail if math.isfinite(r[3])]
                    hccs = [r[4] for r in avail if math.isfinite(r[4])]
                    l_s += sh * ((sum(lccs) / len(lccs) if lccs else 0.0) / 100.0)
                    m_s += sh * ((sum(mccs) / len(mccs) if mccs else 0.0) / 100.0)
                    hc_s += sh * ((sum(hccs) / len(hccs) if hccs else 0.0) / 100.0)
                    if c in ("광주", "전주"):
                        belt.setdefault("honam", []).append((sh, ens_c))
                    elif c == "대전":
                        belt.setdefault("cc", []).append((sh, ens_c))
                    elif c in ("대구", "부산"):
                        belt.setdefault("yn", []).append((sh, ens_c))
                    if ens_c >= 5.0:
                        reg_irr[cg.get("label") or c] = round_half_up_0(ens_c) or 0

                if w_sum >= 0.70:
                    e_v, g_v, k_v = e_s / w_sum, g_s / w_sum, k_s / w_sum
                    ens = (e_v + g_v + k_v) / 3.0
                    if ens >= 5.0:
                        t2m = t_s / w_sum
                        sa = sa_s / w_sum
                        ext_v = max(20.0, ext_s / w_sum)
                        lcc, mcc, hcc = l_s / w_sum, m_s / w_sum, hc_s / w_sum
                        has_k = 1.0 if kw >= 0.4 else 0.0
                        ks = (ks_s / kw) if kw > 0 else 0.0
                        kp = (kp_s / kw) if kw > 0 else 0.0
                        ha_sin = math.sin(math.radians(15.0 * ((h - 0.5) - 12.5)))

                        def _bv(name: str) -> float:
                            pts = belt.get(name)
                            if not pts:
                                return ens
                            sw = sum(w for w, _ in pts)
                            return sum(w * v for w, v in pts) / sw if sw > 0 else ens

                        bh, bc, by = (_bv("honam") - ens) / 1000.0, (_bv("cc") - ens) / 1000.0, (_bv("yn") - ens) / 1000.0
                        e1, g1, k1, en1 = e_v / 1000.0, g_v / 1000.0, k_v / 1000.0, ens / 1000.0
                        lo1, hi1 = min(e1, g1, k1), max(e1, g1, k1)

                        for tgt, tm in target_models.items():
                            w = tm.get("weights") or []
                            cap = float(tm.get("capacity_mw") or 1.0)

                            def _eval_cf(ev: float, gv: float, kv: float) -> float:
                                em = (ev + gv + kv) / 3.0
                                kt_c = min(1.0, max(0.0, (em * 1000.0) / (ext_v * 0.78)))
                                cb = em * (kt_c ** 2) * max(0.0, 1.0 / sa - 1.0) * 0.5
                                f = [
                                    ev, gv, kv,
                                    em * (t2m - 20.0) / 30.0,
                                    em / sa * 0.25,
                                    bh, bc, by,
                                    em * lcc, em * mcc, em * hcc,
                                    em * ha_sin,
                                    em * ks * has_k, em * kp * has_k,
                                    cb,
                                ]
                                return max(0.0, min(1.0, sum(a * b for a, b in zip(w, f))))

                            cf = _eval_cf(e1, g1, k1)
                            cf_lo = min(cf, _eval_cf(lo1, lo1, lo1))
                            cf_hi = max(cf, _eval_cf(hi1, hi1, hi1))
                            cf_m3 = max(0.0, min(1.0, float(tm.get("mean3_slope") or 0.0) * en1))
                            targets_out[tgt] = {
                                "cf_pct": round_half_up_1(cf * 100.0) or 0.0,
                                "lo_cf_pct": round_half_up_1(cf_lo * 100.0) or 0.0,
                                "hi_cf_pct": round_half_up_1(cf_hi * 100.0) or 0.0,
                                "m3_cf_pct": round_half_up_1(cf_m3 * 100.0) or 0.0,
                                "mw": round_half_up_0(cf * cap) or 0,
                            }

            if not targets_out:
                for tgt in target_models:
                    targets_out[tgt] = {"cf_pct": 0.0, "lo_cf_pct": 0.0, "hi_cf_pct": 0.0, "m3_cf_pct": 0.0, "mw": 0}
            pp = targets_out.get("ppabtm") or next(iter(targets_out.values()))
            pp_cap = float((target_models.get("ppabtm") or {}).get("capacity_mw") or 26000.0)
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
                "regions_wm2": reg_irr,
            })

    return {
        "model_version": model.get("version", 5),
        "architecture": model.get("architecture", "direct_cf_1h_kpx_ppabtm"),
        "resolution": model.get("resolution", "1h"),
        "horizon_days": 4,
        "capacities_mw": model.get("capacities_mw") or {"ppabtm": 26000.0, "total": 36500.0, "market": 10500.0},
        "peaks": model.get("peaks") or {},
        "peak_mw": model.get("peak_mw"),
        "runs": {m: run_dt.strftime("%m/%d %HUTC") for m, run_dt in sorted(latest_runs.items())},
        "kma_issue": kma_issue,
        "hourly": hourly,
        "backtest": {
            "data_range": model.get("data_range"),
            "eval_range": model.get("eval_range"),
            "eval_slots": model.get("eval_slots"),
            "benchmarks": model.get("benchmarks"),
            "benchmarks_by_target": model.get("benchmarks_by_target"),
            "monthly": model.get("monthly"),
            "daily_eval_series": model.get("daily_eval_series"),
        },
    }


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
        "pv_forecast": build_pv_forecast(verif_p, today),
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
