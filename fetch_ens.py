# -*- coding: utf-8 -*-
"""
ECMWF 앙상블(ENS, 50멤버) 2m 기온 — 도시별 스프레드 요약 수신.

실측 확정 (2026-09-06, 0p25 enfo 인덱스 대조):
  · 오픈데이터 ENS 에는 평균(em)·표준편차(es) 산출물이 **없다** — pf 50멤버만 있다
    (Client.latest() 는 통과하지만 retrieve 가 'Cannot find index entries' 로 실패).
  · 2t 한 스텝 = 50멤버 × 0.66MB ≈ 33MB. 전 스텝을 받으면 런당 1.6GB → 러너에 과함.
    → 수요예측이 보는 시각만 받는다: D+1~D+6 의 06 KST(일최저 무렵)·15 KST(일최고 무렵)
      = 12스텝 ≈ 400MB. 격자는 버리고 11도시 최근접 격자점 통계(평균·표준편차·10/50/90%)
      만 JSON 으로 남긴다(5KB).
  · 바이트 범위 요청이라 필요한 메시지만 내려온다. 미러(azure/aws)로 본 서버 부담 회피.

산출: verification/ens/{runYYYYMMDDHH}.json
      {run, param, n_members, national, cities:{city:{valid_kst:[...], step:[...], mean:[], sd:[], p10:[], p50:[], p90:[], min:[], max:[]}}}
사용: python fetch_ens.py [--source azure|aws|ecmwf] [--time 0|12]
"""
import argparse
import datetime as dt
import json
import os
import sys

import numpy as np

import sslfix  # noqa: F401
from config import CITIES, DATA_DIR, VERIF_DIR, KST_OFFSET_H

OUT_DIR = os.path.join(VERIF_DIR, "ens")
TARGET_KST_HOURS = (6, 15)      # 일최저·일최고 부근
DAYS = range(1, 7)              # D+1 ~ D+6

NATIONAL_WEIGHTS = {
    "서울": 0.4376, "인천": 0.0558, "수원": 0.0448, "원주": 0.0306,
    "대전": 0.0633, "대구": 0.0838, "광주": 0.0647, "부산": 0.2194,
}
STAT_KEYS = ("mean", "sd", "p10", "p50", "p90", "min", "max")
MISSING_STATS = (None,) * len(STAT_KEYS)


def steps_for(run: dt.datetime) -> list[int]:
    """런 시각 기준, D+1~D+6 의 06·15 KST 에 해당하는 리드(h). ENS 는 0~144h 3h 간격."""
    base_kst = run + dt.timedelta(hours=KST_OFFSET_H)
    day0 = base_kst.replace(hour=0, minute=0)
    out = []
    for d in DAYS:
        for h in TARGET_KST_HOURS:
            t = day0 + dt.timedelta(days=d, hours=h)
            step = int((t - base_kst).total_seconds() // 3600)
            if 0 < step <= 144 and step % 3 == 0:
                out.append(step)
    return sorted(set(out))


def fetch(
    source: str,
    run_time: int | None,
    *,
    skip_existing: bool = False,
    out_dir: str = OUT_DIR,
    workers: int = 12,
) -> str | None:
    from ecmwf.opendata import Client
    c = Client(source=source, model="ifs", resol="0p25")
    req = {"type": "pf", "stream": "enfo", "param": ["2t"], "number": list(range(1, 51))}
    if run_time is not None:
        req["time"] = run_time
    latest = c.latest(**{**req, "step": [6]})
    if skip_existing:
        existing = os.path.join(out_dir, f"{latest:%Y%m%d%H}.json")
        if os.path.isfile(existing) and os.path.getsize(existing) > 0:
            print(f"[ENS] 이미 수집된 런 스킵: {existing}")
            return None
    steps = steps_for(latest)
    req["date"] = latest.strftime("%Y%m%d")
    req["time"] = latest.hour
    req["step"] = steps
    os.makedirs(DATA_DIR, exist_ok=True)
    target = os.path.join(DATA_DIR, f"ens_2t_{latest:%Y%m%d%H}.grib2")
    print(f"[ENS] 런 {latest:%Y-%m-%d %H}UTC ({source}), 스텝 {steps}")
    if not (os.path.exists(target) and os.path.getsize(target) > 0):
        from ecmwf_parallel import retrieve_parallel
        res = retrieve_parallel(c, req, target, workers=workers, tag="[ENS]")
        if not res["ok"]:
            raise RuntimeError("ENS 스텝을 하나도 받지 못했습니다")
    print(f"[ENS] 수신 완료: {target} ({os.path.getsize(target) / 1e6:.0f} MB)")
    return target


def summarize(path: str) -> dict:
    import eccodes
    # (step) -> list of member arrays at city points
    vals: dict[int, list[np.ndarray]] = {}
    run = None
    idx = None
    with open(path, "rb") as f:
        while True:
            gid = eccodes.codes_grib_new_from_file(f)
            if gid is None:
                break
            if run is None:
                d = str(eccodes.codes_get(gid, "dataDate")); t = int(eccodes.codes_get(gid, "dataTime")) // 100
                run = dt.datetime.strptime(d, "%Y%m%d") + dt.timedelta(hours=t)
                ni = eccodes.codes_get(gid, "Ni"); nj = eccodes.codes_get(gid, "Nj")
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
                idx = np.array(idx)
            step = int(eccodes.codes_get(gid, "endStep"))
            v = eccodes.codes_get_values(gid)[idx] - 273.15
            vals.setdefault(step, []).append(v)
            eccodes.codes_release(gid)
    return summarize_members_by_step(vals, run, [name for name, *_ in CITIES])


def _member_stats(members: np.ndarray) -> tuple:
    percentiles = np.percentile(members, (10, 50, 90), method="linear")
    return (
        round(float(members.mean()), 1),
        round(float(members.std(ddof=0)), 2),
        *(round(float(p), 1) for p in percentiles),
        round(float(members.min()), 1),
        round(float(members.max()), 1),
    )


def summarize_members_by_step(
    vals_by_step: dict[int, list[np.ndarray]], run: dt.datetime, city_names: list[str]
) -> dict:
    """Summarize aligned member arrays in Celsius, with run in UTC."""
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

        stats = MISSING_STATS
        if step_n == 50 and len(national_indices) == len(weights):
            weighted_cities = members[:, national_indices]
            if np.isfinite(weighted_cities).all():
                stats = _member_stats(weighted_cities @ weights)
        for key, value in zip(STAT_KEYS, stats):
            national[key].append(value)

    return {
        "run": run.strftime("%Y%m%d%H"), "param": "2t", "n_members": n_members,
        "cities": cities, "national": national,
    }


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="aws", choices=["aws", "ecmwf", "azure"])
    p.add_argument("--time", type=int, default=None, choices=[0, 12])
    p.add_argument("--workers", type=int, default=12, help="스텝 병렬 수신 수")
    p.add_argument("--grib", default=None, help="이미 받은 GRIB 요약만")
    p.add_argument("--skip-existing", action="store_true", help="최신 런 요약 JSON이 이미 있으면 다운로드 생략")
    args = p.parse_args()
    try:
        path = args.grib or fetch(args.source, args.time, skip_existing=args.skip_existing, workers=args.workers)
        if path is None:
            return
        summ = summarize(path)
        os.makedirs(OUT_DIR, exist_ok=True)
        out = os.path.join(OUT_DIR, f"{summ['run']}.json")
        with open(out, "w", encoding="utf-8") as f:
            json.dump(summ, f, ensure_ascii=False, separators=(",", ":"))
        print(f"[ENS] 요약 저장: {out} (멤버 {summ['n_members']}, 스텝 {len(next(iter(summ['cities'].values()))['step'])})")
    except Exception as e:
        print(f"[ENS] 실패: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
