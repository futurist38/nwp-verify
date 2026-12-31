"""Collect official 05/11/17 KST land-forecast issues; never overwrite complete issues."""
import argparse
import datetime as dt
import json
from pathlib import Path
from config import VERIF_DIR
from energy_runtime.energy_data import KST, fetch_land, land_complete, load_land_archive, land_issue_valid


def collect(root, issue):
    if not land_issue_valid(issue):
        raise ValueError('invalid land issue')
    path = Path(root) / 'landfcst' / (issue + '.json')
    if load_land_archive(root, issue) is not None:
        return False
    cities = fetch_land(issue)
    if not land_complete(cities, issue):
        raise ValueError(f'incomplete 12-city land issue {issue}')
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps({'schema': 1, 'product': 'land', 'issue': issue, 'cities': cities}, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)
    return True


def issues(now, days):
    # Keep previous issues available for D-1..3 and the Monday D+0 fallback.
    cutoff = now - dt.timedelta(minutes=15)
    return [(cutoff.date()-dt.timedelta(days=n), h) for n in range(days+1) for h in (17,11,5)
            if dt.datetime.combine(cutoff.date()-dt.timedelta(days=n),dt.time(h),cutoff.tzinfo)<=cutoff]


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--issue')
    p.add_argument('--days',type=int,default=3)
    p.add_argument('--root',default=VERIF_DIR)
    args=p.parse_args()
    stamps=[args.issue] if args.issue else [f'{d:%Y%m%d}{h:02d}' for d,h in issues(dt.datetime.now(KST),args.days)]
    failures=[]
    for stamp in stamps:
        try:
            if collect(args.root,stamp): print('[landfcst] saved',stamp,flush=True)
        except (OSError,RuntimeError,ValueError,KeyError,TypeError) as exc:
            print('[landfcst] unavailable',stamp,type(exc).__name__,flush=True)
            failures.append(stamp)
    if failures: raise SystemExit(1)

if __name__=='__main__': main()
