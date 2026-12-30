"""공개 ASOS 관측으로 2021년부터의 일별 K-RSI 이력(verification/krsi_history.json)을 만든다.

실행 (표준 라이브러리만 사용):
  python tools/build_krsi_history.py                      # origin/main 의 추적 자료 (git archive)
  python tools/build_krsi_history.py --verif-dir <폴더>    # 지정한 verification 폴더

자료: verification/{obs,forecast,kmafcst,ppabtm}/, energy_runtime/energy_normals.json, models/pv_forecast.json.
YYYY-MM.csv 형식의 수집 파일만 쓴다. 저장소에 올리지 않는 시간 실적(ppabtm/kpx_hourly*.csv)은
--verif-dir 로 작업 폴더를 지정해도 읽지 않는다.

방법
  - 출력(pv): ASOS 일사(SI, MJ/m² → W/m²)를 세 모델의 일사 자리에 넣고 현행 PV 모델(energy_main)을 그대로
    통과시킨다. 구름층은 관측이 없어 0 으로 둔다. 모든 연도를 현재 설비용량(42.5 GW)으로 환산하므로
    "그날 날씨가 지금 설비에 왔다면"의 값이며 당시 실제 발전량이 아니다.
  - 원주는 2026-08 이전 관측이 없어 6년 내내 뺀다(설비 비중 7%). 다른 지점의 결측과 일사계 고장(주변은
    맑은데 정오대 내내 0)은 가장 가까운 지점의 청천지수로 메운다.
  - 기온편차: 시간기온 일 최저·최고 평균 − 1991–2020 평년. 원주를 뺀 7대 도시 가중.
  - 정오대 PPABTM 실적이 확정된 날(src=ppabtm)은 실적을 쓴다.
  - 점수: energy_main._build_krsi 를 하루씩 호출한다(연속일수는 앞날에서 이어받음).
  - fc: 전날 10 KST 에 실제로 받을 수 있었던 런·발표로 낸 D+1 지수. 직전 연속일수는 이 이력에서 가져온다.
    PV 모델은 2026-12-28 까지의 자료로 학습됐으므로 fc 는 독립 검증 성적이 아니다.
관측이 없는 날(2026-08-01–09)은 days 에 없고 연속일수도 끊긴다.
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import math
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]

import energy_main as em  # noqa: E402
import train_pv_forecast as tr  # noqa: E402  (발표시각별 가용 런 선택을 학습기와 공유)

OUT_PATH = ROOT / "verification" / "krsi_history.json"
SOURCES = ("obs", "forecast", "kmafcst", "ppabtm")
PUBLIC_NAME = {"kmafcst": r"[0-9]{8}\.json"}  # 나머지는 YYYY-MM.csv
FIRST = dt.date(2021, 1, 1)
FC_FIRST = dt.date(2026, 9, 1)
SKIP_CITY = "원주"
SOLAR_CITIES = {c: g for c, g in tr.CITY_GEO.items() if c != SKIP_CITY}
TEMP_WEIGHTS = {c: float(w) for c, w in em.WEIGHTS.items() if c != SKIP_CITY}
MIN_TEMP_HOURS = 20
DEAD_SENSOR_KC = 0.005  # 정오대 내내 청천의 0.5% 미만. 짙은 비구름도 이보다는 밝다.
TIERS = ("정상", "태양광 관심", "태양광 유의", "태양광 경고")
Obs = dict[tuple[str, str, int], tuple[float | None, float | None]]


def public_view(src: Path | None, ref: str, dest: Path) -> Path:
    """수집 파일만 담은 verification 폴더. src 가 없으면 ref 의 추적 파일에서 꺼낸다."""
    if src is None:
        tar_p = dest / "v.tar"
        subprocess.run(["git", "archive", "--format=tar", "-o", str(tar_p), ref,
                        *(f"verification/{s}" for s in SOURCES)], cwd=ROOT, check=True)
        with tarfile.open(tar_p) as tf:
            tf.extractall(dest / "src", filter="data")
        tar_p.unlink()
        src = dest / "src" / "verification"
    view = dest / "view"
    for name in SOURCES:
        (view / name).mkdir(parents=True)
        for path in (src / name).glob("*"):
            if re.fullmatch(PUBLIC_NAME.get(name, r"[0-9]{4}-[0-9]{2}\.csv"), path.name):
                (view / name / path.name).symlink_to(path.resolve())
    return view


def load_obs(verif_p: Path) -> Obs:
    """{(도시, 날짜, 시각): (직전 1시간 평균 일사 W/m², 기온 ℃)}."""
    stns = {str(em.PV_STN[c]): c for c in SOLAR_CITIES}
    out: Obs = {}
    for path in sorted((verif_p / "obs").glob("*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream):
                city, tm = stns.get((row.get("STN") or "").strip()), row.get("TM") or ""
                if city is None or not re.match(r"\d{4}-\d{2}-\d{2} \d{2}:00", tm):
                    continue
                si = em.finite_num(row.get("SI"), 0.0, 5.0)
                out[(city, tm[:10], int(tm[11:13]))] = (
                    None if si is None else si / 0.0036, em.finite_num(row.get("TA"), -45.0, 45.0))
    return out


def _nearest(city: str, others: list[str]) -> str:
    a = SOLAR_CITIES[city]
    return min(others, key=lambda c: math.hypot(
        SOLAR_CITIES[c]["lat"] - a["lat"], (SOLAR_CITIES[c]["lon"] - a["lon"]) * 0.81))


def dead_sensors(obs: Obs, day: dt.date) -> set[str]:
    """주변 지점은 밝은데(청천지수 중앙값 0.4 초과) 정오대 내내 0 만 적은 지점."""
    kc = {}
    for c, g in SOLAR_CITIES.items():
        got = [(v, h) for h in em.KRSI_HOURS if (v := obs.get((c, day.isoformat(), h), (None, None))[0]) is not None]
        if got:
            kc[c] = sum(v for v, _h in got) / sum(_clear_ghi(c, day, h) for _v, h in got)
    return {c for c, v in kc.items() if v < DEAD_SENSOR_KC} if kc and median(kc.values()) > 0.4 else set()


def _clear_ghi(city: str, day: dt.date, hour: int) -> float:
    return em._pv_hour_geometry(day, hour, SOLAR_CITIES[city]["lat"], SOLAR_CITIES[city]["lon"])[0]


def obs_midday_mw(obs: Obs, model: dict, day: dt.date) -> dict[int, float]:
    """관측 일사로 환산한 정오대 총 태양광 출력(MW). 직접 관측 비중이 50% 미만인 시각은 뺀다."""
    iso, tm = day.isoformat(), model["target_models"]["total"]
    total_share = sum(g["share"] for g in SOLAR_CITIES.values())
    dead = dead_sensors(obs, day)
    alive = [c for c in SOLAR_CITIES if c not in dead]
    out = {}
    for h in em.KRSI_HOURS:
        got = {c: v for c in alive if (v := obs.get((c, iso, h), (None, None)))[0] is not None}
        if sum(SOLAR_CITIES[c]["share"] for c in got) < 0.5 * total_share:
            continue
        hours = {}
        for c in SOLAR_CITIES:
            src = c if c in got else _nearest(c, list(got))
            ghi, temp = got[src]
            row = (ghi * _clear_ghi(c, day, h) / _clear_ghi(src, day, h), math.nan if temp is None else temp, *[math.nan] * 5)  # 구름층·전운량·강수 없음
            hours[c] = {(m, h): row for m in em.PV_MODELS}
        state = em._pv_hour_state(hours, SOLAR_CITIES, day, h, {}, 0)
        # GHI 5 W/m² 미만은 상태가 없다. 일사 관측 자체는 있으므로 결측이 아니라 0 출력이다.
        out[h] = em._pv_predict_cf(tm, state, float(model["version"])) * tm["capacity_mw"] if state else 0.0
    return out


def temp_anomalies(obs: Obs, days: list[dt.date], normals: dict) -> dict[str, float]:
    out, total = {}, sum(TEMP_WEIGHTS.values())
    for day in days:
        iso, mean = day.isoformat(), 0.0
        for city, w in TEMP_WEIGHTS.items():
            temps = [t for h in range(24) if (t := obs.get((city, iso, h), (None, None))[1]) is not None]
            if len(temps) < MIN_TEMP_HOURS:
                break
            mean += w / total * (min(temps) + max(temps)) / 2.0
        else:
            norm = normals[f"{day:%m-%d}"]
            out[iso] = round(mean - (norm["min"]["mean"] + norm["max"]["mean"]) / 2.0, 1)
    return out


def krsi_rows(iso: str, mw: dict[int, float]) -> list[dict]:
    return [{"date": iso, "hour": h, "targets": {"total": {"mw": v}}} for h, v in mw.items()]


def forecast_score(
    verif_p: Path, runs: dict, model: dict, day: dt.date, prior_streak: int, cap: float,
) -> int | None:
    """day 전날 10 KST 발표 기준 D+1 지수. 예보가 갖춰지지 않으면 None."""
    issue = day - dt.timedelta(days=1)
    asof = dt.datetime.combine(issue, dt.time(tr.ISSUE_HOUR))
    _label, kma = em._pv_load_latest_kma_sky(verif_p, issue, set(tr.CITY_GEO), asof)
    rows: list[dict] = []
    for lead, target in enumerate((issue, day)):
        samples = tr.slots_as_of(runs, target.isoformat(), asof)
        rows += em._krsi_extra_rows(samples, tr.CITY_GEO, kma, model, float(model["version"]), target, lead, 1.0)
    got = em._build_krsi(rows, [issue, day], cap, None, em._krsi_temp_anomalies(verif_p, [issue, day], asof),
                         initial_streak=prior_streak)["days"]
    # 발표 당일(D+0)이 빠지면 연속일수를 알 수 없으므로 내지 않는다.
    return got[1]["score"] if len(got) == 2 else None


def build(verif_p: Path) -> dict:
    model = em._read_json(ROOT / "models" / "pv_forecast.json")
    normals = em._read_json(ROOT / "energy_runtime" / "energy_normals.json")
    cap = float(model["target_models"]["total"]["capacity_mw"])
    obs = load_obs(verif_p)
    # 23시 관측까지 들어온 마지막 날에서 끝낸다(당일은 일 최고·최저가 아직 정해지지 않음).
    last = max(dt.date.fromisoformat(iso) for (_c, iso, h) in obs if h == 23)
    calendar = [FIRST + dt.timedelta(days=k) for k in range((last - FIRST).days + 1)]
    anomalies = temp_anomalies(obs, calendar, normals)
    actuals = em._pv_load_actuals(
        verif_p, FIRST, dt.datetime.combine(last + dt.timedelta(days=1), dt.time(0)), {
            t: float(m["capacity_mw"]) for t, m in model["target_models"].items()})
    runs = tr.load_live_runs(verif_p)

    days: list[dict] = []
    streaks: dict[dt.date, int] = {}
    for day in calendar:
        iso = day.isoformat()
        real = {h: actuals[(iso, h)]["total"] for h in em.KRSI_HOURS if "total" in actuals.get((iso, h), {})}
        src = "ppabtm" if len(real) == len(em.KRSI_HOURS) else "obs"
        mw = real if src == "ppabtm" else obs_midday_mw(obs, model, day)
        prev = day - dt.timedelta(days=1)
        got = em._build_krsi(krsi_rows(iso, mw), [day], cap, None, anomalies, initial_streak=streaks.get(prev, 0))["days"]
        if not got:
            continue
        r = got[0]
        streaks[day] = r["streak"]
        fc = forecast_score(verif_p, runs, model, day, streaks.get(prev - dt.timedelta(days=1), 0), cap) \
            if day >= FC_FIRST else None
        days.append({
            "d": iso, "s": r["score"], "t": TIERS.index(r["tier"]), "st": r["streak"],
            "def": em.round_half_up_1(r["deficit_gw"]), "pv": em.round_half_up_1(r["output_gw"]),
            **{k: em.round_half_up_0(r[p]) for k, p in (("sp", "s"), ("dp", "d"), ("pp", "p"))},
            "fc": fc, "src": src,
        })
    years: dict[str, dict] = {}
    for d in reversed(days):
        y = years.setdefault(d["d"][:4], {"watch": 0, "warn": 0, "alert": 0, "days": 0})
        y["days"] += 1
        if d["t"]:
            y[("watch", "warn", "alert")[d["t"] - 1]] += 1
    return {
        "version": 1,
        "generated_utc": f"{dt.datetime.now(dt.timezone.utc):%Y-%m-%dT%H:%M:%SZ}",
        "range": [days[0]["d"], days[-1]["d"]],
        "years": years,
        "days": days,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="공개 관측 기반 K-RSI 이력 생성")
    parser.add_argument("--verif-dir", type=Path, help="생략하면 --ref 의 추적 자료를 쓴다")
    parser.add_argument("--ref", default="origin/main")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="krsi-history-") as tmp:
        doc = build(public_view(args.verif_dir, args.ref, Path(tmp)))
    em._atomic_write_json(args.out, doc, compact=True)
    print(f"[krsi-history] {args.out} {args.out.stat().st_size / 1000:.0f} kB, {doc['range'][0]}–{doc['range'][1]}")
    for year, n in doc["years"].items():
        print(f"  {year}: 관심 {n['watch']} · 유의 {n['warn']} · 경고 {n['alert']} / {n['days']}일")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
