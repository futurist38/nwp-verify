# -*- coding: utf-8 -*-
"""
3D 기상장 β 용 층별(기압면) 격자 — GFS·KIM 전구 수신과 압축 저장 (2026-12-22).

받는 것 (화면에 필요한 변수만, 약 12km 인 200hPa 까지):
  · GFS 0.25° (NOMADS grib filter): 19개 기압면의 운량·구름물·구름얼음 = **모델 값 그대로**
  · KIM 전구 NE57 1/12° (API허브 NC 조회, 기관키): 20개 기압면의 운량 `cld`(0~1) = **모델 값 그대로**.
    2026-12-22 실측: 옛 GRIB 변수표에는 없던 `cld` 가 NC 등압면에는 있다. 구름물(qc·qi 등)은 조회되지 않아
    짙기는 브라우저가 운량과 기온으로 어림한다.
  · 공통: 유선용 바람(지상 부근 + 5개 기압면)과 높이 계산용 지위고도 8개 층 (0.25°)

저장: column/{model}_{run}/fNNN_{sha12}.u8.gz — 스텝마다 파일 하나, 면(plane)들을 uint8 로 이어 붙여 gzip.
  면 순서·격자·환산식은 column/{model}_{run}/index.json 의 planes 에 있다. 행은 북→남.
  값 = offset + scale × 바이트 (255=결측). enc=log 는 g/kg, 0=없음, 나머지는 10^(-4 + 5·(b-1)/253).
보관: 모델마다 최근 2개 날짜의 최신 런 하나씩 (surface_grid 와 같은 규칙). column/index.json 이 전체 목록이고 마지막에 쓴다.
이미 완성된 런이면 다시 받지 않는다. 실패하면 기존 자료를 그대로 두고 exit 1.

사용: python column_grid.py --model GFS --out column
      KMA_INSTITUTION_AUTH_KEY=… python column_grid.py --model KIM --out column --max-minutes 9
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

import numpy as np

from config import LON_MIN, LON_MAX, LAT_MIN, LAT_MAX, model_steps

VERSION = 2                                       # 2: KIM 을 습도에서 층별 운량으로 바꿈
END_STEP = 240
GFS_LEVELS = (1000, 975, 950, 925, 900, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300, 250, 200)
KIM_LEVELS = (1000, 975, 950, 925, 900, 875, 850, 800, 750, 700, 650, 600, 550, 500, 450, 400, 350, 300, 250, 200)
GH_LEVELS = (1000, 925, 850, 700, 500, 400, 300, 200)
WIND_LEVELS = (925, 850, 700, 500, 300)
STD_HEIGHT = {1000: 111, 925: 762, 850: 1457, 700: 3012, 500: 5574, 400: 7185, 300: 9164, 200: 11784}   # 표준대기 m
COARSE = dict(nx=61, ny=53)                       # 0.25°
FINE = dict(nx=181, ny=157)                       # 1/12°
KIM_DECIMATE = 3
GATE_STEP = 72                                    # 이 시각까지 90% 이상 받아야 발행
RUN_DIR = re.compile(r"(gfs|kim)_(\d{10})")
# KIM 지상 부근 바람: 있는 것을 먼저 쓴다. 80m 는 2025-08 공지로 추가된 변수
KIM_SFC_WIND = (("u10m", "v10m", "10m"), ("u80m", "v80m", "80m"))


def log(*a):
    print("[column]", *a, flush=True)


# ── 면 정의와 부호화 ──
def _wind_plane(name, level):
    return dict(name=name, level=level, **COARSE, **({"offset": -127.0, "scale": 1.0} if level and level <= 500
                                                     else {"offset": -63.5, "scale": 0.5}))


def layout(model):
    """스텝 파일에 들어가는 면의 순서. 브라우저는 이 목록만 보고 읽는다."""
    if model == "GFS":
        p = [dict(name="cc", level=lv, **COARSE, offset=0.0, scale=0.4) for lv in GFS_LEVELS]
        p += [dict(name=n, level=lv, **COARSE, enc="log") for n in ("clw", "ice") for lv in GFS_LEVELS]
    else:
        p = [dict(name="cc", level=lv, **FINE, offset=0.0, scale=0.4) for lv in KIM_LEVELS]
    p += [dict(name="gh", level=lv, **COARSE, offset=float(STD_HEIGHT[lv] - 1016), scale=8.0) for lv in GH_LEVELS]
    p += [_wind_plane(n, lv) for lv in (0,) + WIND_LEVELS for n in ("u", "v")]
    return p


def encode(plane, values):
    """2D 배열(북→남) → uint8. 결측은 linear 255, log 는 0(없음)과 구분되는 255."""
    a = np.asarray(values, np.float64)
    if a.shape != (plane["ny"], plane["nx"]):
        raise ValueError(f"{plane['name']}/{plane['level']} 격자 {a.shape} ≠ {(plane['ny'], plane['nx'])}")
    bad = ~np.isfinite(a)
    a = np.where(bad, 0.0, a)
    if plane.get("enc") == "log":
        with np.errstate(divide="ignore"):
            b = np.where(a < 1e-4, 0, 1 + np.round((np.log10(np.maximum(a, 1e-4)) + 4) / 5 * 253))
    else:
        b = np.round((a - plane["offset"]) / plane["scale"])
    b = np.clip(b, 0, 254).astype(np.uint8)
    b[bad] = 255
    return b


def decode(plane, b):
    b = np.asarray(b, np.uint8)
    if plane.get("enc") == "log":
        v = np.where(b == 0, 0.0, 10.0 ** (-4 + 5 * (b.astype(float) - 1) / 253))
    else:
        v = plane["offset"] + plane["scale"] * b.astype(float)
    return np.where(b == 255, np.nan, v)


def write_run(out_dir, model, run, frames, sfc_wind, steps_wanted):
    """frames: {step: {(name, level): 2D}} → 런 폴더. 다 쓴 뒤에 폴더 이름을 바꿔 반쪽 자료가 보이지 않게 한다."""
    planes = layout(model)
    need = [s for s in steps_wanted if s <= GATE_STEP]
    have = [s for s in need if s in frames]
    if len(have) < 0.9 * len(need):
        raise RuntimeError(f"{model} {run}: {GATE_STEP}h 이내 {len(have)}/{len(need)} 스텝 — 발행하지 않음")
    out_dir = Path(out_dir)
    final = out_dir / f"{model.lower()}_{run}"
    tmp = out_dir / f".{final.name}.part"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir(parents=True)
    index, total = {}, 0
    for step in sorted(frames):
        raw = b"".join(encode(p, frames[step].get((p["name"], p["level"]), np.full((p["ny"], p["nx"]), np.nan))).tobytes()
                       for p in planes)
        name = f"f{step:03d}_{hashlib.sha256(raw).hexdigest()[:12]}.u8.gz"
        data = gzip.compress(raw, 6, mtime=0)
        (tmp / name).write_bytes(data)
        index[str(step)] = {"file": name, "bytes": len(data)}
        total += len(data)
    meta = {"version": VERSION, "model": model, "run": run, "lon0": LON_MIN, "lon1": LON_MAX, "lat0": LAT_MAX,
            "lat1": LAT_MIN, "sfc_wind": sfc_wind, "complete": len(frames) == len(steps_wanted), "planes": planes, "steps": index}
    (tmp / "index.json").write_text(json.dumps(meta, separators=(",", ":")), encoding="utf-8")
    shutil.rmtree(final, ignore_errors=True)
    tmp.rename(final)
    log(f"{model} {run}: {len(index)}/{len(steps_wanted)} 스텝, {total / 1e6:.1f} MB")
    return final


def read_run(path):
    """발행해도 되는 런이면 index 를, 아니면 None."""
    try:
        m = RUN_DIR.fullmatch(Path(path).name)
        meta = json.loads((Path(path) / "index.json").read_text(encoding="utf-8"))
        if not m or meta["version"] != VERSION or meta["model"].lower() != m[1] or meta["run"] != m[2] or not meta["steps"]:
            return None
        for step, f in meta["steps"].items():
            if not re.fullmatch(rf"f{int(step):03d}_[0-9a-f]{{12}}\.u8\.gz", f["file"]) or not (Path(path) / f["file"]).is_file():
                return None
        return meta
    except (OSError, ValueError, KeyError, TypeError):
        return None


def refresh_index(out_dir):
    """오래된 런을 지우고 전체 목록을 새로 쓴다."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    runs = {}
    for d in sorted(p for p in out_dir.iterdir() if p.is_dir()):
        meta = read_run(d)
        if meta is None:
            shutil.rmtree(d, ignore_errors=True)
        else:
            runs.setdefault(meta["model"], []).append(meta["run"])
    keep = {}
    for model, rs in runs.items():
        latest = {}
        for r in sorted(rs):
            latest[r[:8]] = r                     # 같은 날짜는 최신 런만
        keep[model] = sorted(latest.values(), reverse=True)[:2]
        for r in set(rs) - set(keep[model]):
            shutil.rmtree(out_dir / f"{model.lower()}_{r}", ignore_errors=True)
    index = {"version": VERSION, "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "models": keep}
    tmp = out_dir / ".index.json.part"
    tmp.write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, out_dir / "index.json")
    size = sum(f.stat().st_size for f in out_dir.rglob("*") if f.is_file())
    log(f"보관 {keep}, 합계 {size / 1e6:.1f} MB")
    return index


def have_complete(out_dir, model, run):
    meta = read_run(Path(out_dir) / f"{model.lower()}_{run}")
    return bool(meta and meta.get("complete"))


# ── GFS ──
# (discipline, category, number) → 이름. shortName 은 eccodes 판마다 달라 쓰지 않는다
GFS_PARAMS = {(0, 6, 1): "cc", (0, 1, 22): "clw", (0, 1, 23): "ice", (0, 3, 5): "gh", (0, 2, 2): "u", (0, 2, 3): "v"}


def gfs_url(ymd, hh, step):
    from fetch_gfs import BASE
    p = [f"dir=%2Fgfs.{ymd}%2F{hh}%2Fatmos", f"file=gfs.t{hh}z.pgrb2.0p25.f{step:03d}"]
    p += [f"var_{v}=on" for v in ("TCDC", "CLWMR", "ICMR", "HGT", "UGRD", "VGRD")]
    p += [f"lev_{lv}_mb=on" for lv in GFS_LEVELS] + ["lev_10_m_above_ground=on"]
    p += ["subregion=", f"leftlon={LON_MIN}", f"rightlon={LON_MAX}", f"toplat={LAT_MAX}", f"bottomlat={LAT_MIN}"]
    return BASE + "?" + "&".join(p)


def parse_gfs(content):
    """GRIB2 바이트 → {(이름, 층): 북→남 2D}. 구름물·얼음은 kg/kg → g/kg."""
    import eccodes as ec
    out, pos = {}, 0
    while pos < len(content):
        if content[pos:pos + 4] != b"GRIB":
            raise ValueError("GRIB 메시지 경계가 어긋남")
        size = int.from_bytes(content[pos + 8:pos + 16], "big")
        if size < 16 or pos + size > len(content):
            raise ValueError("GRIB 이 중간에 끊김")
        h = ec.codes_new_from_message(content[pos:pos + size])
        pos += size
        try:
            name = GFS_PARAMS.get(tuple(ec.codes_get(h, k) for k in ("discipline", "parameterCategory", "parameterNumber")))
            kind, level = ec.codes_get(h, "typeOfLevel"), ec.codes_get(h, "level")
            if name is None or kind not in ("isobaricInhPa", "heightAboveGround"):
                continue
            if kind == "heightAboveGround":
                if level != 10 or name not in "uv":
                    continue
                level = 0
            ny, nx = ec.codes_get(h, "Nj"), ec.codes_get(h, "Ni")
            ec.codes_set(h, "missingValue", 9.999e20)
            a = ec.codes_get_values(h).reshape(ny, nx)
            a = np.where(a > 9e20, np.nan, a)
            if ec.codes_get(h, "latitudeOfFirstGridPointInDegrees") < ec.codes_get(h, "latitudeOfLastGridPointInDegrees"):
                a = a[::-1]
        finally:
            ec.codes_release(h)
        out[(name, int(level))] = a * 1000.0 if name in ("clw", "ice") else a
    return out


def latest_gfs_run(session, end=END_STEP, now=None):
    """마지막 스텝까지 올라온 최신 런. fetch_gfs.find_latest_run 은 f000 만 봐서, 발표가 진행 중인 런을 고르면
    없는 스텝을 9분 동안 기다리다 실패한다 (2026-12-22 06z 실측)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    t = now.replace(hour=now.hour // 6 * 6, minute=0, second=0, microsecond=0)
    for back in range(0, 37, 6):
        run = t - dt.timedelta(hours=back)
        ymd, hh = run.strftime("%Y%m%d"), run.strftime("%H")
        try:
            r = session.get(gfs_url(ymd, hh, model_steps(int(hh), 120, end)[-1]), timeout=60)
            if r.status_code == 200 and r.content[:4] == b"GRIB":
                return ymd, hh
            log(f"GFS {ymd}{hh}: 아직 끝까지 올라오지 않음 (HTTP {r.status_code})")
        except Exception as e:                    # noqa: BLE001
            log(f"GFS {ymd}{hh} 확인 실패: {e}")
        time.sleep(0.5)
    raise RuntimeError("최근 36시간 안에 완결된 GFS 런이 없습니다")


def fetch_gfs_columns(out_dir, max_minutes, end=END_STEP):
    import requests
    import sslfix  # noqa: F401
    s = requests.Session()
    ymd, hh = latest_gfs_run(s, end)
    run = ymd + hh
    if have_complete(out_dir, "GFS", run):
        log(f"GFS {run}: 이미 받음")
        return
    steps = model_steps(int(hh), 120, end)
    need = {(p["name"], p["level"]) for p in layout("GFS")}
    frames, t0, size = {}, time.time(), 0
    log(f"GFS {run}: {len(steps)} 스텝 수신 시작")
    for step in steps:
        if time.time() - t0 > max_minutes * 60:
            log(f"GFS 시간 상한 {max_minutes}분 — f{step:03d} 부터 생략")
            break
        for attempt in range(3):
            try:
                r = s.get(gfs_url(ymd, hh, step), timeout=90)
                if r.status_code != 200:
                    raise ValueError(f"HTTP {r.status_code}")
                f = parse_gfs(r.content)
                # f000 에는 층별 운량이 없을 수 있다 → 그 스텝만 건너뛴다
                miss = sorted(need - set(f))
                if miss:
                    raise KeyError(f"빠진 면 {len(miss)}개 {miss[:3]}")
                frames[step] = f
                size += len(r.content)
                break
            except KeyError as e:
                log(f"GFS f{step:03d} 건너뜀: {e}")
                break
            except Exception as e:                # noqa: BLE001
                if attempt == 2:
                    log(f"GFS f{step:03d} 실패: {e}")
                time.sleep(2 * (attempt + 1))
        time.sleep(0.5)                           # NOMADS 분당 요청 제한
    log(f"GFS 수신 {size / 1e6:.0f} MB, {time.time() - t0:.0f}초")
    write_run(out_dir, "GFS", run, frames, "10m", [s_ for s_ in steps if s_ or 0 in frames])


# ── KIM 전구 ──
def fetch_kim_columns(out_dir, max_minutes, workers=4, end=END_STEP):
    import requests
    import fetch_kim_nc as k
    key = k._auth_key()
    s = requests.Session()
    sub = k.sub_box(LON_MIN, LON_MAX, LAT_MIN, LAT_MAX)
    run = k.find_latest_run(s, key, sub, 120)
    if have_complete(out_dir, "KIM", run):
        log(f"KIM {run}: 이미 받음")
        return
    steps = model_steps(int(run[8:]), 120, end)
    sfc = None
    for u, v, label in KIM_SFC_WIND:
        try:
            k._get(s, key, sub, run, 3, u, tries=1)
            sfc = (u, v, label)
            break
        except k.AuthError:
            raise
        except Exception as e:                    # noqa: BLE001
            log(f"KIM {u} 없음: {k._redact(e, key)[:120]}")
    jobs = []
    for step in steps:
        jobs += [("P", "cld", lv, step, sub) for lv in KIM_LEVELS]
        jobs += [("P", "hgt", lv, step, sub) for lv in GH_LEVELS]
        jobs += [("P", n, lv, step, sub) for lv in WIND_LEVELS for n in ("u", "v")]
        jobs += [("U", n, 0, step, sub) for n in (sfc[:2] if sfc else ())]
    log(f"KIM {run}: {len(steps)} 스텝, 요청 {len(jobs)}건 (약 {len(jobs) * 0.374:.0f} MB), 지상 바람 {sfc and sfc[2]}")
    got, _ = k._run_jobs(jobs, key, run, workers, max_minutes)
    names = {"cld": ("cc", 100.0), "hgt": ("gh", 1.0)}
    if sfc:
        names[sfc[0]], names[sfc[1]] = ("u", 1.0), ("v", 1.0)
    frames = {}
    for step in steps:
        mine = [j for j in jobs if j[3] == step]
        if any(j not in got for j in mine):
            continue
        f = {}
        for j in mine:
            name, factor = names.get(j[1], (j[1], 1.0))
            a = got[j][::-1] * factor             # API 는 남→북
            f[(name, j[2])] = a if name == "cc" else a[::KIM_DECIMATE, ::KIM_DECIMATE]
        frames[step] = f
    write_run(out_dir, "KIM", run, frames, sfc[2] if sfc else None, steps)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--model", choices=("GFS", "KIM"), required=True)
    p.add_argument("--out", default="column")
    p.add_argument("--max-minutes", type=float, default=9.0)
    a = p.parse_args()
    try:
        (fetch_gfs_columns if a.model == "GFS" else fetch_kim_columns)(a.out, a.max_minutes)
        return 0
    except Exception as e:                        # noqa: BLE001
        import sslfix
        log(f"{a.model} 수신 실패 — 기존 자료 유지: {sslfix.redact_secrets(e)[:300]}")
        return 1
    finally:
        refresh_index(a.out)


if __name__ == "__main__":
    sys.exit(main())
