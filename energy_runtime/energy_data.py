"""07 KST energy report inputs. Missing required temperatures stop publication."""
import csv, io, json, os, time, datetime as dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from mid_cycle import FIRST_ISSUE, latest_issue

KST=ZoneInfo('Asia/Seoul')
WEIGHTS={'서울':.4376,'인천':.0558,'수원':.0448,'원주':.0306,'대전':.0633,'대구':.0838,'광주':.0647,'부산':.2194}
REGS=dict(zip(WEIGHTS,['11B10101','11B20201','11B20601','11D10401','11C20401','11H10701','11F20501','11H20201']))
STATIONS=dict(zip(WEIGHTS,[108,112,119,114,133,143,156,159]))
REGIONS=dict(zip(WEIGHTS,['11B00000','11B00000','11B00000','11D10000','11C20000','11H10000','11F20000','11H20000']))
HOST='https://apihub-pub.kma.go.kr'

def request(path,params):
    query=dict(params,authKey=os.environ['KMA_AUTH_KEY'])
    # Minute windows already retry in the caller. Bound time for both station batches.
    minute=path.endswith('/nph-aws2_min')
    attempts=1 if minute else 3
    for attempt in range(attempts):
        try:
            with urlopen(HOST+path+'?'+urlencode(query),timeout=20 if minute else 45) as r: body=r.read()
            return body.decode('utf-8' if body.lstrip().startswith((b'{',b'[')) else 'cp949')
        except Exception:
            if attempt+1==attempts: raise RuntimeError('KMA request failed: '+path) from None

def number(s):
    v=float(s)
    if not -80 <= v <= 65: raise ValueError('Missing or invalid temperature')
    return v

def weighted(values):
    if set(values)!=set(WEIGHTS): raise ValueError('All eight cities are required')
    return float(sum(Decimal(str(values[c]))*Decimal(str(w)) for c,w in WEIGHTS.items()).quantize(Decimal('.1'),rounding=ROUND_HALF_UP))

def _parse_minute_rows(raw, city, date, start, end):
    """Accept only real KMA one-minute observations for the expected station/time."""
    header=None; points={}
    for line in raw.splitlines():
        fields=line.lstrip('# ').split()
        if line.startswith('#'):
            if 'TA' in fields and 'STN' in fields:header=fields
            continue
        if header is None or not fields or len(fields[0])!=12 or not fields[0].isdigit():continue
        try:
            tm=fields[0]
            if not start<=tm<=end or int(fields[header.index('STN')])!=STATIONS[city]:continue
            points[tm]=number(fields[header.index('TA')])
        except (ValueError,IndexError):
            continue
    return points

def _minute_quality(points, day):
    """Check continuity; never manufacture temperatures for absent minutes."""
    base=dt.datetime.combine(day,dt.time(0))
    expected=[(base+dt.timedelta(minutes=i)).strftime('%Y%m%d%H%M') for i in range(421)]
    run=longest=0
    for tm in expected:
        run=0 if tm in points else run+1
        longest=max(longest,run)
    first=min(points) if points else None
    last=max(points) if points else None
    date=day.strftime('%Y%m%d')
    valid=(len(points)>=400 and first is not None and first<=date+'0005'
           and last>=date+'0650' and longest<=10)
    return valid, {'first':first,'last':last,'count':len(points),
                   'expected':421,'missing':421-len(points),'longest_missing_minutes':longest,
                   'quality':'complete' if len(points)==421 else 'partial-validated'}

def minute_minimum(city,day):
    date=day.strftime('%Y%m%d'); start=date+'0000'; cutoff=date+'0700'
    params={'tm1':start,'tm2':cutoff,'stn':STATIONS[city],'disp':0,'help':0}
    endpoint='/api/typ01/cgi-bin/url/nph-aws2_min'
    times=[date+f'{i//60:02d}{i%60:02d}' for i in range(421)]
    allowed=set(times)
    root=os.getenv('ENERGY_MINUTE_CACHE')
    cache=Path(root)/date/f'{STATIONS[city]}.json' if root else None
    points={}
    if cache and cache.exists():
        try:
            points={t:number(v) for t,v in json.loads(cache.read_text()).items() if t in allowed}
        except (OSError,ValueError,TypeError,AttributeError):
            print(f'[energy] {city}: invalid observation cache')
    probes=0

    def fetch(first,last):
        nonlocal probes
        probes+=1
        try:
            raw=request(endpoint,dict(params,tm1=first,tm2=last))
            rows=_parse_minute_rows(raw,city,date,first,last)
        except Exception as exc:
            print(f'[energy] {city}: {first}-{last} failed ({type(exc).__name__})')
            return
        points.update((t,v) for t,v in rows.items() if t in allowed)
        if cache and rows:
            try:
                cache.parent.mkdir(parents=True,exist_ok=True)
                tmp=cache.with_suffix('.tmp')
                tmp.write_text(json.dumps(points))
                tmp.replace(cache)
            except OSError:
                print(f'[energy] {city}: observation cache write failed')

    if not points:
        fetch(start,cutoff)
    # Bound calls even for scattered gaps. Trim each window to its missing span.
    for delay in (0,2,5):
        if len(points)==421:
            break
        if delay:
            time.sleep(delay)
        for window in (times[:180],times[180:300],times[300:]):
            missing=[t for t in window if t not in points]
            if missing:
                fetch(missing[0],missing[-1])
    valid,meta=_minute_quality(points,day)
    if not valid:
        raise ValueError(
            f'Incomplete 00–07 minute observations: {city} '
            f'({meta["count"]}/421; first={meta["first"]}; last={meta["last"]}; '
            f'max_missing_run={meta["longest_missing_minutes"]} min; probes={probes})'
        )
    meta['retrievals']=probes
    if meta['missing']:
        print(f'[energy] {city}: validated partial minute observations '
              f'({meta["count"]}/421; max gap {meta["longest_missing_minutes"]} min)')
    return city,min(points.values()),meta


def daily_extrema(day,kind):
    date=day.strftime('%Y%m%d')
    raw=request('/api/typ01/url/sfc_aws_day.php',{'tm1':date,'tm2':date,'obs':'ta_'+kind,'stn':':'.join(map(str,STATIONS.values())),'disp':0,'help':0})
    bystn={v:k for k,v in STATIONS.items()}; out={}
    for line in raw.splitlines():
        f=line.split()
        if len(f)>=6 and f[0]==date and f[1].isdigit() and int(f[1]) in bystn:
            out[bystn[int(f[1])]]=number(f[5])
    if set(out)!=set(WEIGHTS):raise ValueError('Prior-day daily extrema incomplete')
    return out

def parse_short(raw,issue):
    result={c:{} for c in WEIGHTS}; byreg={v:k for k,v in REGS.items()}
    for row in csv.reader(io.StringIO(raw)):
        f=[v.strip() for v in row]
        if len(f)<17 or f[0] not in byreg or not f[1].startswith(issue):continue
        valid=dt.datetime.strptime(f[2][:12],'%Y%m%d%H%M')
        period='am' if valid.hour<12 else 'pm'
        rec=result[byreg[f[0]]].setdefault(valid.date().isoformat(),{})
        rec[period]={'temperature':None if float(f[12])<=-99 else number(f[12]),'weather':f[16]}
    return result

def archived_mid(product, region, issue):
    root=os.getenv('ENERGY_FORECAST_ARCHIVE')
    if not root or issue < FIRST_ISSUE or not issue.endswith('18'):
        return None
    temperature=product=='getMidTa'
    folder='midfcst' if temperature else 'midland'
    try:
        data=json.loads((Path(root)/folder/(issue+'.json')).read_text())
        if temperature:
            city=next(c for c,r in REGS.items() if r==region)
            base=dt.datetime.strptime(issue,'%Y%m%d%H')
            item={'regId':region}
            for lead in range(5,11):
                day=(base+dt.timedelta(days=lead)).strftime('%Y%m%d')
                for key in ('min','max'):
                    item[f'ta{key.title()}{lead}']=number(data[city][day][key])
            return item
        item=data[region]
        keys=['wf'+str(n)+period for n in range(5,11)
              for period in (('Am','Pm') if n<=7 else ('',))]
        if item['regId']==region and all(isinstance(item[k],str) and item[k].strip() for k in keys):
            return item
    except (OSError,ValueError,KeyError,TypeError,StopIteration):
        pass
    return None


def mid_item(product, region, issue):
    saved=archived_mid(product,region,issue)
    if saved is not None:
        return saved
    raw = request('/api/typ02/openApi/MidFcstInfoService/' + product,
                  {'regId': region, 'tmFc': issue + '00', 'pageNo': 1,
                   'numOfRows': 10, 'dataType': 'JSON'})
    data = json.loads(raw)['response']
    if str(data['header']['resultCode']) != '00':
        raise ValueError(f'{product} unavailable for {region} at {issue}')
    item = data['body']['items']['item'][0]
    if item.get('regId') != region:
        raise ValueError(f'Unexpected region in {product} for {issue}')
    return item


def mid_temperatures(issued):
    issue = issued.strftime('%Y%m%d%H')
    if issue >= FIRST_ISSUE:
        def city_days(city):
            item = mid_item('getMidTa', REGS[city], issue)
            days = {}
            for lead in range(5, 11):
                valid = (issued.date() + dt.timedelta(days=lead)).isoformat()
                days[valid] = {'min': number(item[f'taMin{lead}']),
                               'max': number(item[f'taMax{lead}'])}
            return city, days

        with ThreadPoolExecutor(max_workers=4) as pool:
            return dict(pool.map(city_days, WEIGHTS))

    raw=request('/api/typ01/url/fct_afs_wc.php',{'reg':'','tmfc1':issue,'tmfc2':issue,'disp':0,'help':0})
    result={c:{} for c in WEIGHTS};byreg={v:k for k,v in REGS.items()}
    for line in raw.splitlines():
        f=line.split()
        if len(f)<12 or f[0] not in byreg or not f[1].startswith(issue):continue
        date=dt.datetime.strptime(f[2][:8],'%Y%m%d').date().isoformat()
        rec={'min':number(f[6]),'max':number(f[7]),'mod':f[3]}
        old=result[byreg[f[0]]].get(date)
        if not old or f[3]=='A01':result[byreg[f[0]]][date]=rec
        elif old['mod']=='A02':
            old['min']=min(old['min'],rec['min']);old['max']=max(old['max'],rec['max'])
    return result

def mid_weather(region, issued):
    return region, mid_item('getMidLandFcst', region, issued.strftime('%Y%m%d%H'))


def collect(day):
    issue=day.strftime('%Y%m%d')+'05'
    short=parse_short(request('/api/typ01/url/fct_afs_dl.php',{'reg':'','tmfc1':issue,'tmfc2':issue,'disp':1,'help':0}),issue)
    issued = latest_issue(dt.datetime.combine(day, dt.time(7), KST))
    mid=mid_temperatures(issued)
    with ThreadPoolExecutor(max_workers=4) as pool:
        obs=list(pool.map(lambda c:minute_minimum(c,day),WEIGHTS))
        weather=dict(pool.map(lambda r:mid_weather(r,issued),sorted(set(REGIONS.values()))))
    todaymin={c:v for c,v,_ in obs}
    previous_cities={k:daily_extrema(day-dt.timedelta(days=1),k) for k in ('min','max')}
    previous={k:weighted(v) for k,v in previous_cities.items()}
    rows=[]
    for n in range(10):
        date=(day+dt.timedelta(days=n)).isoformat();cities={}
        # 05:00 city land forecasts cover D through D+3. All cities must agree.
        use_short=n<=3
        lead = (dt.date.fromisoformat(date) - issued.date()).days
        for c in WEIGHTS:
            if use_short:
                rec=short[c].get(date,{})
                lo=todaymin[c] if n==0 else rec.get('am',{}).get('temperature')
                hi=rec.get('pm',{}).get('temperature')
                texts=[rec.get(p,{}).get('weather') for p in ('am','pm')]
            else:
                rec=mid[c].get(date,{})
                lo,hi=rec.get('min'),rec.get('max')
                w=weather[REGIONS[c]]
                texts=[w.get(f'wf{lead}{p}',w.get(f'wf{lead}')) for p in ('Am','Pm')]
            if (n<9 or issued.strftime('%Y%m%d%H') >= FIRST_ISSUE) and (lo is None or hi is None or not all(texts)):raise ValueError('Incomplete forecast: '+c+' '+date)
            # Morning and daytime temperature windows can legitimately cross.
            if lo is not None and hi is not None and lo > hi:
                print(f'{date} {c}: morning minimum {lo} C, daytime maximum forecast {hi} C')
            cities[c]={'min':lo,'max':hi,'weather':texts,'source':'short' if use_short else 'mid',
                       'weather_resolution':'half_day' if use_short or all(f'wf{lead}{p}' in w for p in ('Am','Pm')) else 'day'}
        rows.append({'date':date,'cities':cities,**{k:weighted({c:v[k] for c,v in cities.items()}) if all(v[k] is not None for v in cities.values()) else None for k in ('min','max')}})
    return {'date':day.isoformat(),'publication_kst':dt.datetime.combine(day,dt.time(7),KST).isoformat(),
            'forecast':rows[:9],'forecast_table':rows,'previous_weighted':previous,'previous_observations':previous_cities,
            'morning_observation_coverage':{c:meta for c,v,meta in obs},'weights':WEIGHTS,
            'short_issue_kst':issue,'mid_issue_kst':issued.strftime('%Y%m%d%H'),
            'status':'automatic','automatic_generation':True}

def fetch_image(kind,cutoff,destination):
    if kind=='radar':
        return fetch_radar_image(cutoff,destination)
    origin='https://www.weather.go.kr'
    params={'mapType':'img','tm':cutoff.strftime('%Y.%m.%d.%H:%M'),'itv':'0.5','leaflet':'0','kmap':'0'}
    if kind=='satellite':
        path='/w/wnuri-img/rest/sat/images/gk2a.do';params.update(area='ko020lc',data='rgb-s-daynight')
    else:
        path='/w/wnuri-img/rest/radar/cmp/images.do';params.update(area='KWK',data='pop',itv='5')
    try:
        with urlopen(origin+path+'?'+urlencode(params),timeout=25) as response:rows=json.load(response)
        candidates=[]
        for row in rows:
            tm=dt.datetime.strptime(row['tm'],'%Y%m%d%H%M').replace(tzinfo=KST)
            url=urljoin(origin,row['url'])
            if cutoff-dt.timedelta(hours=1)<=tm<=cutoff and urlparse(url).netloc=='www.weather.go.kr':candidates.append((tm,url))
        if not candidates:raise ValueError('No image at report cutoff')
        tm,url=max(candidates)
        with urlopen(url,timeout=30) as response:body=response.read(12_000_001)
        if len(body)>12_000_000:raise ValueError('Image too large')
        from PIL import Image
        image=Image.open(io.BytesIO(body));image.load();image.convert('RGB').save(destination)
        return {'time':tm.isoformat(),'url':url,'available':True}
    except Exception:
        return {'available':False,'reason':'Image unavailable at 07 KST cutoff'}


def fetch_radar_image(cutoff,destination):
    """KMA HSR graphic including map and rainfall-rate legend; never log authKey."""
    endpoint='https://apihub-pub.kma.go.kr/api/typ03/cgi/rdr/nph-rdr_cmp1_img'
    params=dict(tm=cutoff.strftime('%Y%m%d%H%M'),cmp='HSR',qcd='HSLP',obs='ECHD',
                color='C4',aws=0,acc='',map='HR',grid=2,legend=1,size=600,itv=5,
                zoom_level=0,zoom_x='0000000',zoom_y='0000000',gov='')
    try:
        url=endpoint+'?'+urlencode(dict(params,authKey=os.environ['KMA_AUTH_KEY']))
        with urlopen(url,timeout=20 if minute else 45) as response:body=response.read(12_000_001)
        if len(body)>12_000_000:raise ValueError('Oversized radar image')
        from PIL import Image
        im=Image.open(io.BytesIO(body));im.load()
        if min(im.size)<500:raise ValueError('Unexpected radar graphic size')
        im.convert('RGB').save(destination)
        return dict(available=True,time=cutoff.isoformat(),url=endpoint,
                    parameters=params,product='HSR graphic with map and mm/h legend')
    except Exception:
        return dict(available=False,reason='KMA HSR graphic unavailable at report cutoff')
