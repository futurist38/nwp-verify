"""07 KST energy report inputs. Missing required temperatures stop publication."""
import csv, http.client, io, json, os, threading, time, datetime as dt
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlparse
from urllib.request import urlopen
from zoneinfo import ZoneInfo

try:
    from .mid_cycle import FIRST_ISSUE, latest_issue
except ImportError:  # standalone energy_runtime scripts
    from mid_cycle import FIRST_ISSUE, latest_issue

KST=ZoneInfo('Asia/Seoul')
WEIGHTS={'서울':.4376,'인천':.0558,'수원':.0448,'원주':.0306,'대전':.0633,'대구':.0838,'광주':.0647,'부산':.2194}
REGS=dict(zip(WEIGHTS,['11B10101','11B20201','11B20601','11D10401','11C20401','11H10701','11F20501','11H20201']))
LAND_REGS={**REGS,'강릉':'11D20501','청주':'11C10301','전주':'11F10201','제주':'11G00201'}
STATIONS=dict(zip(WEIGHTS,[108,112,119,114,133,143,156,159]))
REGIONS=dict(zip(WEIGHTS,['11B00000','11B00000','11B00000','11D10000','11C20000','11H10000','11F20000','11H20000']))
HOST='https://apihub-pub.kma.go.kr'
_TLS=threading.local()


class _ConnectFailure(OSError):
    pass


def _close_conn():
    conn=getattr(_TLS,'conn',None)
    _TLS.conn=None
    _TLS.target=None
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def _fetch_bytes(host_url, path_with_query, connect_timeout=10, read_timeout=45, max_bytes=None):
    """Thread-local keep-alive HTTPS GET; never include query/authKey in raised messages."""
    parsed=urlparse(host_url)
    host=parsed.hostname
    port=parsed.port or 443
    for reuse_try in range(2):
        conn=getattr(_TLS,'conn',None)
        reused=(conn is not None and conn.sock is not None
                and getattr(_TLS,'target',None)==(host,port))
        if not reused:
            _close_conn()
            conn=http.client.HTTPSConnection(host,port,timeout=connect_timeout)
            try:
                conn.connect()
            except Exception as exc:
                _close_conn()
                raise _ConnectFailure(type(exc).__name__) from None
            _TLS.conn=conn
            _TLS.target=(host,port)
        try:
            conn.sock.settimeout(read_timeout)
            conn.request('GET',path_with_query,headers={
                'Connection':'keep-alive',
                'User-Agent':'nwp-verify-energy/1.0',
            })
            resp=conn.getresponse()
            body=resp.read() if max_bytes is None else resp.read(max_bytes)
            if (max_bytes is not None and len(body)>=max_bytes) or resp.will_close:
                _close_conn()
            if resp.status>=400:
                raise RuntimeError(f'HTTP {resp.status}')
            return body
        except (http.client.RemoteDisconnected,ConnectionResetError,BrokenPipeError):
            _close_conn()
            if reused and reuse_try==0:
                continue
            raise
        except Exception:
            _close_conn()
            raise


def request(path,params):
    query=dict(params,authKey=os.environ['KMA_AUTH_KEY'].strip())
    minute=path.endswith('/nph-aws2_min')
    # Minute read timeouts subdivide in the caller, while fast connect/5xx failures retry once here.
    attempts=2 if minute else 4
    for attempt in range(attempts):
        try:
            body=_fetch_bytes(HOST,path+'?'+urlencode(query),connect_timeout=10,read_timeout=45)
            is_json=body.lstrip().startswith((b'{',b'['))
            text=body.decode('utf-8',errors='replace') if is_json else body.decode('cp949',errors='replace')
            if is_json and path.startswith('/api/typ01/'):
                raise RuntimeError('API error JSON')
            return text
        except Exception as exc:
            reason=str(exc) if isinstance(exc,RuntimeError) and str(exc).startswith(('HTTP ','API ')) else (
                f'connect:{exc}' if isinstance(exc,_ConnectFailure) else type(exc).__name__
            )
            fast_failure=isinstance(exc,(_ConnectFailure,RuntimeError))
            if attempt+1==attempts or (minute and not fast_failure):
                raise RuntimeError(f'KMA request failed: {path} ({reason})') from None
            time.sleep(2**attempt)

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

def _minute_quality(points, day, confirmed=()):
    """Check continuity; never manufacture temperatures for absent minutes."""
    base=dt.datetime.combine(day,dt.time(0))
    expected=[(base+dt.timedelta(minutes=i)).strftime('%Y%m%d%H%M') for i in range(421)]
    confirmed_set=set(confirmed)
    run=longest=unconfirmed_run=unconfirmed_longest=0
    for tm in expected:
        if tm in points:
            run=unconfirmed_run=0
        else:
            run+=1
            longest=max(longest,run)
            if tm in confirmed_set:
                unconfirmed_run=0
            else:
                unconfirmed_run+=1
                unconfirmed_longest=max(unconfirmed_longest,unconfirmed_run)
    first=min(points) if points else None
    last=max(points) if points else None
    date=day.strftime('%Y%m%d')
    # Unfetched/unconfirmed gaps stay capped at 10 min; KMA #7777END-confirmed sensor gaps may span up to the 400/421 budget (21 min).
    valid=(len(points)>=400 and first is not None and first<=date+'0005'
           and last>=date+'0650' and longest<=21 and unconfirmed_longest<=10)
    meta={'first':first,'last':last,'count':len(points),
          'expected':421,'missing':421-len(points),'longest_missing_minutes':longest,
          'quality':'complete' if len(points)==421 else 'partial-validated'}
    if longest>10 and unconfirmed_longest<=10:
        meta['upstream_gap_confirmed']=True
    return valid, meta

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
    confirmed=set(points)
    probes=0

    def fetch(first,last):
        nonlocal probes
        probes+=1
        try:
            raw=request(endpoint,dict(params,tm1=first,tm2=last))
            rows=_parse_minute_rows(raw,city,date,first,last)
        except Exception as exc:
            msg=str(exc)
            reason=msg.rsplit('(',1)[-1].rstrip(')') if msg.startswith('KMA request failed:') and '(' in msg else type(exc).__name__
            print(f'[energy] {city}: {first}-{last} failed ({reason})')
            return False
        points.update((t,v) for t,v in rows.items() if t in allowed)
        if '#7777END' in raw:
            confirmed.update(t for t in times if first<=t<=last)
        if cache and rows:
            try:
                cache.parent.mkdir(parents=True,exist_ok=True)
                tmp=cache.with_suffix('.tmp')
                tmp.write_text(json.dumps(points))
                tmp.replace(cache)
            except OSError:
                print(f'[energy] {city}: observation cache write failed')
        return True

    if not points:
        fetch(start,cutoff)
    # Bound calls even for scattered gaps. Trim each window to its missing span,
    # and progressively subdivide windows that fail with network/CGI timeouts.
    windows=[times[:180],times[180:300],times[300:]]
    for delay in (0,2,5):
        if len(points)==421:
            break
        if (delay and all(t in confirmed for t in times)
                and max((t for t in times if t not in points),default='')<date+'0650'
                and _minute_quality(points,day,confirmed)[0]):
            break
        if delay:
            time.sleep(delay)
        next_windows=[]
        for window in windows:
            missing=[t for t in window if t not in points]
            if not missing:
                continue
            ok=fetch(missing[0],missing[-1])
            if not ok and len(missing)>30:
                step=30 if len(missing)>60 else 15
                span=[t for t in window if missing[0]<=t<=missing[-1]]
                for i in range(0,len(span),step):
                    sub=span[i:i+step]
                    sub_missing=[t for t in sub if t not in points]
                    if sub_missing and not fetch(sub_missing[0],sub_missing[-1]) and len(sub_missing)>15:
                        next_windows.extend(sub[j:j+15] for j in range(0,len(sub),15))
                    else:
                        next_windows.append(sub)
            else:
                next_windows.append(window)
        windows=next_windows
    valid,meta=_minute_quality(points,day,confirmed)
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
    result={c:{} for c in LAND_REGS}; byreg={v:k for k,v in LAND_REGS.items()}
    for row in csv.reader(io.StringIO(raw)):
        f=[v.strip() for v in row]
        if len(f)<17 or f[0] not in byreg or not f[1].startswith(issue):continue
        valid=dt.datetime.strptime(f[2][:12],'%Y%m%d%H%M')
        period='am' if valid.hour<12 else 'pm'
        rec=result[byreg[f[0]]].setdefault(valid.date().isoformat(),{})
        rec[period]={'temperature':None if float(f[12])<=-99 else number(f[12]),'weather':f[16] if f[16] not in ('-99','-','') else None}
    return result

LAND_ENDPOINT='/api/typ01/url/fct_afs_dl.php'

def land_issue_valid(issue):
    try:
        parsed=dt.datetime.strptime(issue,'%Y%m%d%H')
        return len(issue)==10 and parsed.hour in (5,11,17)
    except (TypeError,ValueError):
        return False

def land_complete(data,issue,cities=LAND_REGS):
    """Future days must be complete; already elapsed D+0 fields may be missing."""
    if not land_issue_valid(issue):
        return False
    base=dt.datetime.strptime(issue,'%Y%m%d%H').date()
    try:
        for city in cities:
            for n in range(1,5 if issue.endswith("17") else 4):
                rec=data[city][(base+dt.timedelta(days=n)).isoformat()]
                for period in ('am','pm'):
                    number(rec[period]['temperature'])
                    if not rec[period]['weather']:return False
            if issue.endswith('05'):
                pm=data[city][base.isoformat()]['pm']
                number(pm['temperature'])
                if not pm['weather']:return False
            elif issue.endswith('11'):
                pm=data[city][base.isoformat()]['pm']
                number(pm['temperature'])
                if not pm['weather']:return False
    except (KeyError,ValueError,TypeError,AttributeError):
        return False
    return True

def load_land_archive(root,issue):
    if not root or not land_issue_valid(issue):return None
    try:
        doc=json.loads((Path(root)/'landfcst'/f'{issue}.json').read_text())
        if doc.get('schema')==1 and doc.get('product')=='land' and doc.get('issue')==issue and land_complete(doc['cities'],issue):
            return doc['cities']
    except (OSError,ValueError,KeyError,TypeError,AttributeError):
        pass
    return None

def fetch_land(issue):
    if not land_issue_valid(issue):raise ValueError('Invalid land forecast issue')
    raw=request(LAND_ENDPOINT,{'reg':'','tmfc1':issue,'tmfc2':issue,'disp':1,'help':0})
    return parse_short(raw,issue)

def short_data(issue):
    """Shared official land forecast: immutable archive first, exact issue API second."""
    return load_land_archive(os.getenv('ENERGY_FORECAST_ARCHIVE'),issue) or fetch_land(issue)

def official_row(cities,date,issue,source):
    """Single eight-city weighting and provenance contract for daily forecasts."""
    return {'date':date,'cities':cities,'source':source,'issue':issue,
            **{k:weighted({c:cities[c][k] for c in WEIGHTS}) if all(cities.get(c,{}).get(k) is not None for c in WEIGHTS) else None for k in ('min','max')}}

def land_day(data,city,date,issue):
    rec=data.get(city,{}).get(date,{})
    am,pm=(rec.get(p,{}) for p in ('am','pm'))
    return {'min':am.get('temperature'),'max':pm.get('temperature'),
            'weather':[am.get('weather'),pm.get('weather')],'source':'short',
            'weather_resolution':'half_day','issue_am':issue,'issue_pm':issue,
            'product_am':'land','product_pm':'land'}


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
    short=short_data(issue)
    issued = latest_issue(dt.datetime.combine(day, dt.time(7), KST))
    mid=mid_temperatures(issued)
    with ThreadPoolExecutor(max_workers=2) as pool:
        obs=list(pool.map(lambda c:minute_minimum(c,day),WEIGHTS))
    with ThreadPoolExecutor(max_workers=4) as pool:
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
                rec=land_day(short,c,date,issue)
                lo=todaymin[c] if n==0 else rec['min']
                hi=rec['max']
                texts=rec['weather']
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
                       'weather_resolution':'half_day' if use_short or all(f'wf{lead}{p}' in w for p in ('Am','Pm')) else 'day',
                       'issue_am':issue if use_short else issued.strftime('%Y%m%d%H'),
                       'issue_pm':issue if use_short else issued.strftime('%Y%m%d%H'),
                       'product_am':'land' if use_short else 'mid','product_pm':'land' if use_short else 'mid'}
            if n==0:cities[c].update(min_source='observation',min_observation_period='00:00–07:00 KST')
        rows.append(official_row(cities,date,issue if use_short else issued.strftime('%Y%m%d%H'),'land' if use_short else 'mid'))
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
    path='/api/typ03/cgi/rdr/nph-rdr_cmp1_img'
    endpoint=HOST+path
    params=dict(tm=cutoff.strftime('%Y%m%d%H%M'),cmp='HSR',qcd='HSLP',obs='ECHD',
                color='C4',aws=0,acc='',map='HR',grid=2,legend=1,size=600,itv=5,
                zoom_level=0,zoom_x='0000000',zoom_y='0000000',gov='')
    try:
        query=urlencode(dict(params,authKey=os.environ['KMA_AUTH_KEY'].strip()))
        body=None
        for attempt in range(2):
            try:
                body=_fetch_bytes(HOST,path+'?'+query,connect_timeout=10,read_timeout=45,max_bytes=12_000_001)
                break
            except Exception:
                if attempt==1:raise
                time.sleep(1)
        if len(body)>12_000_000:raise ValueError('Oversized radar image')
        from PIL import Image
        im=Image.open(io.BytesIO(body));im.load()
        if min(im.size)<500:raise ValueError('Unexpected radar graphic size')
        im.convert('RGB').save(destination)
        return dict(available=True,time=cutoff.isoformat(),url=endpoint,
                    parameters=params,product='HSR graphic with map and mm/h legend')
    except Exception as exc:
        print(f'[energy] radar graphic unavailable ({type(exc).__name__})')
        return dict(available=False,reason='KMA HSR graphic unavailable at report cutoff')
