# -*- coding: utf-8 -*-
"""
ECMWF 앙상블(ENS, 50멤버) 2m 기온·3시간 평균 일사 — 도시별 스프레드 요약 수신.

실측 확정 (2026-09-06, 0p25 enfo 인덱스 대조):
  · 오픈데이터 ENS 에는 평균(em)·표준편차(es) 산출물이 **없다** — pf 50멤버만 있다
    (Client.latest() 는 통과하지만 retrieve 가 'Cannot find index entries' 로 실패).
  · 2t 한 스텝 = 50멤버 × 0.66MB ≈ 33MB. 전 스텝을 받으면 런당 1.6GB → 러너에 과함.
    → 수요예측이 보는 시각만 받는다: D+1–D+6 의 06 KST(일최저 무렵)·15 KST(일최고 무렵)
      = 12스텝 ≈ 400MB. 격자는 버리고 도시별 최근접 격자점 통계(평균·표준편차·10/50/90%)
      만 JSON 으로 남긴다(5KB).
  · ssrd 는 D+1–D+4 06–21 KST 누적값을 멤버별로 차분해 3시간 평균 W/m² 로 저장한다.
  · 바이트 범위 요청이라 필요한 메시지만 내려온다. 미러(azure/aws)로 본 서버 부담 회피.

산출: verification/ens/{runYYYYMMDDHH}.json
      {run, param, n_members, national, cities:{city:{valid_kst:[...], step:[...], mean:[], sd:[], p10:[], p50:[], p90:[], min:[], max:[]}}}
      verification/ens/ssrd_{runYYYYMMDDHH}.json (param=ssrd_Wm2, win_h=3, national 제외)
사용: python fetch_ens.py [--param 2t|ssrd|both] [--source azure|aws|ecmwf] [--time 0|12]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

import sslfix  # noqa: F401
from config import CITIES, DATA_DIR, VERIF_DIR, KST_OFFSET_H

OUT_DIR = os.path.join(VERIF_DIR, "ens")
TARGET_KST_HOURS = (6, 15)      # 일최저·일최고 부근
DAYS = range(1, 7)              # D+1–D+6

MEMBERS = range(1, 51)
SSRD_HOURS = range(6, 22, 3)
SSRD_DAYS = range(1, 5)
SSRD_WINDOW_COUNT = len(SSRD_DAYS) * (len(SSRD_HOURS) - 1)

NATIONAL_WEIGHTS = {
    "서울": 0.4376, "인천": 0.0558, "수원": 0.0448, "원주": 0.0306,
    "대전": 0.0633, "대구": 0.0838, "광주": 0.0647, "부산": 0.2194,
}
STAT_KEYS = ("mean", "sd", "p10", "p50", "p90", "min", "max")
MISSING_STATS = (None,) * len(STAT_KEYS)


def steps_for(run: dt.datetime) -> list[int]:
    """런 시각 기준, D+1–D+6 의 06·15 KST 에 해당하는 리드(h). ENS 는 0–144h 3h 간격."""
    return _steps_for(run, DAYS, TARGET_KST_HOURS)


def steps_for_ssrd(run: dt.datetime) -> list[int]:
    """D+1–D+4 06·09·12·15·18·21 KST. 06시는 첫 차분의 시작점이다."""
    return _steps_for(run, SSRD_DAYS, SSRD_HOURS)


def _steps_for(run, days, hours):
    base_kst = run + dt.timedelta(hours=KST_OFFSET_H)
    day0 = base_kst.replace(hour=0, minute=0)
    out = []
    for d in days:
        for h in hours:
            t = day0 + dt.timedelta(days=d, hours=h)
            step = int((t - base_kst).total_seconds() // 3600)
            if 0 < step <= 144 and step % 3 == 0:
                out.append(step)
    return sorted(set(out))


def _summary_path(out_dir, run, param):
    prefix = "ssrd_" if param == "ssrd" else ""
    return os.path.join(out_dir, f"{prefix}{run}.json")


def _already_saved(path):
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        print(f"[ENS] 이미 수집된 런 스킵: {path}")
        return True
    return False


def fetch(
    source: str,
    run_time: int | None,
    *,
    param: str = "2t",
    skip_existing: bool = False,
    out_dir: str = OUT_DIR,
    workers: int = 12,
) -> str | None:
    from ecmwf.opendata import Client
    c = Client(source=source, model="ifs", resol="0p25")
    req = {"type": "pf", "stream": "enfo", "param": [param], "number": list(MEMBERS)}
    if run_time is not None:
        req["time"] = run_time
    latest = c.latest(**{**req, "step": [6]})
    if skip_existing:
        existing = _summary_path(out_dir, latest.strftime("%Y%m%d%H"), param)
        if _already_saved(existing):
            return None
    steps = steps_for_ssrd(latest) if param == "ssrd" else steps_for(latest)
    req["date"] = latest.strftime("%Y%m%d")
    req["time"] = latest.hour
    req["step"] = steps
    os.makedirs(DATA_DIR, exist_ok=True)
    target = os.path.join(DATA_DIR, f"ens_{param}_{latest:%Y%m%d%H}.grib2")
    print(f"[ENS] {param} 런 {latest:%Y-%m-%d %H}UTC ({source}), 스텝 {steps}")
    if not (os.path.exists(target) and os.path.getsize(target) > 0):
        from ecmwf_parallel import retrieve_parallel
        res = retrieve_parallel(c, req, target, workers=workers, tag="[ENS]")
        if param == "ssrd" and res["fail"]:
            os.remove(target)  # 부분 GRIB이 다음 실행에서 캐시로 재사용되지 않도록 한다.
            raise RuntimeError(f"ssrd 누락 스텝: {res['fail']}")
        if not res["ok"]:
            raise RuntimeError("ENS 스텝을 하나도 받지 못했습니다")
    print(f"[ENS] 수신 완료: {target} ({os.path.getsize(target) / 1e6:.0f} MB)")
    return target


def ssrd_windows(
    accum: dict[int, dict[int, list[float]]], run: dt.datetime
) -> dict[int, list[list[float]]]:
    """step → perturbationNumber → 도시별 누적 J/m² 를 3시간 평균 W/m² 로 변환."""
    windows = {}
    steps = steps_for_ssrd(run)
    member_ids = set(MEMBERS)
    for start, end in zip(steps, steps[1:]):
        if end - start != 3 or start not in accum or end not in accum:
            continue
        prev, curr = accum[start], accum[end]
        if prev.keys() != member_ids or curr.keys() != member_ids:
            raise ValueError(f"ssrd step {start}–{end}: 멤버 1–50 필요")
        windows[end] = [
            [max(0.0, (b - a) / 10800.0) for a, b in zip(prev[n], curr[n], strict=True)]
            for n in MEMBERS
        ]
    return windows


def _city_indices(gid):
    import eccodes
    ni = eccodes.codes_get(gid, "Ni")
    lat0 = eccodes.codes_get(gid, "latitudeOfFirstGridPointInDegrees")
    lon0 = eccodes.codes_get(gid, "longitudeOfFirstGridPointInDegrees")
    dlat = eccodes.codes_get(gid, "jDirectionIncrementInDegrees")
    dlon = eccodes.codes_get(gid, "iDirectionIncrementInDegrees")
    scan_neg = eccodes.codes_get(gid, "jScansPositively") == 0
    idx = []
    for _n, lat, lon, _rep in CITIES:
        j = int(round((lat0 - lat) / dlat)) if scan_neg else int(round((lat - lat0) / dlat))
        i = int(round(((lon - lon0) % 360) / dlon)) % ni
        idx.append(j * ni + i)
    return idx


def _members_path(out_dir: str, run_tag: str, param: str) -> str:
    return os.path.join(out_dir, f"members_{param}_{run_tag}.json")


def _read_grib_members(grib_path: str, param: str = "both") -> tuple[str, dt.datetime, dict[int, list]]:
    """ENS GRIB에서 멤버번호(perturbationNumber) 순으로 정렬된 도시별 원값 추출."""
    import eccodes

    run = None
    idx = None
    accum: dict[int, dict[int, list[float]]] = {}
    t2m_by_num: dict[int, dict[int, list[float]]] = {}
    with open(grib_path, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            try:
                name = eccodes.codes_get(gid, "shortName")
                if param == "both":  # --grib 단일 파일은 첫 메시지로 판별
                    param = name
                if param not in ("2t", "ssrd") or name != param:
                    raise ValueError(f"GRIB 변수 불일치: {name} (요청 {param})")
                if run is None:
                    d = str(eccodes.codes_get(gid, "dataDate"))
                    t = int(eccodes.codes_get(gid, "dataTime")) // 100
                    run = dt.datetime.strptime(d, "%Y%m%d") + dt.timedelta(hours=t)
                    idx = _city_indices(gid)
                step = int(eccodes.codes_get(gid, "endStep"))
                if param == "ssrd":
                    n = int(eccodes.codes_get(gid, "perturbationNumber"))
                    values = eccodes.codes_get_double_elements(gid, "values", idx)
                    if not all(map(math.isfinite, values)):
                        raise ValueError(f"ssrd step {step}, member {n}: 비정상 누적값")
                    accum.setdefault(step, {})[n] = values
                else:
                    try:
                        n = int(eccodes.codes_get(gid, "perturbationNumber"))
                    except Exception:
                        n = len(t2m_by_num.get(step, {})) + 1
                    v = eccodes.codes_get_values(gid)[idx] - 273.15
                    t2m_by_num.setdefault(step, {})[n] = v
            finally:
                eccodes.codes_release(gid)
    if run is None:
        raise ValueError("빈 ENS GRIB")
    if param == "ssrd":
        vals = ssrd_windows(accum, run)
        if not vals:
            raise ValueError("ssrd 3시간 차분 불가")
    else:
        vals = {step: [by_n[n] for n in sorted(by_n)] for step, by_n in t2m_by_num.items()}
    return param, run, vals


def build_members_doc(
    vals_by_step: dict[int, list], run: dt.datetime, city_names: list[str], *, param: str = "2t",
) -> dict:
    """도시별 50멤버 원배열 경량 JSON 생성 (향후 시나리오 분기·검증용)."""
    steps = sorted(vals_by_step)
    valid_kst = [
        (run + dt.timedelta(hours=s + KST_OFFSET_H)).strftime("%Y%m%d%H") for s in steps
    ]
    n_members = min((len(vals_by_step[s]) for s in steps), default=0)
    cities: dict[str, list[list[float]]] = {}
    for ci, name in enumerate(city_names):
        cities[name] = [
            [round(float(m[ci]), 1) for m in vals_by_step[s]]
            for s in steps
        ]
    return {
        "run": run.strftime("%Y%m%d%H"),
        "param": "ssrd_Wm2" if param == "ssrd" else "2t",
        "n_members": n_members,
        "step": steps,
        "valid_kst": valid_kst,
        "cities": cities,
    }


def summarize(grib_path: str, param: str = "both") -> dict:
    param, run, vals = _read_grib_members(grib_path, param)
    return summarize_members_by_step(vals, run, [name for name, *_ in CITIES], param=param)


def _member_stats(members: np.ndarray) -> tuple:
    import numpy as np
    percentiles = np.percentile(members, (10, 50, 90), method="linear")
    return (
        round(float(members.mean()), 1),
        round(float(members.std(ddof=0)), 2),
        *(round(float(p), 1) for p in percentiles),
        round(float(members.min()), 1),
        round(float(members.max()), 1),
    )


def summarize_members_by_step(
    vals_by_step: dict[int, list[np.ndarray]], run: dt.datetime, city_names: list[str],
    *, param: str = "2t",
) -> dict:
    """Summarize aligned member arrays in Celsius or W/m², with run in UTC."""
    import numpy as np
    steps = sorted(vals_by_step)
    valid_kst = [
        (run + dt.timedelta(hours=s + KST_OFFSET_H)).strftime("%Y%m%d%H") for s in steps
    ]

    def series():
        return {"step": steps, "valid_kst": valid_kst, **{key: [] for key in STAT_KEYS}}

    cities = {name: series() for name in city_names}
    national = series()
    indices = {name: i for i, name in enumerate(city_names)}
    national_indices = [indices[name] for name in NATIONAL_WEIGHTS if name in indices]
    weights = np.array(list(NATIONAL_WEIGHTS.values()))
    n_members = None
    for step in steps:
        members = np.asarray(vals_by_step[step])
        step_n = len(members)
        n_members = step_n if n_members is None else min(n_members, step_n)
        for name, city in cities.items():
            stats = _member_stats(members[:, indices[name]]) if step_n else MISSING_STATS
            for key, value in zip(STAT_KEYS, stats):
                city[key].append(value)

        if param == "ssrd":
            continue
        stats = MISSING_STATS
        if step_n == 50 and len(national_indices) == len(weights):
            weighted_cities = members[:, national_indices]
            if np.isfinite(weighted_cities).all():
                stats = _member_stats(weighted_cities @ weights)
        for key, value in zip(STAT_KEYS, stats):
            national[key].append(value)

    if param == "ssrd":
        return {
            "run": run.strftime("%Y%m%d%H"), "param": "ssrd_Wm2", "win_h": 3,
            "n_members": n_members, "cities": cities,
        }
    return {
        "run": run.strftime("%Y%m%d%H"), "param": "2t", "n_members": n_members,
        "cities": cities, "national": national,
    }


def _collect(args, param):
    path = args.grib or fetch(
        args.source, args.time, param=param, skip_existing=args.skip_existing,
        out_dir=OUT_DIR, workers=args.workers,
    )
    if path is None:
        return
    members_doc = None
    try:
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            try:
                p_name, run_dt, vals = _read_grib_members(path, param)
                city_names = [name for name, *_ in CITIES]
                summ = summarize_members_by_step(vals, run_dt, city_names, param=p_name)
                members_doc = build_members_doc(vals, run_dt, city_names, param=p_name)
            except Exception:
                summ = summarize(path, param)
        else:
            summ = summarize(path, param)
        count = len(next(iter(summ["cities"].values()))["step"])
        if param == "ssrd" and not args.grib and count != SSRD_WINDOW_COUNT:
            raise ValueError("ssrd 3시간 구간 누락")
    except Exception:
        # 수신 성공으로 표시돼도 인덱스에 일부 멤버가 빠질 수 있다. 다음 실행에서 다시 받는다.
        if param == "ssrd" and not args.grib and os.path.isfile(path):
            os.remove(path)
        raise
    os.makedirs(OUT_DIR, exist_ok=True)
    param = "ssrd" if summ["param"] == "ssrd_Wm2" else "2t"
    out = _summary_path(OUT_DIR, summ["run"], param)
    if args.grib and args.skip_existing and _already_saved(out):
        return
    with open(out + ".tmp", "w", encoding="utf-8") as f:
        json.dump(summ, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(out + ".tmp", out)
    if members_doc is not None:
        m_out = _members_path(OUT_DIR, summ["run"], param)
        with open(m_out + ".tmp", "w", encoding="utf-8") as f:
            json.dump(members_doc, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(m_out + ".tmp", m_out)
    print(f"[ENS] 요약 저장: {out} (멤버 {summ['n_members']}, 스텝 {count})")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--param", default="both", choices=["2t", "ssrd", "both"])
    p.add_argument("--source", default="aws", choices=["aws", "ecmwf", "azure"])
    p.add_argument("--time", type=int, default=None, choices=[0, 12])
    p.add_argument("--workers", type=int, default=12, help="스텝 병렬 수신 수")
    p.add_argument("--grib", default=None, help="이미 받은 GRIB 요약만")
    p.add_argument("--skip-existing", action="store_true", help="최신 런 요약 JSON이 이미 있으면 다운로드 생략")
    args = p.parse_args()
    params = ("2t", "ssrd") if args.param == "both" and not args.grib else (args.param,)
    failed = False
    for param in params:
        try:
            _collect(args, param)
        except Exception as exc:
            if param == "ssrd" and args.param == "both":
                print(f"::warning::[ENS] ssrd 실패: {exc}", file=sys.stderr)
            else:
                print(f"[ENS] {param} 실패: {exc}", file=sys.stderr)
                failed = True
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
