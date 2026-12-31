# -*- coding: utf-8 -*-
"""
전력수요예측 판단 보조용 ECMWF/GFS 모델 표출 파이프라인 — 공통 설정 (개인 연구 프로젝트)
"""

# ── 표출 영역 (한반도) ─────────────────────────────────────
# GRIB 서브셋 및 지도 범위
LON_MIN, LON_MAX = 120.0, 135.0
LAT_MIN, LAT_MAX = 31.0, 44.0

# 2026-10-16: 200 hPa is retired from collection/publication; retain all drawing
# definitions so clearing this set restores support without rebuilding the renderer.
SUPPORTED_UPPER_LEVELS = (925, 850, 700, 500, 300, 200)
DISABLED_UPPER_LEVELS = frozenset({200})
ACTIVE_UPPER_LEVELS = tuple(level for level in SUPPORTED_UPPER_LEVELS
                            if level not in DISABLED_UPPER_LEVELS)

# ── 지점 목록 ─────────────────────────────────────────────
# (이름, 위도, 경도, 대표지점 여부)
# 대표지점 5개: 브리핑 5-2 기온→총수요 판단용
# 화면·기상청 수집·내보내기는 이 12개 도시와 순서를 공유한다.
DISPLAY_CITIES = ("서울", "인천", "수원", "원주", "강릉", "대전", "청주", "전주",
                  "광주", "대구", "부산", "제주")
CITIES = [
    ("서울", 37.571, 126.966, True),
    ("인천", 37.478, 126.625, False),
    ("수원", 37.25746, 126.983, False),  # ASOS 119
    ("원주", 37.33749, 127.94659, False),  # ASOS 114
    ("강릉", 37.751, 128.891, False),
    ("대전", 36.372, 127.372, True),
    ("청주", 36.63924, 127.44066, False),  # ASOS 131 (서청주 181 아님)
    ("전주", 35.84092, 127.11718, False),  # ASOS 146
    ("광주", 35.173, 126.891, True),
    ("대구", 35.878, 128.653, True),
    ("부산", 35.105, 129.032, True),
    ("제주", 33.514, 126.530, False),
    ("나주", 35.026, 126.717, False),  # 기존 모델 전용 추출 유지 (12도시 화면 대상 아님)
]

# ── 예측 시간 설정 ─────────────────────────────────────────
# ECMWF 오픈데이터: 0~144h는 3h 간격, 150~240h는 6h 간격
ECMWF_STEPS = list(range(0, 145, 3)) + list(range(150, 241, 6))
# ── 스텝 규칙 (2026-09-08 사용자 확정): **5일(120h)까지 3h, 그 뒤는 12h — 유효시각이 00·12UTC 가 되게** ──
#   00/12z 런은 132,144,…  06/18z 런은 126,138,… 처럼 런 시각에 맞춰 어긋나게 잡는다.
def model_steps(run_hour: int, dense_end: int = 120, far_end: int = 240, far_every: int = 12) -> list[int]:
    dense = list(range(0, dense_end + 1, 3))
    far = [s for s in range(dense_end + 1, far_end + 1) if (run_hour + s) % far_every == 0]
    return dense + far

# GFS: 본 파일(기온·운량·강수·일사) 240h(10일). 지상장은 fetch_upper 가 384h 까지 따로.
GFS_FAR_END = 240
# KIM(k512): 3h 간격 288h 제공, 스텝당 원본 84MB. 3h 120h + 12h 288h(12일) = 55스텝 ≈ 4.6GB/런 (2026-09-08 확장)
KIM_FAR_END = 288
KIM_STEPS = model_steps(0, 120, KIM_FAR_END)      # 기본(00z). 실제는 fetch_kim 이 런 시각으로 다시 만든다

# 지도 그림 리드타임: 3h→120h, 12h→240h(10일). CSV/미티오그램은 전체 스텝.
MAP_FAR_END = 240
def map_steps(run_hour: int) -> list[int]:
    return model_steps(run_hour, 120, MAP_FAR_END)
MAP_STEPS = map_steps(0)

# KST = UTC + 9
KST_OFFSET_H = 9

# ── 변수 설정 ─────────────────────────────────────────────
# ECMWF 오픈데이터 요청 파라미터
#   2t  : 2m 기온
#   tcc : 전운량 (2025-11-20부터 오픈데이터 제공, 런 제한 있을 수 있음 → 실패 시 자동 제외)
#   lcc/mcc/hcc : 하·중·상층 운량 (2026-12-31 라이브 오픈데이터 확인, 미제공 런은 자동 제외)
ECMWF_PARAMS = ["2t", "tcc", "lcc", "mcc", "hcc", "tp", "ssrd"]
#   tp   : 총강수(누적 m → 스텝 차분해 3h 강수 mm)      — 2026-09-06 추가(강수 띠)
#   ssrd : 하향단파복사 누적(J/m²) → 차분/시간 = 구간평균 W/m² — 2026-09-06 추가(일사)

# GFS NOMADS grib filter 변수/레벨
# 실측 확정(2026-08-14, gfs.t18z idx 대조): 층별 운량 변수명은 TCDC가 아니라
# LCDC/MCDC/HCDC. TCDC(entire atmosphere)·층별은 instant와 avg 두 계열이 오고,
# DSWRF는 avg(구간 평균)만 존재한다.
GFS_VARS = ["TMP", "TCDC", "LCDC", "MCDC", "HCDC", "DSWRF", "APCP"]   # APCP: 2026-09-06 추가(강수 띠)
GFS_LEVELS = [
    "2_m_above_ground",     # TMP
    "entire_atmosphere",    # TCDC 전운량
    "low_cloud_layer",      # LCDC 하층운
    "middle_cloud_layer",   # MCDC 중층운
    "high_cloud_layer",     # HCDC 상층운
    "surface",              # DSWRF 하향단파복사
]

# ── 오답노트(예측 vs 실황) 설정 ────────────────────────────
# 도시 → ASOS 지점번호. 2026-08-14 API허브 stn_inf(inf=SFC) 실측 확정.
# 나주는 ASOS 지점이 없어 실황 검증 제외(None) — 추정 대체 금지.
CITY_OBS_STN = {
    "서울": 108, "인천": 112, "수원": 119, "원주": 114, "강릉": 105,
    "대전": 133, "청주": 131, "전주": 146, "광주": 156, "대구": 143,
    "부산": 159, "제주": 184, "나주": None,
}

# 사례 파일 자동 생성 임계값 (일 단위 집계 기준)
CASE_THRESHOLDS = {
    "t2m_abs_me": 3.0,    # 기온 |ME| > 3.0 ℃
    "tcc_abs_err": 40.0,  # 운량 |오차| > 40 %p
}

# 리드타임 버킷 (ME/MAE 집계용, 시간)
LEAD_BUCKETS = [(0, 24), (24, 48), (48, 72), (72, 120), (120, 240)]

# 모델 발산 플래그 임계 (일일 요약 메일용) — 발산은 중재하지 않고 그대로 표시
DIVERGENCE_THRESHOLDS = {
    "t2m": 2.0,   # |T_EC - T_GFS| ≥ 2.0 ℃
    "tcc": 30.0,  # |C_EC - C_GFS| ≥ 30 %p
}

# 영향 번역 계수 — 발산 "폭"을 실무 단위(GW)로 환산하는 어림값.
# 단일값 추천이 아니라 리스크 폭의 단위 번역이다 (판단은 사람 소유).
# 출처: 공개 「일일 전력수급 동향」 보고서 역산 (수급요인분해 프로젝트, 2026-08).
IMPACT_COEF = {
    "pv_gw_per_util_pct": 0.283,     # 태양광 이용률 1%p ≈ 0.283GW (설비 28.3GW 기준, 공개 보고서 일치)
    "util_pct_per_cloud_pct": 0.6,   # 운량 1%p → 이용률 약 0.6%p (개인 어림값 — 검증 누적 후 조정)
    "demand_gw_per_degC": 1.47,      # 최고기온 1℃ ≈ 1.47GW (공개 보고서 역산 중앙값, 여름 냉방)
}
IMPACT_SOLAR_HOURS = [9, 12, 15]     # 태양광 창 (표 시각 기준)
IMPACT_TEMP_HOURS = [12, 15, 18]     # 냉방 민감 오후

# 정적 웹 아카이브 (③) — 전일 검증·사례·지도 아카이브는 여기서 열람
SITE_URL = "https://kpx-energy-met.github.io/"

# ── 출력 경로 ─────────────────────────────────────────────
import os
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OUT_DIR = os.path.join(BASE_DIR, "output")
VERIF_DIR = os.path.join(BASE_DIR, "verification")
