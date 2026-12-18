"""Independent Friday/Monday TF weather report; do not modify daily report datasets."""
import argparse, base64, datetime as dt, io, json, os, subprocess, sys, tempfile, time, zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from energy_data import KST, WEIGHTS, REGIONS, parse_short, request, weighted, mid_temperatures, mid_weather, latest_issue
from build_energy import state_from
from energy_layout import ASSETS, ROOT, Image, ImageDraw, font, group, smoothline, PchipInterpolator, np, RED, BLUE, GOLD

CITIES=list(WEIGHTS)
AREAS={'수도권':['서울','인천','수원'],'강원':['원주'],'충청':['대전'],'영남':['대구','부산'],'호남':['광주']}
DOW='월화수목금토일'
def target_dates(day):
    start=day+dt.timedelta(days=(7-day.weekday())%7)
    return [start+dt.timedelta(days=i) for i in range(5)]

def short_data(issue):
    return parse_short(request('/api/typ01/url/fct_afs_dl.php',{'reg':'','tmfc1':issue,'tmfc2':issue,'disp':1,'help':0}),issue)

# City's ASOS grid, matching the existing vilage_d1 collection.
GRID={'서울':(60,127),'인천':(54,125),'수원':(60,120),'원주':(77,122),'대전':(67,100),'대구':(89,90),'광주':(58,74),'부산':(98,76)}
def grid_periods(items):
    out={}
    for day in sorted({k[:8] for k in items['SKY']}):
        date=dt.datetime.strptime(day,'%Y%m%d').date().isoformat()
        for period,cat in [('am','TMN'),('pm','TMX')]:
            keys=[k for k in items['SKY'] if k.startswith(day) and (int(k[-2:])<12)==(period=='am') and k in items['PTY']]
            temps=[v for k,v in items[cat].items() if k.startswith(day) and -80<=v<=65]
            if not keys or not temps:continue
            sky=Counter(int(items['SKY'][k]) for k in keys).most_common(1)[0][0]
            texts={1:'맑음',3:'구름많음',4:'흐림'}
            if sky not in texts:continue
            precip={int(items['PTY'][k]) for k in keys}
            if not precip.issubset({0,1,2,3,4,5,6,7}):continue
            rain=bool(precip&{1,2,4,5,6});snow=bool(precip&{2,3,4,6,7})
            suffix=' 눈비' if rain and snow else ' 눈' if snow else ' 비' if rain else ''
            out.setdefault(date,{})[period]={'temperature':temps[0],'weather':texts[sky]+suffix}
    return out

def grid_city(city,issue):
    nx,ny=GRID[city];cats=('TMN','TMX','SKY','PTY');items={c:{} for c in cats};page=1;seen=0
    while True:
        data=json.loads(request('/api/typ02/openApi/VilageFcstInfoService_2.0/getVilageFcst',
            {'pageNo':page,'numOfRows':1300,'dataType':'JSON','base_date':issue[:8],'base_time':issue[8:]+'00','nx':nx,'ny':ny}))['response']
        if str(data['header']['resultCode'])!='00':raise ValueError(f'grid issue not available {issue} {city}')
        body=data['body'];batch=body['items']['item']
        for item in batch:
            if item['baseDate']+item['baseTime'][:2]!=issue:raise ValueError('unexpected grid issue')
            cat=item['category']
            if cat in items:
                try:items[cat][item['fcstDate']+item['fcstTime'][:2]]=float(item['fcstValue'])
                except (TypeError,ValueError):pass
        seen+=len(batch)
        if seen>=int(body.get('totalCount',seen)):break
        if not batch or page>=20:raise ValueError('incomplete grid response')
        page+=1
    if not items['SKY'] or not items['PTY']:raise ValueError('empty grid issue')
    return city,grid_periods(items)

def collect(slot):
    stamp=dt.datetime.strptime(slot,'%Y%m%d%H').replace(tzinfo=KST)
    if (stamp.weekday(),stamp.hour) not in [(4,14),(0,5),(0,8)]:
        raise ValueError('not a supported TF issuance')
    dates=target_dates(stamp.date())
    issued=latest_issue(stamp);mid_issue=issued.strftime('%Y%m%d%H')
    # 05/11 land forecasts and 08/14 village forecasts are different products.
    land_issue=slot[:8]+('11' if stamp.hour==14 else '05')
    land=short_data(land_issue)
    if not all(land[c] for c in CITIES):raise ValueError(f'land issue {land_issue} incomplete')
    grid={}
    if stamp.hour in (8,14):
        with ThreadPoolExecutor(max_workers=8) as pool:
            grid=dict(pool.map(lambda city:grid_city(city,slot),CITIES))
        print(f'Grid issue {slot} received for {len(grid)} cities',flush=True)
    mid=mid_temperatures(issued)
    with ThreadPoolExecutor(max_workers=4) as pool:
        weather=dict(pool.map(lambda r:mid_weather(r,issued),sorted(set(REGIONS.values()))))
    rows=[];used=set();earlier=None
    for date in dates:
        ds=date.isoformat();lead=(date-issued.date()).days;use_short=(date-stamp.date()).days<=3;cities={}
        for c in CITIES:
            if use_short:
                values=[];texts=[];sources=[];kinds=[]
                for period in ('am','pm'):
                    item=grid.get(c,{}).get(ds,{}).get(period,{})
                    if item.get('temperature') is not None and item.get('weather'):
                        source=slot;kind='grid'
                    else:
                        item=land[c].get(ds,{}).get(period,{});source=land_issue;kind='land'
                        if stamp.hour==14 and (item.get('temperature') is None or not item.get('weather')):
                            if earlier is None:earlier=short_data(slot[:8]+'05')
                            item=earlier[c].get(ds,{}).get(period,{});source=slot[:8]+'05'
                    values.append(item.get('temperature'));texts.append(item.get('weather'));sources.append(source);kinds.append(kind)
                lo,hi=values;resolution='half_day';used.update(sources)
            else:
                item=mid[c].get(ds,{});lo,hi=item.get('min'),item.get('max')
                w=weather[REGIONS[c]];texts=[w.get(f'wf{lead}{p}',w.get(f'wf{lead}')) for p in ('Am','Pm')]
                sources=[mid_issue,mid_issue];kinds=['mid','mid'];resolution='half_day' if all(f'wf{lead}{p}' in w for p in ('Am','Pm')) else 'day'
            if lo is None or hi is None or not all(texts):raise ValueError(f'incomplete {c} {ds} ({sources})')
            cities[c]={'min':lo,'max':hi,'weather':texts,'source':'short' if use_short else 'mid','weather_resolution':resolution,'issue_am':sources[0],'issue_pm':sources[1],'product_am':kinds[0],'product_pm':kinds[1]}
        rows.append({'date':ds,'cities':cities,**{k:weighted({c:r[k] for c,r in cities.items()}) for k in ('min','max')}})
    if stamp.hour==8 and slot not in used:raise ValueError('08 village issue has no usable TF values')
    normals=json.loads((ROOT/'energy_normals.json').read_text())
    print('TF short issues: '+','.join(sorted(used)),flush=True)
    return {'date':stamp.date().isoformat(),'slot':slot,'publication_kst':stamp.isoformat(),'generated_kst':dt.datetime.now(KST).isoformat(timespec='seconds'),'short_issue_kst':max(used),'short_issues_kst':sorted(used),'mid_issue_kst':mid_issue,'forecast':rows,'forecast_table':rows,'weights':WEIGHTS,'normals':[normals[d.strftime('%m-%d')] for d in dates],'automatic_generation':True}

def summary(rows):
    low=[r['min'] for r in rows]; high=[r['max'] for r in rows]
    delta=high[-1]-high[0]; trend='후반 낮기온 상승 예상' if delta>=2 else '후반 낮기온 하락 예상' if delta<=-2 else '낮기온 큰 변동 없을 전망'
    temp=f'최저 {min(low):.1f}~{max(low):.1f}℃, 최고 {min(high):.1f}~{max(high):.1f}℃, {trend}'
    wet=[]
    for r in rows:
        day=dt.date.fromisoformat(r['date']);areas=[]
        for area,cs in AREAS.items():
            if any(any(any(p in t for p in ('비','눈','소나기')) for t in r['cities'][c]['weather']) for c in cs):areas.append(area)
        if areas:wet.append(f'{DOW[day.weekday()]} '+('전국 곳곳' if len(areas)==5 else '·'.join(areas)) )
    sky=Counter(state_from(t)['sky'] for r in rows for c in CITIES for t in r['cities'][c]['weather']).most_common(1)[0][0]
    main={'clear':'맑은 날씨 우세','sun_cloud_b':'구름많은 날씨 우세','cloudy':'흐린 날씨 우세'}[sky]
    weather=main+(' 예상, '+', '.join(wet)+' 비·눈 가능성' if wet else ' 예상, 8대도시 강수 예보 없음')
    if len(weather)>50:
        days='·'.join(x[0] for x in wet)
        weather=f'{main} 예상, {days}요일 일부 지역 비·눈 가능성'
    return {'temperature':temp,'weather':weather}

def render(data,dest):
    if not ASSETS.exists():
        with zipfile.ZipFile(ROOT/'energy_assets.zip') as z:z.extractall(ASSETS)
    rows=data['forecast']; norms=data['normals']; data['summary']=summary(rows)
    im=Image.new('RGB',(1920,1080),'white');d=ImageDraw.Draw(im);labels=[];groups=[];annotations=[]
    def label(x,y,s,size=30,color='black',anchor='mm'):
        labels.append(dict(x=float(x),y=float(y),text=s,size=size,color=color,anchor=anchor,bold=True))
    def uri(raw):return 'data:image/png;base64,'+base64.b64encode(raw).decode()
    d.rectangle((0,0,1920,87),fill=GOLD);label(960,44,'TF 주간 기상전망',50)
    d.rounded_rectangle((32,108,1888,1030),radius=24,outline='#929292',width=4)
    x0=190;cw=326;xs=[x0+cw*(i+.5) for i in range(5)]
    for y in (225,449,850):d.line((64,y,1820,y),fill='black',width=3)
    for y,t in [(325,'개황'),(640,'기온')]:label(125,y,t,33)
    for i,(r,cx) in enumerate(zip(rows,xs)):
        date=dt.date.fromisoformat(r['date']);label(cx,170,f'{date.month}/{date.day}({DOW[date.weekday()]})',35,RED if (date.month,date.day) in [(12,25),(1,1),(3,1),(5,5),(6,6),(8,15),(10,3),(10,9)] else 'black')
        if i:d.line((x0+i*cw,150,x0+i*cw,449),fill='#bbbbbb',width=2)
        states=[]
        exceptions=[];precips=set()
        for p in range(2):
            texts={c:r['cities'][c]['weather'][p] for c in CITIES}
            common=Counter(texts.values()).most_common(1)[0][0];states.append(state_from(common))
            for area,cs in AREAS.items():
                if any(state_from(texts[c])['precip'] for c in cs) and not state_from(common)['precip']:
                    exceptions.append(area)
                    precips.update(state_from(texts[c])['precip'] for c in cs if state_from(texts[c])['precip'])
        layer=Image.new('RGBA',im.size)
        group(layer,states,cx,315,maxwidth=cw-22,size=112,tag=f'day{i}')
        bbox=layer.getbbox();b=io.BytesIO();layer.crop(bbox).save(b,format='PNG')
        groups.append(dict(id=f'day{i}',x=bbox[0],y=bbox[1],w=bbox[2]-bbox[0],h=bbox[3]-bbox[1],src=uri(b.getvalue())))
        if exceptions:
            precip='눈비' if 'snow_rain_a' in precips or ('rain' in precips and 'snow' in precips) else '눈' if 'snow' in precips else '비'
            note=precip+' · '+'·'.join(dict.fromkeys(exceptions))
            w=min(cw-18,max(100,d.textlength(note,font=font(25))+24))
            annotations.append(dict(id=f'local-{i}',text=note,x=float(cx-w/2),y=384,w=float(w),h=54))
    vals=[r[k] for r in rows for k in ('min','max')]+[n[k][v] for n in norms for k in ('min','max') for v in ('upper','lower')]
    vmin=min(vals)-2;vmax=max(vals)+2
    def yy(v):return 800-(v-vmin)/(vmax-vmin)*285
    for k,color in [('max','#fbe3d3'),('min','#dceaf7')]:
        d.polygon(list(zip(xs,[yy(n[k]['upper']) for n in norms]))+list(zip(xs[::-1],[yy(n[k]['lower']) for n in norms[::-1]])),fill=color)
    for k,color in [('max',RED),('min',BLUE)]:
        values=[r[k] for r in rows];grid=np.linspace(0,4,201);curve=PchipInterpolator(np.arange(5),values)(grid)
        smoothline(im,[(xs[0]+g*cw,yy(v)) for g,v in zip(grid,curve)],color,6)
        for cx,v in zip(xs,values):
            y=yy(v);d.ellipse((cx-7,y-7,cx+7,y+7),fill=color);label(cx,y+(-30 if k=='max' else 30),f'{v:.1f}',34,color)
    label(1790,477,'전국가중(℃) · 채색: 평년범위',22,'#444444','rm')
    # Summary text is editable, not baked into the background.
    for y,k,name in [(900,'temperature','(기온)'),(965,'weather','(개황)')]:
        label(90,y,name,31,'black','lm')
        content=data['summary'][k]
        size=30
        while size>19 and d.textlength(content,font=font(size))>1550:size-=1
        label(235,y,content,size,'black','lm')
    dest.mkdir(parents=True,exist_ok=True)
    im.save(dest/'background2.webp',lossless=True)
    editor={'groups':groups,'boundaries':[],'panels':[],'texts':annotations,'labels':labels,'background':'background2.webp','width':1920,'height':1080,'revision':1,'palette':{p.stem:uri(p.read_bytes()) for p in (ASSETS/'icons').glob('*.png')}}
    for g in groups:
        sprite=Image.open(io.BytesIO(base64.b64decode(g['src'].split(',')[1])));im.paste(sprite,(g['x'],g['y']),sprite)
    for t in annotations:
        d.rectangle((t['x'],t['y'],t['x']+t['w'],t['y']+t['h']),fill='white',outline='black',width=3)
        size=25
        while size>15 and d.textlength(t['text'],font=font(size))>t['w']-12:size-=1
        d.text((t['x']+t['w']/2,t['y']+t['h']/2),t['text'],font=font(size),fill='#0653b8',anchor='mm',stroke_width=1)
    for t in labels:d.text((t['x'],t['y']),t['text'],font=font(t['size']),fill=t['color'],anchor=t['anchor'],stroke_width=1)
    im.save(dest/'02.webp',lossless=True)
    (dest/'editor2.json').write_text(json.dumps(editor,ensure_ascii=False),encoding='utf-8')
    (dest/'report.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')

def publish(dest,slot):
    def git(*args,env=None,input=None):return subprocess.check_output(['git',*args],env=env,input=input,text=True).strip()
    for _ in range(5):
        git('fetch','--depth=1','origin','site-data');base=git('rev-parse','FETCH_HEAD')
        with tempfile.TemporaryDirectory() as td:
            env=dict(os.environ,GIT_INDEX_FILE=td+'/index');git('read-tree',base,env=env)
            paths=git('ls-tree','-r','--name-only',base,'energy_tf').splitlines();cutoff=(dt.datetime.now(KST).date()-dt.timedelta(days=29)).strftime('%Y%m%d')
            slots={p.split('/')[1] for p in paths if len(p.split('/'))>2 and p.split('/')[1].isdigit()}
            for p in paths:
                parts=p.split('/')
                if len(parts)>2 and parts[1].isdigit() and parts[1][:8]<cutoff:git('update-index','--force-remove',p,env=env)
            def put(path,sha):git('update-index','--add','--cacheinfo','100644',sha,path,env=env)
            for p in dest.iterdir():
                if p.is_file():put('energy_tf/'+slot+'/'+p.name,git('hash-object','-w',str(p)))
            # Both Friday and Monday versions are immutable baselines keyed by exact issue.
            slots.add(slot);manifest={'dates':sorted((s for s in slots if s[:8]>=cutoff),reverse=True),'updated_kst':dt.datetime.now(KST).isoformat(),'automatic_generation':True}
            put('energy_tf/index.json',git('hash-object','-w','--stdin',input=json.dumps(manifest)))
            for path in ('energy-weather-tf.html','energy-weather.html','energy-weather.js','inline-edit.js','energy-shared.js'):
                put(path,git('hash-object','-w','site/'+path))
            tree=git('write-tree',env=env);commit=git('commit-tree',tree,'-m','TF weekly weather '+slot)
            if subprocess.run(['git','push',f'--force-with-lease=refs/heads/site-data:{base}','origin',commit+':refs/heads/site-data']).returncode==0:
                subprocess.run([sys.executable,'tools/mirror_pages.py'],check=True);return
    raise RuntimeError('TF publication conflict')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--slot',required=True);parser.add_argument('--publish',action='store_true');parser.add_argument('--out',default='energy_tf_generated');args=parser.parse_args()
    dest=Path(args.out)/args.slot
    stamp=dt.datetime.strptime(args.slot,'%Y%m%d%H').replace(tzinfo=KST)
    # Village issuance is normally exposed around +15 min; keep trying during the live window.
    attempts=12 if dt.datetime.now(KST)<stamp+dt.timedelta(minutes=25) else 5
    for attempt in range(attempts):
        try:data=collect(args.slot);break
        except (ValueError,OSError,KeyError,RuntimeError):
            if attempt+1==attempts:raise
            print(f'TF forecast incomplete; retry {attempt+1}/{attempts-1}',flush=True)
            time.sleep(45)
    render(data,dest)
    if args.publish:publish(dest,args.slot)
if __name__=='__main__':main()
