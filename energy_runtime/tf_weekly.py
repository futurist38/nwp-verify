"""Independent Friday/Monday TF weather report; do not modify daily report datasets."""
import argparse, base64, datetime as dt, io, json, os, subprocess, sys, tempfile, time, zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from energy_data import KST, WEIGHTS, REGIONS, weighted, number, mid_temperatures, mid_weather, latest_issue, short_data as official_short_data, land_day, official_row
from build_energy import state_from
from tf_calendar import next_week_issue_day
from energy_layout import ASSETS, ROOT, Image, ImageDraw, font, group, tokens, smoothline, PchipInterpolator, np, RED, BLUE, GOLD

CITIES=list(WEIGHTS)
AREAS={'수도권':['서울','인천','수원'],'강원':['원주'],'충청':['대전'],'영남':['대구','부산'],'호남':['광주']}
DOW='월화수목금토일'
def target_dates(day):
    start=day+dt.timedelta(days=(7-day.weekday())%7)
    return [start+dt.timedelta(days=i) for i in range(5)]

def short_data(issue):
    return official_short_data(issue)

def collect(slot,daily=None):
    stamp=dt.datetime.strptime(slot,'%Y%m%d%H').replace(tzinfo=KST)
    if (stamp.weekday(),stamp.hour) not in [(0,5),(0,8)] and not (stamp.hour==14 and stamp.date()==next_week_issue_day(stamp.date())):
        raise ValueError('not a supported TF issuance')
    dates=target_dates(stamp.date())
    issued=latest_issue(stamp);mid_issue=issued.strftime('%Y%m%d%H')
    land_issue=slot[:8]+('11' if stamp.hour==14 else '05')
    # At 08 the validated daily report supplies the same 05 forecast and 00–07 minimum.
    if stamp.hour==8:
        if daily is None: raise ValueError('08 TF requires validated 07 daily report')
        data=recover_daily_05(land_issue,daily)
        data.update(slot=slot,publication_kst=stamp.isoformat(),generated_kst=dt.datetime.now(KST).isoformat(timespec='seconds'))
        return data
    needs_short=(dates[0]-stamp.date()).days<=3
    land=short_data(land_issue) if needs_short else {}
    prev_issue=(stamp.date()-dt.timedelta(days=1)).strftime('%Y%m%d')+'17'
    prev=short_data(prev_issue) if stamp.hour==5 else {}
    mid=mid_temperatures(issued)
    with ThreadPoolExecutor(max_workers=4) as pool:
        weather=dict(pool.map(lambda r:mid_weather(r,issued),sorted(set(REGIONS.values()))))
    rows=[];used=set()
    for date in dates:
        ds=date.isoformat();lead=(date-issued.date()).days;use_short=(date-stamp.date()).days<=3;cities={}
        for c in CITIES:
            if use_short:
                item=land_day(land,c,ds,land_issue)
                if stamp.hour==5 and date==stamp.date() and item['min'] is None:
                    earlier=land_day(prev,c,ds,prev_issue)
                    item.update(min=earlier['min'],min_source='previous_land_forecast',min_issue=prev_issue)
                    if not item['weather'][0]:
                        item['weather'][0]=earlier['weather'][0]
                        item['issue_am']=prev_issue
                used.add(land_issue)
            else:
                rec=mid[c].get(ds,{});w=weather[REGIONS[c]]
                item={'min':rec.get('min'),'max':rec.get('max'),
                      'weather':[w.get(f'wf{lead}{p}',w.get(f'wf{lead}')) for p in ('Am','Pm')],
                      'source':'mid','weather_resolution':'half_day' if all(f'wf{lead}{p}' in w for p in ('Am','Pm')) else 'day',
                      'issue_am':mid_issue,'issue_pm':mid_issue,'product_am':'mid','product_pm':'mid'}
            if item['min'] is None or item['max'] is None or not all(item['weather']):
                raise ValueError(f'incomplete {c} {ds} ({land_issue})')
            cities[c]=item
        rows.append(official_row(cities,ds,land_issue if use_short else mid_issue,'land' if use_short else 'mid'))
    normals=json.loads((ROOT/'energy_normals.json').read_text())
    print('TF short issues: '+(','.join(sorted(used)) or '없음(중기만 사용)'),flush=True)
    return {'date':stamp.date().isoformat(),'slot':slot,'publication_kst':stamp.isoformat(),'generated_kst':dt.datetime.now(KST).isoformat(timespec='seconds'),'short_issue_kst':max(used,default=None),'short_issues_kst':sorted(used) or [None],'mid_issue_kst':mid_issue,'forecast':rows,'forecast_table':rows,'weights':WEIGHTS,'normals':[normals[d.strftime('%m-%d')] for d in dates],'automatic_generation':True,**({'minimum_note':'당일 최저기온은 전일 17시 육상예보 잠정값 (08시본에서 관측 확정)'} if stamp.hour==5 else {})}

def recover_daily_05(slot,daily):
    """Recover an exact Monday 05 issuance from the validated 07 daily report.
    Only the already observed same-day minimum is not a forecast; mark it explicitly.
    """
    stamp=dt.datetime.strptime(slot,'%Y%m%d%H').replace(tzinfo=KST)
    if (stamp.weekday(),stamp.hour)!=(0,5) or daily.get('date')!=stamp.date().isoformat() or daily.get('short_issue_kst')!=slot or not daily.get('automatic_generation'):
        raise ValueError('daily report is not the requested Monday 05 issue')
    mid_issue=latest_issue(stamp).strftime('%Y%m%d%H')
    if daily.get('mid_issue_kst')!=mid_issue or daily.get('weights')!=WEIGHTS:
        raise ValueError('daily source issue or weights mismatch')
    dates=target_dates(stamp.date());source_rows={r['date']:r for r in daily['forecast_table']}
    rows=[]
    for i,date in enumerate(dates):
        ds=date.isoformat();raw=source_rows[ds];cities={}
        for c in CITIES:
            item=raw['cities'][c];source='short' if i<4 else 'mid';issue=slot if i<4 else mid_issue
            if item['source']!=source or len(item['weather'])!=2 or not all(item['weather']):
                raise ValueError(f'incomplete daily source {c} {ds}')
            record=dict(item,min=number(item['min']),max=number(item['max']),issue_am=issue,issue_pm=issue,product_am='land' if i<4 else 'mid',product_pm='land' if i<4 else 'mid')
            if i==0:
                coverage=daily['morning_observation_coverage'][c]
                if coverage.get('quality') not in ('complete','partial-validated') or coverage.get('count',0)<400 or coverage.get('expected')!=421:
                    raise ValueError('unvalidated morning observation '+c)
                record.update(min_source='observation',min_observation_period='00:00–07:00 KST')
            cities[c]=record
        rows.append(official_row(cities,ds,slot if i<4 else mid_issue,'land' if i<4 else 'mid'))
    normals=daily['normals'][:5]
    if len(normals)!=5:raise ValueError('daily normals incomplete')
    return {'date':stamp.date().isoformat(),'slot':slot,'publication_kst':stamp.isoformat(),'generated_kst':dt.datetime.now(KST).isoformat(timespec='seconds'),'short_issue_kst':slot,'short_issues_kst':[slot],'mid_issue_kst':mid_issue,'forecast':rows,'forecast_table':rows,'weights':WEIGHTS,'normals':normals,'automatic_generation':True,'recovery_source':'daily_07','daily_source_generated_kst':daily.get('generated_kst'),'minimum_note':'당일 최저기온은 00~07시 관측 최저기온 사용'}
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
    W,H=1920,620; x0=146;cw=(W-x0)/5;xs=[x0+cw*(i+.5) for i in range(5)]
    im=Image.new('RGB',(W,H),'white');d=ImageDraw.Draw(im);labels=[];groups=[];annotations=[]
    def label(x,y,s,size=30,color='black',anchor='mm'):
        labels.append(dict(x=float(x),y=float(y),text=s,size=size,color=color,anchor=anchor,bold=True))
    def uri(raw):return 'data:image/png;base64,'+base64.b64encode(raw).decode()
    d.rectangle((0,61,x0-1,H-1),fill='#f8bd8a')
    for y in (1,61,182,H-2):d.line((0,y,W,y),fill='#171717',width=3)
    for i in range(5):
        x=round(x0+i*cw)
        for y in range(3,182,6):d.line((x,y,x,y+2),fill='#aaaaaa',width=1)
    for y in range(184,H-2,6):d.line((x0,y,x0,y+2),fill='#aaaaaa',width=1)
    label(x0/2,103,'기상',35);label(x0/2,145,'개황',35);label(x0/2,400,'기온',35)
    for i,(r,cx) in enumerate(zip(rows,xs)):
        date=dt.date.fromisoformat(r['date'])
        label(cx,32,f'{date.month}/{date.day}({DOW[date.weekday()]})',35,'#ff0000' if (date.month,date.day) in [(12,25),(1,1),(3,1),(5,5),(6,6),(8,15),(10,3),(10,9)] else '#111111')
        states=[];exceptions=[];precips=set();exception_periods=set()
        for p in range(2):
            texts={c:r['cities'][c]['weather'][p] for c in CITIES}
            parsed={c:state_from(t) for c,t in texts.items()}
            common=state_from(Counter(texts.values()).most_common(1)[0][0])
            sky=Counter(s['sky'] for s in parsed.values())
            if not common['precip'] and sky['clear']>=3 and sky['cloudy']+sky['sun_cloud_b']>=3:
                common=dict(common,sky='sun_cloud_b')
            states.append(common)
            for area,cs in AREAS.items():
                if any(parsed[c]['precip'] for c in cs) and not common['precip']:
                    exception_periods.add(p);exceptions.append(area);precips.update(parsed[c]['precip'] for c in cs if parsed[c]['precip'])
        layer=Image.new('RGBA',im.size)
        note=None
        if exceptions:
            precip='눈비' if any('snow_rain' in p for p in precips) or ('rain' in precips and 'snow' in precips) else '눈' if 'snow' in precips else '비'
            note=precip+' '+'·'.join(dict.fromkeys(exceptions))
        # Center the weather group normally; anchor regional notes below the
        # affected AM/PM symbol, even across the horizontal section boundary.
        nw=min(152,max(88,d.textlength(note,font=font(24))+16)) if note else 0
        size=82; maxwidth=cw-22
        group(layer,states,cx,122,maxwidth=maxwidth,size=size,tag=f'day{i}')
        bbox=layer.getbbox();b=io.BytesIO();layer.crop(bbox).save(b,format='PNG')
        groups.append(dict(id=f'day{i}',x=bbox[0],y=bbox[1],w=bbox[2]-bbox[0],h=bbox[3]-bbox[1],src=uri(b.getvalue())))
        if note:
            ts=tokens(states)
            widths=[size*(.38 if t['kind']=='arrow' else 1.86 if t['parentheses'] else 1) for t in ts]
            gap=size*.06; total=sum(widths)+gap*(len(ts)-1)
            scale=min(1,maxwidth/total);left=cx-total*scale/2
            centers=[]
            for t,w in zip(ts,widths):
                if t['kind']!='arrow':centers.append(left+size*scale/2)
                left+=(w+gap)*scale
            anchor=centers[0] if 0 in exception_periods else centers[-1]
            nx=max(cx-cw/2+4,min(anchor-nw/2,cx+cw/2-nw-4))
            annotations.append(dict(id=f'local-{i}',text=note,x=float(nx),y=164,w=float(nw),h=42))
    # Reference layout: compact legend inside the graph; no title, footnote or summary in the raster.
    for x,color,s in [(750,'#f1d9d9','최고기온 평년범위'),(1049,'#d9e4f0','최저기온 평년범위')]:
        d.rectangle((x,209,x+40,225),fill=color);label(x+49,218,s,28,'#444444','lm')
    for x,color,s in [(1350,'#0074bf','최저기온'),(1535,'#ff0000','최고기온')]:
        d.line((x,218,x+35,218),fill=color,width=6);d.ellipse((x+11,211,x+25,225),fill=color);label(x+44,218,s,28,'#444444','lm')
    vals=[r[k] for r in rows for k in ('min','max')]+[n[k][v] for n in norms for k in ('min','max') for v in ('upper','lower')]
    vmin=min(vals)-.3;vmax=max(vals)+.3
    def yy(v):return 566-(v-vmin)/(vmax-vmin)*276
    grid=np.linspace(0,4,201);xx=[xs[0]+g*cw for g in grid]
    for k,color in [('max','#f1d9d9'),('min','#d9e4f0')]:
        top=PchipInterpolator(np.arange(5),[n[k]['upper'] for n in norms])(grid)
        bottom=PchipInterpolator(np.arange(5),[n[k]['lower'] for n in norms])(grid)
        d.polygon(list(zip(xx,map(yy,top)))+list(zip(xx[::-1],map(yy,bottom[::-1]))),fill=color)
    from PIL import ImageFilter
    for k,color in [('max','#ff0000'),('min','#0074bf')]:
        values=[r[k] for r in rows];curve=PchipInterpolator(np.arange(5),values)(grid)
        pts=list(zip(xx,map(yy,curve)))
        shadow=Image.new('RGBA',im.size);sd=ImageDraw.Draw(shadow)
        sd.line([(x,y+6) for x,y in pts],fill=(0,0,0,85),width=9,joint='curve')
        for cx,v in zip(xs,values):
            y=yy(v)+6;sd.ellipse((cx-11,y-11,cx+11,y+11),fill=(0,0,0,80))
        shadow=shadow.filter(ImageFilter.GaussianBlur(5));im.paste(shadow,(0,0),shadow)
        d.line(pts,fill=color,width=7,joint='curve')
        for cx,v in zip(xs,values):
            y=yy(v);d.ellipse((cx-10,y-10,cx+10,y+10),fill=color)
            label(cx,y+(-29 if k=='max' else 36),f'{v:.1f}',43,color if k=='max' else '#3daac2')
    # A dedicated strip leaves room for the regional notes and curve labels.
    # Use the same unrounded p10/p90 thresholds as the daily report.
    flags=[]
    for i,r in enumerate(rows):
        cold=[k for k in ('min','max') if norms[i][k].get('p10') is not None and r[k]<norms[i][k]['p10']]
        hot=[k for k in ('min','max') if norms[i][k].get('p90') is not None and r[k]>norms[i][k]['p90']]
        for kinds,tone,caption in ((cold,BLUE,'이상저온'),(hot,RED,'이상고온')):
            if not kinds:continue
            flags.append({'date':r['date'],'type':caption,'variables':kinds})
            suffix='(최저·최고)' if len(kinds)==2 else '(최저)' if kinds==['min'] else '(최고)'
            x=xs[i]+(-80 if cold and hot and kinds is cold else 80 if cold and hot else 0)
            label(x,244,caption+suffix,25 if not (cold and hot) else 20,tone)
    data['anomalies']=flags
    dest.mkdir(parents=True,exist_ok=True)
    im.save(dest/'background2.webp',lossless=True)
    editor={'groups':groups,'boundaries':[],'panels':[],'texts':annotations,'labels':labels,'background':'background2.webp','width':W,'height':H,'group_bounds':{'x':x0,'y':63,'w':W-x0,'h':117},'revision':4,'palette':{p.stem:uri(p.read_bytes()) for p in (ASSETS/'icons').glob('*.png')}}
    for g in groups:
        sprite=Image.open(io.BytesIO(base64.b64decode(g['src'].split(',')[1])));im.paste(sprite,(g['x'],g['y']),sprite)
    for t in annotations:
        d.rectangle((t['x'],t['y'],t['x']+t['w'],t['y']+t['h']),fill='white',outline='black',width=2)
        size=25
        while size>15 and d.textlength(t['text'],font=font(size))>t['w']-12:size-=1
        d.text((t['x']+t['w']/2,t['y']+t['h']/2),t['text'],font=font(size),fill='#0653b8',anchor='mm',stroke_width=1)
    for t in labels:d.text((t['x'],t['y']),t['text'],font=font(t['size']),fill=t['color'],anchor=t['anchor'],stroke_width=1)
    im.save(dest/'02.webp',lossless=True)
    (dest/'editor2.json').write_text(json.dumps(editor,ensure_ascii=False),encoding='utf-8')
    (dest/'report.json').write_text(json.dumps(data,ensure_ascii=False),encoding='utf-8')

def publish(dest,slot,replace=False):
    def git(*args,env=None,input=None):return subprocess.check_output(['git',*args],env=env,input=input,text=True).strip()
    for _ in range(5):
        git('fetch','--depth=1','origin','site-data');base=git('rev-parse','FETCH_HEAD')
        if not replace and subprocess.run(['git','cat-file','-e',f'{base}:energy_tf/{slot}/report.json'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0:
            print(f'TF {slot} already published; preserving immutable baseline and retrying mirror',flush=True)
            subprocess.run([sys.executable,'tools/mirror_pages.py'],check=True);return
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
    parser=argparse.ArgumentParser();parser.add_argument('--slot',required=True);parser.add_argument('--publish',action='store_true');parser.add_argument('--rerender',action='store_true');parser.add_argument('--from-daily',action='store_true');parser.add_argument('--out',default='energy_tf_generated');args=parser.parse_args()
    dest=Path(args.out)/args.slot
    stamp=dt.datetime.strptime(args.slot,'%Y%m%d%H').replace(tzinfo=KST)
    if args.from_daily:
        subprocess.run(['git','fetch','--depth=1','origin','site-data'],check=True)
        daily=json.loads(subprocess.check_output(['git','show',f'FETCH_HEAD:energy/{args.slot[:8]}/report.json'],text=True))
        data=recover_daily_05(args.slot,daily)
        render(data,dest)
        if args.publish:publish(dest,args.slot)
        return
    if args.rerender:
        subprocess.run(['git','fetch','--depth=1','origin','site-data'],check=True)
        data=json.loads(subprocess.check_output(['git','show',f'FETCH_HEAD:energy_tf/{args.slot}/report.json'],text=True))
        if data.get('slot')!=args.slot:raise ValueError('stored report slot mismatch')
        render(data,dest)
        if args.publish:publish(dest,args.slot,replace=True)
        return
    def find_daily():
        try:
            subprocess.run(['git','fetch','--depth=1','origin','site-data'],check=True)
            candidate=json.loads(subprocess.check_output(['git','show',f'FETCH_HEAD:energy/{args.slot[:8]}/report.json'],text=True,stderr=subprocess.DEVNULL))
            recover_daily_05(args.slot[:8]+'05',candidate)
            print('Validated archived 05 land forecast available',flush=True)
            return candidate
        except (OSError,ValueError,KeyError,subprocess.CalledProcessError):
            return None
    daily=None
    # Official land issuance may be delayed; retry the exact issue, never substitute grid.
    attempts=12 if dt.datetime.now(KST)<stamp+dt.timedelta(minutes=25) else 5
    for attempt in range(attempts):
        if stamp.hour==8 and daily is None:daily=find_daily()
        try:data=collect(args.slot,daily);break
        except (ValueError,OSError,KeyError,RuntimeError):
            if attempt+1==attempts:raise
            print(f'TF forecast incomplete; retry {attempt+1}/{attempts-1}',flush=True)
            time.sleep(45)
    render(data,dest)
    if args.publish:publish(dest,args.slot)
if __name__=='__main__':main()





