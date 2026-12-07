"""발표별 비교 자료. 원자료와 이미 발행한 자료를 합쳐 누락으로 되돌리지 않는다.

python forecast_compare.py --site-dir site_build [--archive]
--archive는 시간별 작업만 사용: 단기 일별 캐시를 작은 발표별 기록으로 영구 보관.
"""
import argparse
from collections import Counter
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import re

from config import VERIF_DIR, DISPLAY_CITIES
from energy_runtime.mid_cycle import FIRST_ISSUE, scheduled_issue

# KMA API허브 2026-03-24 지점목록 확인 (https://apihub.kma.go.kr/apiList.do?seqApi=10).
CITY_REGIONS = {"서울": "11B00000", "인천": "11B00000", "수원": "11B00000", "원주": "11D10000",
                "강릉": "11D20000", "대전": "11C20000", "청주": "11C10000", "전주": "11F10000",
                "광주": "11F20000", "대구": "11H10000", "부산": "11H20000", "제주": "11G00000"}
SKY = {1: ("clear", "맑음"), 3: ("partly", "구름많음"), 4: ("overcast", "흐림")}
PTY = {1: "비", 2: "비/눈", 3: "눈", 4: "소나기"}
VERSION = 1


def number(value, lo=-60, hi=60):
    try:
        v = float(value)
        return v if math.isfinite(v) and lo <= v <= hi else None
    except (ValueError, TypeError):
        return None


def read(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def write(path, data):
    content = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)


def weather(base, rain, label, basis, pop=None):
    return {"key": base + "|" + ",".join(sorted(rain)),
            "code": "rain" if rain else base, "label": label,
            "basis": basis, "pop": number(pop, 0, 100)}


def sample_step(hourly, day):
    """Only a complete, aligned eight-sample day establishes the 3-hour grid."""
    keys = {k for k in hourly if re.fullmatch(day + r"\d{2}", k)}
    return 3 if keys == {f"{day}{h:02d}" for h in range(0, 24, 3)} else 1


def summarize_weather(hourly, day, start):
    step = sample_step(hourly, day)
    samples = [hourly.get(f"{day}{h:02d}", {}) for h in range(start, start + 12, step)]
    skies, rain = [], set()
    sky_codes = {v[0]: k for k, v in SKY.items()}
    for sample in samples:
        wx = sample.get("wx") or {}
        base, sep, kinds = wx.get("key", "").partition("|")
        if not sep or base not in sky_codes or any(k not in PTY.values() for k in kinds.split(",") if k):
            return None
        skies.append(sky_codes[base])
        rain.update(k for k in kinds.split(",") if k)
    if not skies:
        return None
    counts = Counter(skies)
    sky = max(counts, key=lambda v: (counts[v], v))
    base, label = SKY[sky]
    kinds = sorted(rain)
    if kinds:
        label += " · " + ", ".join(kinds)
    pops = [number(s.get("pop"), 0, 100) for s in samples]
    basis = "3시간예보 12시간 요약" if step == 3 else "시간예보 12시간 요약"
    return weather(base, kinds, label, basis, max(pops) if all(v is not None for v in pops) else None)


def short_weather(raw, city, day, start):
    keys = {k for suffix in ("", "#SKY", "#PTY", "#POP")
            for k in raw.get(city + suffix, {}) if re.fullmatch(day + r"\d{2}", k)}
    hourly = {k: {"wx": hourly_weather(raw, city, k),
                  "pop": raw.get(city + "#POP", {}).get(k)} for k in keys}
    return summarize_weather(hourly, day, start)


def complete_short_weather(doc):
    """Fill missing summaries from this issue's stored samples, without refetching."""
    if doc.get("kind") == "short":
        for days in doc.get("cities", {}).values():
            for day, rec in days.items():
                for field, start in (("wx_am", 0), ("wx_pm", 12)):
                    if rec.get(field) is None:
                        rec[field] = summarize_weather(rec.get("hourly") or {}, day, start)
    return doc


def hourly_weather(raw, city, key):
    sky = raw.get(city + "#SKY", {}).get(key)
    pty = raw.get(city + "#PTY", {}).get(key)
    if sky not in SKY or pty not in (0, 1, 2, 3, 4):
        return None
    base, label = SKY[sky]
    kinds = [PTY[pty]] if pty else []
    if kinds:
        label += " · " + kinds[0]
    return weather(base, kinds, label, "시간별 예보", raw.get(city + "#POP", {}).get(key))


def mid_weather(value, pop):
    if not isinstance(value, str) or not value.strip():
        return None
    value = re.sub(r"\s+", "", value)
    base = "clear" if "맑" in value else "partly" if "구름많" in value else "overcast" if "흐" in value else None
    if base is None:
        return None
    rain = ["소나기"] if "소나기" in value else ["비/눈"] if "비" in value and "눈" in value else ["눈"] if "눈" in value else ["비"] if "비" in value else []
    label = {"clear": "맑음", "partly": "구름많음", "overcast": "흐림"}[base]
    if rain:
        label += " · " + ", ".join(rain)
    return weather(base, rain, label, "중기 공식 개황", pop)


def normalize_short(issue, raw):
    cities = {}
    for city, hours in raw.items():
        if "#" in city or city not in CITY_REGIONS:
            continue
        dates = sorted({k[:8] for suffix in ("", "#TMN", "#TMX", "#SKY", "#PTY")
                        for k in raw.get(city + suffix, {}) if re.fullmatch(r"\d{10}", k)})
        days = {}
        for day in dates:
            # 당일의 남은 시간만으로 일 극값을 만들지 않는다.
            vals = [number(hours.get(f"{day}{h:02d}")) for h in range(24)]
            rec = {"wx_am": short_weather(raw, city, day, 0),
                   "wx_pm": short_weather(raw, city, day, 12), "wx_day": None}
            rec["hourly"] = {}
            for h in range(24):
                key = f"{day}{h:02d}"
                value, wx = number(hours.get(key)), hourly_weather(raw, city, key)
                pop = number(raw.get(city + "#POP", {}).get(key), 0, 100)
                if value is not None or wx is not None or pop is not None:
                    rec["hourly"][key] = {"temp": value, "wx": wx, "pop": pop}
            for metric, cat, hour, fn in (("min", "TMN", 6, min), ("max", "TMX", 15, max)):
                v = number(raw.get(city + "#" + cat, {}).get(f"{day}{hour:02d}"))
                rec["t" + metric] = ({"value": v, "basis": cat} if v is not None else
                    {"value": fn(vals), "basis": "TMP24"} if all(v is not None for v in vals) else None)
            if rec["tmin"] and rec["tmax"] and rec["tmin"]["value"] > rec["tmax"]["value"]:
                rec["tmin"] = rec["tmax"] = None
            if rec["hourly"] or any(v is not None for k, v in rec.items() if k != "hourly"):
                days[day] = rec
        if days:
            cities[city] = days
    return {"schema": VERSION, "issue": issue, "kind": "short", "cities": cities}


def bogus_getmidta_low(issue, lead, record):
    """getMidTa OpenAPI returns placeholder 0 for both taMin{8..10}Low and taMax{8..10}Low."""
    return (issue >= FIRST_ISSUE and lead is not None and lead >= 8
            and not record.get("mod")
            and number(record.get("min_l")) == 0 and number(record.get("max_l")) == 0)


def mid_bounds(issue, record, metric, lead=None):
    center = number(record.get(metric))
    if center is None:
        return None, None
    if issue >= FIRST_ISSUE:
        low = None if bogus_getmidta_low(issue, lead, record) else number(record.get(metric + "_l"))
        high = number(record.get(metric + "_h"))
        return (low if low is not None and low <= center else None,
                high if high is not None and center <= high else None)
    low, high = (number(record.get(metric + side), 0, 50) for side in ("_l", "_h"))
    return center - low if low is not None else None, center + high if high is not None else None


def normalize_mid(issue, temps, land):
    temps = merge(temps, land.get("_temperatures", {}))
    cities = {}
    issued = dt.datetime.strptime(issue, "%Y%m%d%H").date()
    for city, region in CITY_REGIONS.items():
        raw = land.get(region, {})
        dates = set(temps.get(city, {}))
        for key in raw:
            m = re.fullmatch(r"wf(\d+)(?:Am|Pm)?", key)
            if m:
                dates.add((issued + dt.timedelta(days=int(m[1]))).strftime("%Y%m%d"))
        days = {}
        for day in sorted(dates):
            n = (dt.datetime.strptime(day, "%Y%m%d").date() - issued).days
            rec = {}
            for metric in ("min", "max"):
                t = temps.get(city, {}).get(day, {})
                v = number(t.get(metric))
                rec["t" + metric] = {"value": v, "basis": "MID"} if v is not None else None
                if v is not None:
                    low, high = mid_bounds(issue, t, metric, lead=n)
                    rec["t" + metric].update(lower=low, upper=high)
                    if issue >= FIRST_ISSUE:
                        rec["t" + metric]["range_basis"] = "absolute"
                        if t.get("mod"):
                            rec["t" + metric]["range_source"] = "wc"
            for suffix, field in (("Am", "wx_am"), ("Pm", "wx_pm"), ("", "wx_day")):
                rec[field] = mid_weather(raw.get(f"wf{n}{suffix}"), raw.get(f"rnSt{n}{suffix}"))
            if any(v is not None for v in rec.values()):
                days[day] = rec
        if days:
            cities[city] = days
    return {"schema": VERSION, "issue": issue, "kind": "mid", "cities": cities}


def repair_mid_bounds(doc):
    """Strip legacy getMidTa D+8..10 placeholder lower=0 from archived/published mid snapshots."""
    if doc.get("kind") != "mid" or doc.get("issue", "") < FIRST_ISSUE:
        return doc
    try:
        issued = dt.datetime.strptime(doc["issue"], "%Y%m%d%H").date()
    except ValueError:
        return doc
    for days in doc.get("cities", {}).values():
        for day, rec in days.items():
            try:
                lead = (dt.datetime.strptime(day, "%Y%m%d").date() - issued).days
            except ValueError:
                continue
            if lead < 8:
                continue
            tmin, tmax = rec.get("tmin"), rec.get("tmax")
            if (isinstance(tmax, dict) and tmax.get("range_source") != "wc" and tmax.get("lower") == 0
                    and (not isinstance(tmin, dict) or (tmin.get("range_source") != "wc"
                         and (tmin.get("lower") == 0 or (tmin.get("lower") is None and number(tmin.get("value")) is not None and tmin["value"] < 0))))):
                tmax["lower"] = None
                if isinstance(tmin, dict) and tmin.get("lower") == 0:
                    tmin["lower"] = None
    return doc


def merge(old, new):
    """동일 발표의 누락만 채움. 공식 일 극값은 24시간 추정치보다 우선.

    이미 저장한 비결측 공식 값은 불변으로 취급하여 오래된 러너의 역행을 막는다.
    """
    if old is None:
        return new
    if new is None:
        return old
    if isinstance(old, dict) and isinstance(new, dict):
        if "value" in old and "basis" in old:
            if old["basis"] == "TMP24" and new.get("basis") in ("TMN", "TMX"):
                return new
            if new.get("range_basis") == "absolute" and old.get("range_basis") != "absolute" and old["value"] == new["value"]:
                return new
            if new.get("range_source") == "wc" and old.get("range_source") != "wc" and old["value"] == new["value"]:
                return new
            # 기존 중심값은 유지하고, 같은 값에 새로 수신된 범위 정보만 보강한다.
            if old["value"] != new.get("value") or old["basis"] != new.get("basis"):
                return old
        return {k: merge(old.get(k), new.get(k)) for k in old.keys() | new.keys()}
    return old


def snapshots(verif):
    out = {}
    def add(doc):
        if doc["kind"] == "mid" and not scheduled_issue(doc["issue"]):
            return
        doc = repair_mid_bounds(complete_short_weather(doc))
        key = doc["issue"] + "-" + doc["kind"]
        out[key] = repair_mid_bounds(complete_short_weather(merge(out.get(key), doc)))
    for path in sorted((verif / "forecast_compare").glob("*.json")):
        doc = read(path)
        if doc.get("schema") == VERSION:
            add(doc)
    raw_issues = {}
    for path in sorted((verif / "kmafcst").glob("????????.json")):
        for issue, raw in read(path).items():
            if re.fullmatch(r"\d{10}", issue):
                raw_issues[issue] = merge(raw_issues.get(issue), raw)
    for issue, raw in raw_issues.items():
        add(normalize_short(issue, raw))
    mid_issues = {p.stem for folder in ("midfcst", "midland") for p in (verif / folder).glob("??????????.json")}
    for issue in sorted(mid_issues):
        add(normalize_mid(issue, read(verif / "midfcst" / (issue + ".json")),
                          read(verif / "midland" / (issue + ".json"))))
    return out


def export(site_dir, verif_dir=VERIF_DIR, archive=False):
    verif, dest = Path(verif_dir), Path(site_dir) / "forecast_compare"
    for key, doc in snapshots(verif).items():
        if not doc["cities"]:
            continue
        if archive:
            write(verif / "forecast_compare" / (key + ".json"), doc)
        path = dest / "issues" / (key + ".json")
        existing = repair_mid_bounds(read(path)) if path.exists() else None
        write(path, merge(existing or None, doc))
    entries = []
    for path in sorted((dest / "issues").glob("*.json")):
        doc = read(path)
        if doc.get("schema") != VERSION or (doc["kind"] == "mid" and not scheduled_issue(doc["issue"])):
            continue
        # Published history may outlive its raw cache or repository archive.
        # Repair it too, preserving all nonmissing values and issue timestamps.
        write(path, repair_mid_bounds(complete_short_weather(doc)))
        entries.append({"issue": doc["issue"], "kind": doc["kind"], "file": "issues/" + path.name,
                        "rev": hashlib.sha256(path.read_bytes()).hexdigest()[:12],
                        "cities": [c for c in DISPLAY_CITIES if c in doc["cities"]],
                        "temperature_cities": [c for c in DISPLAY_CITIES if c in doc["cities"]
                                               and any(r.get("tmin") or r.get("tmax") for r in doc["cities"][c].values())],
                        "weather_cities": [c for c in DISPLAY_CITIES if c in doc["cities"]
                                           and any(r.get("wx_am") or r.get("wx_pm") or r.get("wx_day") for r in doc["cities"][c].values())],
                        "targets": sorted({d for days in doc["cities"].values() for d in days})})
    write(dest / "index.json", {"schema": VERSION, "timezone": "Asia/Seoul",
                                "city_order": list(DISPLAY_CITIES), "issues": entries})
    print(f"[예보 비교] 발표별 자료 {len(entries)}건")
    return entries


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--site-dir", default="site_build")
    p.add_argument("--archive", action="store_true")
    args = p.parse_args()
    export(args.site_dir, archive=args.archive)

