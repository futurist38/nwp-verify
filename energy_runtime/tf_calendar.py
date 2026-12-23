"""TF 금요일(다음 주) 생산일: 금요일이 휴일이면 그 전 마지막 근무일로 당긴다.

휴일 표는 Worker 와 함께 쓰는 scheduler/kr_holidays.json 이다. 임시공휴일은 여기에 추가한다.
표에 없는 해는 휴일이 없는 것으로 보고 평소대로 금요일에 생산한다.
"""
import datetime as dt, json, sys
from pathlib import Path
from zoneinfo import ZoneInfo

TABLE=json.loads((Path(__file__).resolve().parent.parent/'scheduler'/'kr_holidays.json').read_text(encoding='utf-8'))
HOLIDAYS={day for year in TABLE.values() for day in year}

def is_workday(day):
    return day.weekday()<5 and day.isoformat() not in HOLIDAYS

def next_week_issue_day(day):
    """day 가 속한 주에서 다음 주 그림을 만드는 날(그 주의 마지막 근무일)."""
    friday=day+dt.timedelta(days=4-day.weekday())
    return next((d for d in (friday-dt.timedelta(days=i) for i in range(4)) if is_workday(d)),friday)

if __name__=='__main__':
    # 종료 코드 0: 오늘 14시 생산, 1: 오늘은 아님
    today=dt.datetime.now(ZoneInfo('Asia/Seoul')).date();due=next_week_issue_day(today)
    if str((today+dt.timedelta(days=60)).year) not in TABLE:
        print('::warning::scheduler/kr_holidays.json 에 다음 해 공휴일을 추가하세요.')
    print(f'TF 다음 주 그림 생산일: {due} (오늘 {today})')
    sys.exit(0 if today==due else 1)
