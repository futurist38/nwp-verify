/* 발표 시점 A/B의 같은 대상일 비교. 외부 라이브러리 없이 동작. */
(function (root) {
  "use strict";
  const CITIES = root.WeatherOverview?.CITIES || root.WeatherCities || [["서울",108],["인천",112],["수원",119],["원주",114],["강릉",105],["대전",133],["청주",131],["전주",146],["광주",156],["대구",143],["부산",159],["제주",184]].map(([name,stn])=>({name,stn,reference:name==="강릉"}));
  const cityLabel = c => c === "강릉" ? "강릉 · 참조" : c;
  const COLORS = {same: "#ffffff", clear: "#fff6d5", partly: "#ebedef", overcast: "#cbd0d6", rain: "#dceffc"};
  const finite = v => typeof v === "number" && Number.isFinite(v);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
  const dayLabel = d => `${d.slice(4,6)}/${d.slice(6,8)}`;
  const stamp = s => s ? `${s.slice(0,4)}-${s.slice(4,6)}-${s.slice(6,8)} ${s.slice(8,10)}시` : "자료 없음";
  const dateKey = d => d.toISOString().slice(0,10).replace(/-/g, "");
  const asDate = d => new Date(`${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6,8)}T00:00:00Z`);
  const offsetDay = (d, n) => { const t = asDate(d); t.setUTCDate(t.getUTCDate()+n); return dateKey(t); };
  const kstToday = () => dateKey(new Date(Date.now()+9*3600000));
  const lastFriday = d => { const w=asDate(d).getUTCDay(); return offsetDay(d, -((w+2)%7 || 7)); };
  function range(a, b) { const out=[]; for(let d=a;d<=b;d=offsetDay(d,1)) out.push(d); return out; }
  function selectEntries(entries, cutoff) {
    // Select one issue per product globally, before looking at a city's records.
    // Missing cities/metrics must not cause a search through older stored issues.
    const list = entries.filter(e => e.issue <= cutoff).sort((a,b)=>b.issue.localeCompare(a.issue));
    return [list.find(e=>e.kind==="short"),list.find(e=>e.kind==="mid")].filter(Boolean);
  }
  function defaultPair(entries) {
    const short=[...new Set(entries.filter(e=>e.kind==="short").map(e=>e.issue))].sort();
    const evening=entries.filter(e=>e.kind==="mid" && e.issue>="2026112618" && e.issue.endsWith("18"))
      .map(e=>e.issue).sort().at(-1);
    if (evening && short.length && evening>short.at(-1)) return {latest:evening,previous:short.at(-1)};
    const refs=short.length?short:[...new Set(entries.map(e=>e.issue))].sort();
    return {latest:refs.at(-1)||null,previous:refs.at(-2)||null};
  }
  function sampleStep(hourly, day) {
    const keys=Object.keys(hourly||{}).filter(k=>k.startsWith(day)&&k.length===10).sort();
    return keys.length===8 && keys.every((k,i)=>k===day+String(i*3).padStart(2,"0")) ? 3 : 1;
  }
  function midnightTail(doc, day) {
    const records=Object.values(doc?.cities||{}).map(days=>days[day]).filter(Boolean);
    // A trailing 00h point belongs to the hourly timeline, not to daily coverage.
    // Require the preceding evening and no daily products across the entire issue;
    // missing cities or individual metrics must not trigger a fallback.
    return records.length>0 && records.some(r=>r.hourly?.[day+"00"]) &&
      records.every(r=>!["tmin","tmax","wx_am","wx_pm","wx_day"].some(k=>r[k]) &&
        Object.keys(r.hourly||{}).every(k=>k===day+"00")) &&
      Object.values(doc.cities).some(days=>["21","23"].some(h=>days[offsetDay(day,-1)]?.hourly?.[offsetDay(day,-1)+h]));
  }
  function assemble(docs, city) {
    // Guard this boundary too: callers may supply more than one archived issue.
    const ordered = [...docs].sort((a,b)=>b.issue.localeCompare(a.issue));
    const short = ordered.find(d=>d.kind==="short"), mid = ordered.find(d=>d.kind==="mid");
    const daysOf = d => Object.values(d?.cities||{}).flatMap(records=>Object.keys(records));
    const shortDays = new Set(daysOf(short));
    const lastShortDay=[...shortDays].sort().at(-1);
    const tail=lastShortDay && midnightTail(short,lastShortDay) ? lastShortDay : null;
    const midDays=new Set(daysOf(mid));
    const dates = [...new Set([...shortDays,...daysOf(mid)])].sort();
    const output={};
    for(const day of dates) {
      // Keep the short/medium horizon bridge, not a fallback for a missing city,
      // metric, or hour inside the latest short issue's coverage.
      const d = shortDays.has(day) && !(day===tail && midDays.has(day)) ? short : mid;
      const r = d?.cities?.[city]?.[day];
      const shortRecord=short?.cities?.[city]?.[day];
      if(!r && !shortRecord) continue;
      const get = field => r?.[field] ? {...r[field],issue:d.issue,kind:d.kind} : null;
      const wx = {am:get("wx_am"),pm:get("wx_pm"),day:null};
      if(!wx.am && !wx.pm && d?.kind==="mid") wx.day=get("wx_day");
      const hourly={};
      const step=sampleStep(shortRecord?.hourly,day);
      for(const [key,h] of Object.entries(shortRecord?.hourly||{})) {
        hourly[key]={...h,issue:short.issue,kind:"short",basis:step===3?"TMP3":"TMP1",step_hours:step,
          wx:h.wx?{...h.wx,issue:short.issue,kind:"short"}:null};
      }
      output[day]={tmin:get("tmin"),tmax:get("tmax"),wx,hourly};
    }
    return output;
  }
  function compareWeather(a, b) {
    a=a?.wx||{}; b=b?.wx||{};
    const segment = (slot, before, after, resolution=false) => ({slot,a:before,b:after,
      state:resolution ? "resolution" : !before||!after ? "missing" : before.key===after.key ? "same":"changed",
      color:!resolution && before && after ? (before.key===after.key ? COLORS.same : COLORS[after.code]) : null});
    if(a.day || b.day) return [segment("day",a.day,b.day,Boolean((a.day && (b.am||b.pm)) || (b.day && (a.am||a.pm))))];
    return [segment("am",a.am,b.am),segment("pm",a.pm,b.pm)];
  }
  const delta = (a,b) => finite(a?.value)&&finite(b?.value) ? Math.round((b.value-a.value)*10)/10 : null;
  const bounds = r => r?.basis==="MID" && finite(r.value) && finite(r.lower) && finite(r.upper) && r.lower<=r.value && r.value<=r.upper ? {lower:r.lower,upper:r.upper}:null;
  function hourlySlots(a,b,days) {
    return days.flatMap(d=>Array.from({length:24},(_,h)=>{const key=d+String(h).padStart(2,"0");
      return {key,a:a[d]?.hourly?.[key]||null,b:b[d]?.hourly?.[key]||null};}));
  }
  function hourlyPath(slots,side,x,y) {
    let path="",previous=null;
    slots.forEach((s,i)=>{
      const h=s[side],v=h?.temp;
      if(!finite(v)) return;
      const connected=previous && i-previous.i===(previous.h.step_hours||1) && h.issue===previous.h.issue;
      path+=`${connected?"L":"M"}${x(i)},${y(v)} `;
      previous={i,h};
    });
    return path;
  }
  const api={CITIES,COLORS,defaultPair,selectEntries,assemble,compareWeather,delta,lastFriday,range,bounds,hourlySlots,hourlyPath};
  if(typeof module!=="undefined" && module.exports) module.exports=api;
  if(!root.document) return;

  const $=id=>document.getElementById("fc-"+id);
  let index, refs=[], records={a:{},b:{}}, available=[], selected="", selectedHour="", serial=0, initialized=false, priorMissing=false;
  const cache=new Map();
  async function json(url) {
    const r=await fetch(url,{cache:"no-cache"});
    if(!r.ok) throw new Error(`자료 요청 실패 (${r.status})`);
    return r.json();
  }
  async function load(e) {
    const key=e.file+"?v="+e.rev;
    if(!cache.has(key)) cache.set(key,json("forecast_compare/"+key).catch(err=>{cache.delete(key);throw err;}));
    return cache.get(key);
  }
  function options(el, values, format, want) {
    el.innerHTML=values.map(v=>`<option value="${esc(v)}">${esc(format(v))}</option>`).join("");
    if(values.includes(want)) el.value=want;
  }
  const refValue = side => $(side+"-date").value+$(side+"-time").value;
  function fillTimes(side, want) {
    const times=refs.filter(r=>r.startsWith($(side+"-date").value)).map(r=>r.slice(8));
    options($(side+"-time"),times,t=>`${t}시 기준`,times.includes(want)?want:times.at(-1));
  }
  function setRef(side, ref) {
    $(side+"-date").value=ref.slice(0,8); fillTimes(side,ref.slice(8));
  }
  function preset(mode) {
    const today=kstToday(), todayRefs=refs.filter(r=>r.startsWith(today));
    if(!todayRefs.length) { $("status").textContent="오늘 저장된 예보가 없습니다. 날짜 목록에서 저장된 시점을 선택해 주세요.";return; }
    const b=todayRefs.at(-1), ad=mode==="friday"?lastFriday(today):offsetDay(today,-1);
    const ar=refs.filter(r=>r.startsWith(ad) && r.slice(8)<=b.slice(8));
    if(!ar.length) { $("status").textContent=`${dayLabel(ad)}에 선택 가능한 예보가 없습니다.`; return; }
    priorMissing=false;setRef("a",ar.at(-1));setRef("b",b);update(true);
  }
  function source(rec) {
    if(!rec) return "자료 없음";
    const basis={TMN:"공식 최저",TMX:"공식 최고",TMP24:"24시간 기온 극값",TMP1:"시간별 예보",TMP3:"3시간 간격 예보",MID:"공식 일 기온"}[rec.basis]||rec.basis;
    return `${rec.kind==="short"?"동네예보":"중기"} ${stamp(rec.issue)} · ${basis}`;
  }
  const temp = r => finite(r?.value)?`${r.value.toFixed(1).replace(/\.0$/, "")}℃`:"—";
  const deltaText = (a,b) => {const v=delta(a,b);return v===null?"비교 불가":v===0?"유지":`${v>0?"+":""}${v.toFixed(1).replace(/\.0$/, "")}℃`;};
  function wxText(w) {return w?.label||"자료 없음";}
  function labelState(s) {return s.state==="same"?"유지":s.state==="changed"?"변경":s.state==="resolution"?"일/오전·오후 단위 다름":"비교 자료 없음";}
  function rangeText(r) {const b=bounds(r);return r?.basis!=="MID"?"":b?` · 예보 범위 ${b.lower}~${b.upper}℃`:" · 범위 자료 없음";}
  function showDetails(day) {
    selected=day;
    document.querySelectorAll("#fc-timeline [data-day]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.day===day)));
    const a=records.a[day]||{}, b=records.b[day]||{};
    let out=`<h3>${esc(dayLabel(day))} 상세 · ${esc(cityLabel($("city").value))}</h3><div class="fc-details-grid">`;
    for(const [key,name,cls] of [["tmax","최고기온","max"],["tmin","최저기온","min"]]) {
      out+=`<div class="fc-detail"><strong class="fc-${cls}">${name}</strong><div class="fc-values">${temp(a[key])} → ${temp(b[key])} <b>${deltaText(a[key],b[key])}</b></div><p>A ${esc(source(a[key])+rangeText(a[key]))}</p><p>B ${esc(source(b[key])+rangeText(b[key]))}</p></div>`;
    }
    out+="</div>";
    for(const s of compareWeather(a,b)) {
      const before=s.state==="resolution"?(a.wx?.day?wxText(a.wx.day):`오전 ${wxText(a.wx?.am)} / 오후 ${wxText(a.wx?.pm)}`):wxText(s.a);
      const after=s.state==="resolution"?(b.wx?.day?wxText(b.wx.day):`오전 ${wxText(b.wx?.am)} / 오후 ${wxText(b.wx?.pm)}`):wxText(s.b);
      const sourceText=w=>w?`${source(w)}${w.pop!==null ? ` · 강수확률 ${w.pop}%` : ""}`:"자료 없음";
      const sources=(r,w)=>s.state==="resolution"?[r.wx?.day,r.wx?.am,r.wx?.pm].filter(Boolean).map(sourceText).join(" / "):sourceText(w);
      out+=`<div class="fc-weather-detail" style="background:${s.color||"#f6f7f9"}"><strong>${s.slot==="am"?"오전":s.slot==="pm"?"오후":"하루"} · ${labelState(s)}</strong><span>${esc(before)} → ${esc(after)}</span><small>A ${esc(sources(a,s.a))}<br>B ${esc(sources(b,s.b))}</small></div>`;
    }
    $("detail").innerHTML=out;
    renderHourly(day);
  }

  function renderHourly(wanted) {
    const days=range($("start").value,$("end").value);
    const covered=days.filter(d=>Object.keys(records.a[d]?.hourly||{}).length || Object.keys(records.b[d]?.hourly||{}).length);
    $("hourly").hidden=false;
    const choices=["all",...new Set([...covered,...(days.includes(wanted)?[wanted]:[])])].sort((a,b)=>a==="all"?-1:b==="all"?1:a.localeCompare(b));
    options($("hourly-day"),choices,d=>d==="all"?"시간자료 있는 전체 기간":dayLabel(d)+(covered.includes(d)?"":" · 시간자료 없음"),choices.includes(wanted)?wanted:covered[0]||"all");
    $("hourly-day").onchange=()=>renderHourly($("hourly-day").value);
    const picked=$("hourly-day").value;
    const visible=picked==="all"?(covered.length?range(covered[0],covered.at(-1)):[]):[picked];
    const slots=hourlySlots(records.a,records.b,visible);
    const count=side=>slots.filter(s=>finite(s[side]?.temp)).length;
    const sparse=slots.some(s=>s.a?.step_hours===3||s.b?.step_hours===3);
    $("hourly-info").textContent=`A ${count("a")}개 시각 · B ${count("b")}개 시각 · 같은 시각 기온 비교 ${slots.filter(s=>finite(s.a?.temp)&&finite(s.b?.temp)).length}개`+(sparse?" · 3시간 간격 구간은 제공 시각의 값만 연결":"");
    if(!slots.some(s=>s.a||s.b)) {
      $("hourly-plot").innerHTML='<p class="fc-empty">선택 구간에 저장된 시간별 예보가 없습니다. 중기 자료는 위의 일별 그래프에서 확인하세요.</p>';
      $("hourly-detail").innerHTML="";return;
    }
    const W=Math.max(700,$("hourly-plot").clientWidth||1100,slots.length*24+72),L=56,R=16,T=28,B=214,H=254,cw=(W-L-R)/slots.length;
    const vals=slots.flatMap(s=>[s.a?.temp,s.b?.temp]).filter(finite);
    const lo=vals.length?Math.floor((Math.min(...vals)-2)/5)*5:0,hi=vals.length?Math.ceil((Math.max(...vals)+2)/5)*5:30;
    const x=i=>L+(i+.5)*cw,y=v=>B-(v-lo)/(hi-lo)*(B-T);
    const states=slots.map(s=>compareWeather({wx:{am:s.a?.wx}},{wx:{am:s.b?.wx}})[0]);
    let svg=`<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="시간별 기온 A 점선, B 실선. 배경은 시간별 개황 변경."><defs><pattern id="fc-hour-missing" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#fff"/><path d="M0 8L8 0" stroke="#e7ebef" stroke-width="1"/></pattern></defs>`;
    slots.forEach((s,i)=>{
      svg+=`<rect x="${L+i*cw}" y="${T}" width="${cw}" height="${B-T}" fill="${states[i].color||"url(#fc-hour-missing)"}"/>`;
      const h=Number(s.key.slice(8));
      if(h%3===0) svg+=`<line x1="${x(i)}" x2="${x(i)}" y1="${T}" y2="${B}" stroke="#d5dce4" stroke-dasharray="2 4"/><text x="${x(i)}" y="${B+20}" text-anchor="middle">${h}시</text>`;
      if(h===0) svg+=`<text x="${x(i)}" y="16" text-anchor="start" font-weight="bold">${dayLabel(s.key)}</text>`;
    });
    for(let v=lo;v<=hi;v+=5) svg+=`<line x1="${L}" x2="${W-R}" y1="${y(v)}" y2="${y(v)}" stroke="#cbd3dc" stroke-dasharray="2 4"/><text x="${L-10}" y="${y(v)+4}" text-anchor="end">${v}</text>`;
    svg+=`<text x="${L-10}" y="16" text-anchor="end">℃</text>`;
    for(const side of ["a","b"]) {
      svg+=`<path data-hour-series="${side}" d="${hourlyPath(slots,side,x,y)}" fill="none" stroke="#405e77" stroke-width="${side==="a"?1.6:2.5}" ${side==="a"?'stroke-dasharray="5 4" opacity=".6"':""}/>`;
      slots.forEach((s,i)=>{if(!finite(s[side]?.temp))return;svg+=`<circle cx="${x(i)}" cy="${y(s[side].temp)}" r="2.5" stroke="#405e77" fill="${side==="a"?"white":"#405e77"}"><title>${dayLabel(s.key)} ${s.key.slice(8)}시 ${side.toUpperCase()} ${s[side].temp}℃</title></circle>`;});
    }
    svg+="</svg>";
    const grid=`grid-template-columns:56px repeat(${slots.length},1fr) 16px`;
    let rows="";
    const icons={clear:"☀",partly:"⛅",overcast:"☁",rain:"☂"};
    for(const side of ["a","b"]) {
      rows+=`<div class="fc-hour-row" style="${grid}"><strong>${side.toUpperCase()} 개황</strong>`;
      slots.forEach((s,i)=>{const h=s[side],w=h?.wx,fill=side==="b"?states[i].color:w?"#fff":null;
        rows+=`<span class="${fill?"":"fc-missing"}" style="${fill?`background:${fill}`:""}" title="${esc(stamp(s.key)+" · "+wxText(w)+(finite(h?.pop)?` · 강수확률 ${h.pop}%`:""))}">${w?icons[w.code]||"?":"—"}<small>${finite(h?.pop)?h.pop+"%":"—"}</small></span>`;
      });rows+="<span></span></div>";
    }
    rows+=`<div class="fc-hour-buttons" style="${grid}"><span></span>`+slots.map(s=>`<button type="button" data-hour="${s.key}" aria-pressed="false" aria-label="${dayLabel(s.key)} ${s.key.slice(8)}시 상세">${s.key.slice(8)}</button>`).join("")+"<span></span></div>";
    $("hourly-plot").innerHTML=`<div style="width:${W}px">${svg}${rows}</div>`;
    const showHour=key=>{
      selectedHour=key;const s=slots.find(h=>h.key===key),state=states[slots.indexOf(s)];
      $("hourly-plot").querySelectorAll("[data-hour]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.hour===key)));
      const ta={value:s.a?.temp},tb={value:s.b?.temp};
      $("hourly-detail").innerHTML=`<strong>${esc(stamp(key))}</strong><span>기온 ${temp(ta)} → ${temp(tb)} <b>${deltaText(ta,tb)}</b></span><span>개황 ${esc(wxText(s.a?.wx))} → ${esc(wxText(s.b?.wx))} · ${labelState(state)}</span><span>강수확률 ${finite(s.a?.pop)?s.a.pop+"%":"—"} → ${finite(s.b?.pop)?s.b.pop+"%":"—"}</span><small>A ${esc(source(s.a))}<br>B ${esc(source(s.b))}</small>`;
    };
    $("hourly-plot").querySelectorAll("[data-hour]").forEach(b=>{b.onclick=()=>showHour(b.dataset.hour);b.onfocus=b.onclick;});
    showHour(slots.some(s=>s.key===selectedHour)?selectedHour:(slots.find(s=>s.a||s.b)||slots[0]).key);
  }

  function render() {
    if(!available.length) return;
    const days=range($("start").value,$("end").value);
    if(!days.length) {$("timeline").innerHTML="<p class='fc-empty'>종료일을 시작일 이후로 선택해 주세요.</p>";$("detail").innerHTML="";return;}
    const W=Math.max(700,days.length*110+72),L=56,R=16,T=32,B=266,H=306,cw=(W-L-R)/days.length;
    const showRanges=$("ranges").checked!==false;
    const values=days.flatMap(d=>["a","b"].flatMap(side=>["tmax","tmin"].flatMap(metric=>{const r=records[side][d]?.[metric],bd=showRanges?bounds(r):null;return [r?.value,bd?.lower,bd?.upper];}))).filter(finite);
    const lo=values.length?Math.floor((Math.min(...values)-3)/5)*5:0;
    const hi=values.length?Math.ceil((Math.max(...values)+3)/5)*5:30;
    const y=v=>B-(v-lo)/(hi-lo)*(B-T), x=i=>L+(i+.5)*cw;
    let svg=`<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="최고 빨강, 최저 파랑. A 점선, B 실선. 날짜별 수치는 아래 상세에서 확인할 수 있습니다."><defs><pattern id="fc-missing" width="8" height="8" patternUnits="userSpaceOnUse"><rect width="8" height="8" fill="#fff"/><path d="M0 8L8 0" stroke="#e4e7eb" stroke-width="1"/></pattern></defs>`;
    days.forEach((d,i)=>{
      const segments=compareWeather(records.a[d],records.b[d]);
      segments.forEach((s,j)=>{const width=cw/segments.length;svg+=`<rect x="${L+i*cw+j*width}" y="${T}" width="${width}" height="${B-T}" fill="${s.color||"url(#fc-missing)"}"><title>${dayLabel(d)} ${s.slot==="am"?"오전":s.slot==="pm"?"오후":"하루"}: ${labelState(s)} · ${esc(wxText(s.a))} → ${esc(wxText(s.b))}</title></rect>`;});
      svg+=`<line x1="${L+i*cw}" x2="${L+i*cw}" y1="${T}" y2="${B}" stroke="#dde2e7" stroke-width=".6"/><text x="${x(i)}" y="291" text-anchor="middle">${dayLabel(d)}</text>`;
    });
    for(let v=lo;v<=hi;v+=5) svg+=`<line x1="${L}" x2="${W-R}" y1="${y(v)}" y2="${y(v)}" stroke="#c7cfd8" stroke-dasharray="2 4"/><text x="${L-10}" y="${y(v)+4}" text-anchor="end">${v}</text>`;
    svg+=`<text x="${L-10}" y="16" text-anchor="end">℃</text>`;
    // 중기 발표 범위: 결측 또는 단기로 넘어가는 지점에서는 띠를 끊는다.
    if(showRanges) for(const side of ["a","b"]) for(const metric of ["tmax","tmin"]) {
      const color=metric==="tmax"?"#be3543":"#216caa";
      let segment=[];
      const flush=()=>{
        if(!segment.length)return;
        if(segment.length===1) {const {i,bd}=segment[0];svg+=`<rect data-range-band="${side}-${metric}" x="${x(i)-cw*.2}" y="${y(bd.upper)}" width="${cw*.4}" height="${y(bd.lower)-y(bd.upper)}" fill="${color}" opacity="${side==="a"?0.04:0.09}"/>`;}
        else {const points=[...segment.map(({i,bd})=>`${x(i)},${y(bd.upper)}`),...segment.slice().reverse().map(({i,bd})=>`${x(i)},${y(bd.lower)}`)].join(" ");svg+=`<polygon data-range-band="${side}-${metric}" points="${points}" fill="${color}" opacity="${side==="a"?0.04:0.09}"/>`;}
        segment=[];
      };
      days.forEach((d,i)=>{const bd=bounds(records[side][d]?.[metric]);if(bd)segment.push({i,bd});else flush();});flush();
      days.forEach((d,i)=>{const rec=records[side][d]?.[metric],bd=bounds(rec);if(!bd)return;const xx=x(i)+(side==="a"?-4:4);
        svg+=`<g data-range="${side}-${metric}" stroke="${color}" stroke-width="${side==="a"?1:1.5}" ${side==="a"?'stroke-dasharray="3 2" opacity=".6"':""}><title>${dayLabel(d)} ${side.toUpperCase()} ${metric==="tmax"?"최고":"최저"} 예보 범위 ${bd.lower}~${bd.upper}℃</title><path d="M${xx},${y(bd.upper)}V${y(bd.lower)}M${xx-4},${y(bd.upper)}H${xx+4}M${xx-4},${y(bd.lower)}H${xx+4}" fill="none"/></g>`;
      });
    }
    for(const side of ["a","b"]) for(const metric of ["tmax","tmin"]) {
      const color=metric==="tmax"?"#be3543":"#216caa";
      let path="",active=false;
      days.forEach((d,i)=>{const v=records[side][d]?.[metric]?.value;if(finite(v)){path+=`${active?"L":"M"}${x(i)},${y(v)} `;active=true;}else active=false;});
      svg+=`<path data-series="${side}-${metric}" d="${path}" fill="none" stroke="${color}" stroke-width="${side==="a"?1.7:2.6}" ${side==="a"?'stroke-dasharray="6 5" opacity=".65"':""}/>`;
      days.forEach((d,i)=>{const rec=records[side][d]?.[metric];if(!finite(rec?.value))return;
        svg+=`<circle cx="${x(i)}" cy="${y(rec.value)}" r="${side==="a"?3:4}" stroke="${color}" stroke-width="1.5" fill="${side==="a"?"white":color}"><title>${dayLabel(d)} ${side.toUpperCase()} ${metric==="tmax"?"최고":"최저"} ${temp(rec)} · ${esc(source(rec))}</title></circle>`;
        if(side==="b") {const av=records.a[d]?.[metric]?.value;const anchor=finite(av)?(metric==="tmax"?Math.max(av,rec.value):Math.min(av,rec.value)):rec.value;svg+=`<text class="fc-temp-label" x="${x(i)}" y="${y(anchor)+(metric==="tmax"?-10:18)}" fill="${color}" text-anchor="middle">${rec.value}</text>`;}
      });
    }
    if(!values.length) svg+=`<text x="${W/2}" y="150" text-anchor="middle">선택 기간의 기온 자료 없음</text>`;
    svg+="</svg>";
    let rows="";
    for(const side of ["a","b"]) {
      rows+=`<div class="fc-weather-row" style="grid-template-columns:56px repeat(${days.length},1fr) 16px"><strong>${side.toUpperCase()} 개황</strong>`;
      for(const d of days) {
        const wx=records[side][d]?.wx||{}, segments=compareWeather(records.a[d],records.b[d]);
        const slots=wx.day?[["day",wx.day]]:[["am",wx.am],["pm",wx.pm]];
        rows+='<div class="fc-weather-cell">';
        for(const [slot,w] of slots) {
          const s=segments.find(t=>t.slot===slot);
          const fill=side==="b"&&s?s.color: w?"#fff":null;
          rows+=`<span class="${fill?"":"fc-missing"}" style="${fill?`background:${fill}`:""}" title="${esc(source(w))}"><small>${slot==="am"?"오전":slot==="pm"?"오후":"하루"}</small>${esc(wxText(w))}${side==="b"&&s?`<small>${labelState(s)}</small>`:""}</span>`;
        }
        rows+="</div>";
      }
      rows+="<span></span></div>";
    }
    rows+=`<div class="fc-day-buttons" style="grid-template-columns:56px repeat(${days.length},1fr) 16px"><span></span>`+days.map(d=>`<button type="button" data-day="${d}" aria-pressed="false" aria-label="${dayLabel(d)} 상세 보기">${dayLabel(d)} 상세</button>`).join("")+"<span></span></div>";
    $("timeline").innerHTML=`<div style="width:${W}px">${svg}${rows}</div>`;
    $("timeline").querySelectorAll("[data-day]").forEach(b=>b.onclick=()=>showDetails(b.dataset.day));
    showDetails(days.includes(selected)?selected:days[0]);
    const changes=days.flatMap(d=>compareWeather(records.a[d],records.b[d]));
    $("summary").textContent=`${days.length}일 비교 · 개황 변경 ${changes.filter(s=>s.state==="changed").length}구간 · 유지 ${changes.filter(s=>s.state==="same").length}구간 · 비교 불가 ${changes.filter(s=>["missing","resolution"].includes(s.state)).length}구간`;
  }
  async function update(resetRange=false) {
    const ticket=++serial;
    $("status").textContent="발표별 자료를 불러오는 중…";
    $("timeline").setAttribute("aria-busy","true");
    $("timeline").innerHTML="";$("detail").innerHTML="";$("summary").textContent="";
    $("hourly").hidden=true;$("hourly-plot").innerHTML="";$("hourly-detail").innerHTML="";
    try {
      if(priorMissing) {
        available=[];$("start").disabled=$("end").disabled=true;
        $("status").textContent="직전 저장된 발표가 없어 기본 변화 비교를 할 수 없습니다. 과거 비교는 A·B 날짜와 시각을 직접 선택하세요.";return;
      }
      const a=refValue("a"),b=refValue("b"),city=$("city").value;
      const entriesA=selectEntries(index.issues,a,city),entriesB=selectEntries(index.issues,b,city);
      const [da,db]=await Promise.all([Promise.all(entriesA.map(load)),Promise.all(entriesB.map(load))]);
      if(ticket!==serial) return;
      records={a:assemble(da,city),b:assemble(db,city)};
      available=Object.keys(records.a).filter(d=>records.b[d]).sort();
      const oldStart=resetRange?null:$("start").value,oldEnd=resetRange?null:$("end").value;
      options($("start"),available,dayLabel,oldStart); options($("end"),available,dayLabel,oldEnd||available.at(-1));
      $("start").disabled=$("end").disabled=!available.length;
      if(!available.length) {$("status").textContent="두 시점에 공통으로 저장된 예보 대상일이 없습니다. A·B 날짜나 도시를 바꿔 주세요.";return;}
      const stale=[...entriesA.map(e=>[a,e]),...entriesB.map(e=>[b,e])].some(([r,e])=>(asDate(r.slice(0,8))-asDate(e.issue.slice(0,8)))>86400000);
      const midA=entriesA.find(e=>e.kind==="mid"),midB=entriesB.find(e=>e.kind==="mid");
      const sharedMid=midA && midA.issue===midB?.issue ? ` · 중기 ${stamp(midA.issue)} 발표분 공통` : "";
      $("status").textContent=`A ${stamp(a)} ↔ B ${stamp(b)} · KST${sharedMid}${stale?" · 일부 자료는 기준일보다 2일 이상 이전 발표입니다. 상세의 실제 발표 시각을 확인하세요.":""}`;
      render();
    } catch(e) {
      if(ticket!==serial) return;
      available=[];$("start").disabled=$("end").disabled=true;
      $("status").innerHTML=`자료를 불러오지 못했습니다. <button id="fc-retry" type="button">다시 시도</button>`;
      $("retry").onclick=()=>index?update():init();
    } finally {if(ticket===serial) $("timeline").setAttribute("aria-busy","false");}
  }
  async function init() {
    if(initialized) return;
    initialized=true;
    try {
      index=await json("forecast_compare/index.json");
      if(index.schema!==1) throw new Error("지원하지 않는 자료 형식");
      refs=[...new Set(index.issues.map(e=>e.issue))].sort();
      if(!refs.length) {$("status").textContent="아직 비교할 발표 자료가 없습니다. 다음 자료 수집 후 표시됩니다.";return;}
      // Keep all configured cities selectable even before their first reception.
      const cities=CITIES.map(c=>c.name);
      options($("city"),cities,cityLabel,"서울");
      const dates=[...new Set(refs.map(r=>r.slice(0,8)))].reverse();
      for(const side of ["a","b"]) {
        options($(side+"-date"),dates,d=>`${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6,8)}`);
        $(side+"-date").onchange=()=>{priorMissing=false;fillTimes(side,$(side+"-time").value);update(true);};
        $(side+"-time").onchange=()=>{priorMissing=false;update(true);};
      }
      const pair=defaultPair(index.issues),b=pair.latest,a=pair.previous || b;
      priorMissing=!pair.previous;setRef("b",b);setRef("a",a);
      $("city").onchange=()=>update(true);
      $("start").onchange=()=>{if($("start").value>$("end").value)$("end").value=$("start").value;render();};
      $("end").onchange=()=>{if($("end").value<$("start").value)$("start").value=$("end").value;render();};
      $("yesterday").onclick=()=>preset("yesterday");$("friday").onclick=()=>preset("friday");
      $("swap").onclick=()=>{priorMissing=false;const a=refValue("a"),b=refValue("b");setRef("a",b);setRef("b",a);update();};
      $("ranges").onchange=render;
      update(true);
    } catch(e) {
      initialized=false; index=null;
      $("status").innerHTML='비교 자료를 불러오지 못했습니다. <button id="fc-retry" type="button">다시 시도</button>';
      $("retry").onclick=init;
    }
  }
  document.querySelector('#tabs [data-tab="compare"]').addEventListener("click",init);
  if(document.getElementById("tab-compare").classList.contains("on")) init();
})(typeof window!=="undefined"?window:globalThis);

