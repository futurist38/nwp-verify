"""임시 점검(2026-12-22): KIM 층별 구름 변수가 기관키로 조회되는지 확인하고 결과만 출력한다. 확인 후 삭제한다."""
import datetime as dt
from pathlib import Path
import sys

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fetch_kim_nc as k  # noqa: E402

BASE = "https://apihub-pub.kma.go.kr/api/"
APIS = {"typ01": BASE + "typ01/cgi-bin/url/nph-kim_nc_xy_txt2", "typ06": BASE + "typ06/cgi-bin/url/nph-kim_nc_xy_txt2_std"}
CLOUD = ("QCLOUD", "QICE", "CLDFRA", "CLDFRC", "QC", "QI", "CLD", "CF", "RH", "rh", "Q", "q", "Z", "hgt", "HGT", "U", "u", "ql", "qw", "qcloud", "cwc", "clwc", "ciwc")


def ask(session, key, api, group, nwp, name, run, sub):
    q = dict(group=group, nwp=nwp, data="P", name=name, level=850, map="S", sub=sub, tmfc=run, hf=6, disp="A", help=1, authKey=key)
    try:
        r = session.get(APIS[api], params=q, timeout=(8, 40))
        text = " ".join(r.content[:4000].decode("euc-kr", "replace").split())
        i = text.find("변수명")
        return f"HTTP {r.status_code} {len(r.content)}B {k._redact(text[max(0, i):][:170] if i >= 0 else text[:170], key)}"
    except requests.RequestException as e:
        return f"오류 {k._redact(e, key)[:150]}"


def main():
    key, s = k._auth_key(), requests.Session()
    now = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=9)
    run = now.strftime("%Y%m%d") + f"{now.hour // 6 * 6:02d}"
    for group, nwp, sub, first in (("KIMG", "NE57", "1513,1513,1518,1518", "rh"), ("KIMR", "R030", "300,300,305,305", "T"), ("KIML", "L010", "300,300,305,305", "T"), ("KIMR", "R030", "300,300,305,305", "")):
        for api in ("typ01",):
            base = ask(s, key, api, group, nwp, first, run, sub)
            print(f"[probe] {group} {api} {first}: {base}", flush=True)
            if "HTTP 200" not in base:
                continue
            for name in CLOUD:
                print(f"[probe] {group} {api} {name}: {ask(s, key, api, group, nwp, name, run, sub)}", flush=True)


if __name__ == "__main__":
    main()
