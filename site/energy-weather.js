'use strict';
const tfMode=document.documentElement?.dataset?.report==='tf';
const reportRoot=tfMode?'energy_tf':'energy';
const slotValid=s=>tfMode?/^\d{10}$/.test(s):/^\d{8}$/.test(s);
const reportFetch=(url,opts)=>window.ENERGY_PREVIEW?.data?.[url.split('?')[0]]?Promise.resolve({ok:true,json:async()=>clone(window.ENERGY_PREVIEW.data[url.split('?')[0]])}):fetch(url,opts);
const el=id=>document.getElementById(id);
const format=d=>`${d.slice(0,4)}-${d.slice(4,6)}-${d.slice(6,8)}`;
const slotLabel=d=>format(d)+(tfMode?' '+d.slice(8,10)+'시':'');
const clone=o=>JSON.parse(JSON.stringify(o));
// Preserve edits saved before anomaly boxes became independent objects.
function migrateAnomalyScene(base,saved){
 if(!base?.anomalySchema||saved?.anomalySchema)return saved;
 const out={...saved,anomalySchema:base.anomalySchema,texts:[...(saved.texts||[])]};
 for(const g of base.texts||[]){if(g.kind!=='anomaly')continue;const n=(base.labels||[]).findIndex(t=>t.anomalyObject===g.id);const box=clone(g);if(n>=0&&Object.hasOwn(saved.labelOverrides||{},n))box.text=saved.labelOverrides[n];if(n>=0&&saved.labelColors?.[n])box.colors=clone(saved.labelColors[n]);out.texts.push(box);}
 return out;
}
const labels={clear:'맑음',sun_cloud_a:'구름조금',sun_cloud_b:'구름많음',cloudy:'흐림',rain:'비',shower:'소나기',snow:'눈',snow_rain_a:'눈·비',thunderstorm:'뇌우',fog:'안개',haze:'연무',dust:'황사',arrow_right:'화살표 →',parentheses:'괄호 (  )'};
// Editor-only symbols are available for both archived and newly generated reports.
const editorSymbols={arrow_right:'data:image/svg+xml;charset=utf-8,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="76" height="50" viewBox="0 0 76 50"><path d="M2 13 H46 V2 L74 25 L46 48 V37 H2 Z" fill="#ffd1c9" stroke="#c74848" stroke-width="3" stroke-linejoin="round"/></svg>')};
editorSymbols.parentheses='data:image/svg+xml;charset=utf-8,'+encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" width="150" height="100" viewBox="0 0 150 100"><path d="M20 4 C2 26 2 74 20 96 M130 4 C148 26 148 74 130 96" fill="none" stroke="#000" stroke-width="4" stroke-linecap="round"/></svg>');
const imageryEndpoint=document.querySelector('meta[name=energy-imagery-endpoint]')?.content.trim().replace(/\/$/,'')||'';
let index,loadToken=0,refreshing=false;
function image(src){return new Promise((resolve,reject)=>{const im=new Image();if(/^https?:/.test(src))im.crossOrigin='anonymous';im.onload=()=>resolve(im);im.onerror=reject;im.src=window.ENERGY_PREVIEW?.images?.[src.split('?')[0]]||src;});}
// Keep the opposite corner fixed, preserving aspect ratio and page edit bounds.
function resizedGroupRect(start,corner,x,y,bounds,maxWidth=800){
 const east=corner.includes('e'),south=corner.includes('s');
 const ax=east?start.x:start.x+start.w,ay=south?start.y:start.y+start.h;
 const dx=(x-ax)*(east?1:-1),dy=(y-ay)*(south?1:-1);
 const availableW=east?bounds.x+bounds.w-ax:ax-bounds.x;
 const availableH=south?bounds.y+bounds.h-ay:ay-bounds.y;
 const maxScale=Math.max(0,Math.min(maxWidth/start.w,availableW/start.w,availableH/start.h));
 const minScale=Math.min(maxScale,20/Math.max(start.w,start.h));
 const scale=Math.max(minScale,Math.min(maxScale,(dx*start.w+dy*start.h)/(start.w*start.w+start.h*start.h)));
 const w=start.w*scale,h=start.h*scale;
 return {x:east?ax:ax-w,y:south?ay:ay-h,w,h};
}
// Unlike weather icons, anomaly boxes can span several dates without scaling their text.
function resizedAnomalyRect(start,handle,x,y,b,min=0){
 const clamp=(v,lo,hi)=>Math.max(lo,Math.min(hi,v));
 let l=start.x,r=start.x+start.w,t=start.y,bot=start.y+start.h;
 const minW=Math.min(min||140,start.w),minH=Math.min(min||48,start.h);
 if(handle.includes('w'))l=clamp(x,b.x,r-minW);
 if(handle.includes('e'))r=clamp(x,l+minW,b.x+b.w);
 if(handle.includes('n'))t=clamp(y,b.y,bot-minH);
 if(handle.includes('s'))bot=clamp(y,t+minH,b.y+b.h);
 return {x:l,y:t,w:r-l,h:bot-t};
}
class ReportEditor {
 constructor(page){
  this.page=page;this.node=id=>el(id+(page===2?'2':''));
  this.canvas=this.node('editorCanvas');this.ctx=this.canvas.getContext('2d');this.sprites=new Map();this.clear();
  this.node('edit').onclick=()=>{if(!this.scene)return;this.editing=!this.editing;this.node('editorControls').hidden=!this.editing;this.node('edit').textContent=this.editing?`${page}페이지 편집 닫기`:this.title();this.draw();};
  this.setupReportFields();
  this.node('undo').onclick=()=>{if(this.history.length){this.scene=this.history.pop();this.selected=null;this.changed=true;this.controls();this.draw();}};
  this.node('reset').onclick=()=>{if(!this.scene)return;this.finishInline?.(true);this.remember();this.scene=clone(this.original);this.setSelection([]);this.drag=null;this.controls();this.draw();try{localStorage.removeItem(this.storageKey());this.node('editStatus').textContent='이 페이지를 자동 배치로 초기화했습니다. 저장된 수정 내용도 지웠습니다.';}catch{this.node('editStatus').textContent='화면은 초기화했지만 브라우저 저장 내용을 지우지 못했습니다. 편집 저장을 눌러 주세요.';}};
  this.node('remove').onclick=()=>{if(!this.selected)return;this.remember();this.objects(this.selected.type).splice(this.selected.index,1);this.selected=null;this.controls();this.draw();};
  this.node('size').onchange=e=>this.resize(Number(e.target.value)/100);
  this.node('addText').onclick=()=>this.editText(false);
  this.node('updateText').onclick=()=>this.editText(true);
  this.node('addIcon').onclick=()=>this.chooseIcon(false);
  this.node('replaceIcon').onclick=()=>this.chooseIcon(true);
  if(page===1)this.node('addBoundary').onclick=()=>{if(!this.scene)return;this.remember();this.scene.boundaries.push({points:[[650,620],[790,620],[990,550],[1100,470]],color:'#3c6090',width:5});this.selected={type:'boundary',index:this.scene.boundaries.length-1};this.controls();this.draw();};
  this.node('saveLayout').onclick=()=>{if(!this.scene)return;try{localStorage.setItem(this.storageKey(),JSON.stringify(this.scene));this.node('editStatus').textContent=`${page}페이지 편집 상태를 이 브라우저에 저장했습니다. 공유하려면 PNG로 저장해 주세요.`;}catch{this.node('editStatus').textContent='브라우저 저장 공간이 부족합니다. PNG로 저장해 주세요.';}};
  this.node('exportEdit').onclick=()=>this.download(true);
  el('save'+page).onclick=e=>{e.preventDefault();return this.download(Boolean(this.scene&&this.changed));};
  this.canvas.addEventListener('pointerdown',e=>this.pointerDown(e));
  this.canvas.addEventListener('pointermove',e=>this.pointerMove(e));
  for(const event of ['pointerup','pointercancel','lostpointercapture'])this.canvas.addEventListener(event,()=>{this.drag=null;this.canvas.style.cursor=this.editing?'grab':'default';});
 }
 title(){return tfMode?'TF 이미지 편집':`${this.page}페이지 편집`;}
 clear(){this.sourceQueryTime='';this.sourceBatch=null;this.sourceQueryMessage='';this.queriedSources={};this.sourceRequests={};this.sourceStates={};this.finishInline?.(true);this.scene=null;this.original=null;this.background=null;this.selected=null;this.drag=null;this.history=[];this.editing=false;this.changed=false;this.day='';this.sprites.clear();this.node('editorControls').hidden=true;this.canvas.hidden=true;el('page'+this.page).hidden=false;this.node('edit').disabled=true;this.node('edit').textContent=this.title();this.node('textInput').value='';}
 storageKey(){return `kpx-${tfMode?'tf':'energy'}-editor-v1-${this.day}-${this.original?.revision}`+(this.page===2?'-page2':'');}
 remember(){this.changed=true;this.history.push(clone(this.scene));if(this.history.length>40)this.history.shift();}
 async sprite(src){if(!this.sprites.has(src))this.sprites.set(src,await image(src));return this.sprites.get(src);}
 bounds(type='group'){if(type==='text')return {x:8,y:8,w:1904,h:(this.canvas?.height||1080)-16};if(tfMode&&this.original?.group_bounds)return {...this.original.group_bounds};return tfMode?{x:190,y:225,w:1630,h:224}:this.page===2?{x:188,y:234,w:1648,h:210}:{x:0,y:90,w:1920,h:935};}
 constrain(g,type='group'){const b=this.bounds(type);const scale=Math.min(1,b.w/g.w,b.h/g.h);g.w*=scale;g.h*=scale;g.x=Math.max(b.x,Math.min(b.x+b.w-g.w,g.x));g.y=Math.max(b.y,Math.min(b.y+b.h-g.h,g.y));}
 objects(type){return this.scene?.[type==='text'?'texts':type==='group'?'groups':'boundaries']||[];}
 selectedObject(){return ['group','text'].includes(this.selected?.type)?this.objects(this.selected.type)[this.selected.index]:null;}
 controls(){
  this.syncReportFields();
  const g=this.selectedObject();this.node('remove').disabled=!this.selected;this.node('size').disabled=!g;
  this.node('replaceIcon').disabled=this.selected?.type!=='group';this.node('updateText').disabled=this.selected?.type!=='text';
  if(this.selected?.type==='text'&&g)this.node('textInput').value=g.text;
  this.node('size').value='100';this.node('undo').disabled=!this.history.length;
 }
 textMetrics(text){
  const c=this.ctx,lines=text.split('\n');c.save();c.font= '700 32px "Malgun Gothic", "맑은 고딕", sans-serif' ;
  const w=Math.max(48,...lines.map(line=>c.measureText(line).width))+32;c.restore();
  return {lines,w,h:lines.length*44+24};
 }
 editText(replace){
  if(!this.scene||(replace&&this.selected?.type!=='text'))return;
  const input=this.node('textInput'),text=input.value.replace(/\r\n?/g,'\n').slice(0,200).trim();
  if(!text){this.node('editStatus').textContent='주석 문구를 입력한 뒤 글상자를 삽입해 주세요.';input.focus();return;}
  const prev=replace?this.selectedObject():null;if(prev?.text===text)return;
  if(prev?.kind==='anomaly'){this.remember();prev.text=text;prev.colors=[];this.controls();this.draw();return;}
   const m=this.textMetrics(text),scale=prev?prev.w/this.textMetrics(prev.text).w:1;
  this.remember();this.scene.texts=this.scene.texts||[];
  const g={id:prev?.id||'text-'+Date.now(),text,x:prev?.x??800,y:prev?.y??(this.page===2?300:450),w:m.w*scale,h:m.h*scale};
  this.constrain(g,'text');
  if(replace)this.scene.texts[this.selected.index]=g;
  else{this.scene.texts.push(g);this.selected={type:'text',index:this.scene.texts.length-1};}
  this.controls();this.draw();this.node('editStatus').textContent='글상자를 끌어 원하는 곳에 놓으세요. 모서리로 크기를 조절하고, 문구를 바꾼 뒤 선택 글상자 수정을 누르세요.';
 }
 drawText(g){
  const c=this.ctx,m=this.textMetrics(g.text);c.save();c.translate(g.x,g.y);c.scale(g.w/m.w,g.h/m.h);
  c.fillStyle='#ffffff';c.fillRect(0,0,m.w,m.h);c.strokeStyle='#000000';c.lineWidth=3;c.setLineDash([]);c.strokeRect(1.5,1.5,m.w-3,m.h-3);
  c.fillStyle='#0653b8';c.font= '700 32px "Malgun Gothic", "맑은 고딕", sans-serif' ;c.textAlign='center';c.textBaseline='middle';
  m.lines.forEach((line,i)=>c.fillText(line,m.w/2,12+44*(i+.5)));c.restore();
 }
 selectionHandles(){
  const g=this.selectedObject();if(!g)return [];
  return [['nw',g.x,g.y],['ne',g.x+g.w,g.y],['se',g.x+g.w,g.y+g.h],['sw',g.x,g.y+g.h]];
 }
 handleAt(x,y,pointerType='mouse'){
  const radius=(pointerType==='touch'?18:10)*1920/this.canvas.getBoundingClientRect().width;
  return this.selectionHandles().map(([corner,hx,hy])=>({corner,distance:Math.hypot(x-hx,y-hy)})).filter(h=>h.distance<=radius).sort((a,b)=>a.distance-b.distance)[0]?.corner;
 }
 drawSelection(){
  const g=this.selectedObject();if(!g)return;
  const c=this.ctx,unit=1920/this.canvas.getBoundingClientRect().width;
  c.save();c.strokeStyle='#7c3aed';c.fillStyle='white';c.lineWidth=2*unit;c.setLineDash([6*unit,4*unit]);c.strokeRect(g.x,g.y,g.w,g.h);c.setLineDash([]);
  for(const [,x,y] of this.selectionHandles()){c.fillRect(x-5*unit,y-5*unit,10*unit,10*unit);c.strokeRect(x-5*unit,y-5*unit,10*unit,10*unit);}
  c.restore();
 }
 point(e){const r=this.canvas.getBoundingClientRect();return [(e.clientX-r.left)*1920/r.width,(e.clientY-r.top)*this.canvas.height/r.height];}
 pointerDown(e){
  if(!this.editing||!this.scene)return;
  const [x,y]=this.point(e),corner=this.handleAt(x,y,e.pointerType);this.drag=null;
  if(corner){
   const index=this.selected.index;this.drag={type:'resize',objectType:this.selected.type,index,corner,start:clone(this.selectedObject())};
  }else{
   this.selected=null;
   for(let i=(this.scene.texts||[]).length-1;i>=0;i--){const g=this.scene.texts[i];if(x>=g.x&&x<=g.x+g.w&&y>=g.y&&y<=g.y+g.h){this.selected={type:'text',index:i};this.drag={type:'text',index:i,dx:x-g.x,dy:y-g.y};break;}}
   if(!this.drag&&this.page===1)for(let b=0;b<this.scene.boundaries.length;b++)for(let p=0;p<4;p++){const xy=this.scene.boundaries[b].points[p];if(Math.hypot(x-xy[0],y-xy[1])<20){this.selected={type:'boundary',index:b};this.drag={type:'point',b,p};}}
   if(!this.drag)for(let i=this.scene.groups.length-1;i>=0;i--){const g=this.scene.groups[i];if(x>=g.x&&x<=g.x+g.w&&y>=g.y&&y<=g.y+g.h){this.selected={type:'group',index:i};this.drag={type:'group',index:i,dx:x-g.x,dy:y-g.y};break;}}
  }
  if(this.drag){e.preventDefault();this.remember();this.canvas.setPointerCapture(e.pointerId);this.canvas.style.cursor=this.drag.type==='resize'?(['nw','se'].includes(corner)?'nwse-resize':'nesw-resize'):'grabbing';}
  this.controls();this.draw();
 }
 pointerMove(e){
  if(!this.editing||!this.scene)return;const [x,y]=this.point(e);
  if(!this.drag){const corner=this.handleAt(x,y,e.pointerType);this.canvas.style.cursor=corner?(['e','w'].includes(corner)?'ew-resize':['n','s'].includes(corner)?'ns-resize':['nw','se'].includes(corner)?'nwse-resize':'nesw-resize') :this.curveHandle(x,y,e.pointerType)?'crosshair':'grab';return;}
  if(this.drag.type==='resize')Object.assign(this.objects(this.drag.objectType)[this.drag.index],resizedGroupRect(this.drag.start,this.drag.corner,x,y,this.bounds(this.drag.objectType),this.drag.objectType==='text'?1904:800));
  else if(this.drag.type==='point'&&this.page===1)this.scene.boundaries[this.drag.b].points[this.drag.p]=[Math.max(0,Math.min(1920,x)),Math.max(90,Math.min(1025,y))];
  else if(['group','text'].includes(this.drag.type)){const g=this.objects(this.drag.type)[this.drag.index];g.x=x-this.drag.dx;g.y=y-this.drag.dy;this.constrain(g,this.drag.type);}
  this.draw();
 }
 resize(scale){const g=this.selectedObject();if(!g||!Number.isFinite(scale)||scale<=0)return;this.remember();const w=Math.min(this.selected.type==='text'?1904:800,g.w*scale),h=w*g.h/g.w;g.x-=(w-g.w)/2;g.y-=(h-g.h)/2;g.w=w;g.h=h;this.constrain(g,this.selected.type);this.controls();this.draw();}
 async chooseIcon(replace){
  if(!this.scene||(replace&&this.selected?.type!=='group'))return;
  const active=this.scene,token=loadToken,chosen=this.selected?.index,iconName=this.node('iconChoice').value,src=this.scene.palette[iconName];if(!src)return;
  try{const im=await this.sprite(src);if(token!==loadToken||active!==this.scene||(replace&&(this.selected?.type!=='group'||this.selected.index!==chosen)))return;
   this.remember();let g;
   if(replace){const prev=this.scene.groups[chosen],scale=Math.min(prev.w/im.width,prev.h/im.height);g={id:prev.id,src,w:im.width*scale,h:im.height*scale};g.x=prev.x+(prev.w-g.w)/2;g.y=prev.y+(prev.h-g.h)/2;this.scene.groups[chosen]=g;}
   else{const size=iconName==='arrow_right'?(this.page===2?30:50):(this.page===2?70:130),scale=size/Math.max(im.width,im.height);g={id:'added-'+Date.now(),src,w:im.width*scale,h:im.height*scale,x:this.page===2?240:800,y:this.page===2?260:450};this.scene.groups.push(g);this.selected={type:'group',index:this.scene.groups.length-1};}
   this.constrain(g);this.controls();this.draw();
  }catch{this.node('editStatus').textContent='날씨 아이콘을 불러오지 못했습니다.';}
 }
 setupReportFields(){
  const box=document.createElement('div');box.className='text-tools';
  const field=(id,label,placeholder,max=60)=>{const wrap=document.createElement('label');wrap.textContent=label+' ';const input=document.createElement('input');input.id=id+(this.page===2?'2':'');input.type='text';input.maxLength=max;input.placeholder=placeholder;input.style.cssText='font:inherit;padding:8px;border:1px solid #9aa8b8;border-radius:6px;width:260px';wrap.append(input);box.append(wrap);return input;};
  field('publicationText','우측 상단 기준시각','자동 표시 유지 (예: 2026.11.02.(월) 09시 기준)');
  if(this.page===1){
   field('satelliteTime','위성 시각','자동 표시 유지 (예: 06:30 KST)',30);
   field('radarTime','레이더·대체 이미지 시각','자동 표시 유지 (예: 09:00 KST)',30);
   field('radarTitle','레이더 영역 제목','자동 표시 유지 (예: 황사 현황)',30);
   for(const [kind,name] of [['satellite','위성'],['radar','레이더']]){
   const label=document.createElement('label');label.textContent=name+' 영역 이미지 선택 ';const input=document.createElement('input');input.type='file';input.accept='image/png,image/jpeg,image/webp,image/gif';input.id=kind+'Upload';input.onchange=()=>this.uploadPanel(kind,input);label.append(input);box.append(label);
   const restore=document.createElement('button');restore.textContent='기존 '+name+' 복원';restore.onclick=()=>{if(!this.scene)return;this.remember();this.scene.panels=this.scene.panels.filter(p=>p.id!==kind);const original=this.original.panels?.find(p=>p.id===kind);if(original)this.scene.panels.push(clone(original));this.controls();this.draw();};box.append(restore);
   }
  }
  const apply=document.createElement('button');apply.textContent='시각·제목 적용';apply.onclick=()=>{
   if(!this.scene)return;this.remember();this.scene.publicationText=this.node('publicationText').value.trim();
   if(this.page===1)for(const id of ['satellite','radar']){let panel=this.scene.panels.find(p=>p.id===id);if(!panel){panel={id};this.scene.panels.push(panel);}panel.timeText=this.node(id+'Time').value.trim();if(id==='radar')panel.titleText=this.node('radarTitle').value.trim();}
   this.controls();this.draw();this.node('editStatus').textContent='입력한 표시 문구를 적용했습니다. 실제 예보·관측자료의 시각은 변경되지 않습니다.';
  };box.append(apply);
  const hint=document.createElement('span');hint.textContent='빈 입력칸은 자동 표시를 유지합니다. 기준시각은 페이지별로 적용됩니다.';box.append(hint);this.node('reportFields').append(box);
 }
 syncReportFields(){
  if(!this.scene)return;this.node('publicationText').value=this.scene.publicationText||this.scene.labels?.find(t=>t.text.startsWith('발표시점:'))?.text||'';
  if(this.page===1){for(const id of ['satellite','radar']){const p=this.scene.panels?.find(p=>p.id===id);this.node(id+'Time').value=p?.timeText||'';}this.node('radarTitle').value=this.scene.panels?.find(p=>p.id==='radar')?.titleText||'';}
  for(const [button,source,target='radar'] of this.sourceButtons||[])button.setAttribute('aria-pressed',String(this.scene.panels?.find(p=>p.id===target)?.src===source.src&&Boolean(source.src)));
 }
 async uploadPanel(kind,input){
  if(!['satellite','radar'].includes(kind))return;
  const file=input.files?.[0];input.value='';if(!file||!this.scene)return;
  const active=this.scene,token=loadToken;let url;
  try{
   if(file.size>20*1024*1024||!/^image\/(png|jpeg|webp|gif)$/.test(file.type))throw Error('format');
   url=URL.createObjectURL(file);const full=await image(url);if(full.width*full.height>40000000)throw Error('size');
   const thumb=document.createElement('canvas'),scale=Math.min(1,870/full.width,730/full.height);thumb.width=Math.max(1,Math.round(full.width*scale));thumb.height=Math.max(1,Math.round(full.height*scale));thumb.getContext('2d').drawImage(full,0,0,thumb.width,thumb.height);
   const src=thumb.toDataURL('image/png');await this.sprite(src);if(token!==loadToken||active!==this.scene)return;
   this.remember();let panel=this.scene.panels.find(p=>p.id===kind);if(!panel){panel={id:kind};this.scene.panels.push(panel);}Object.assign(panel,{src,updated:true,custom:true,timeText:this.node(kind+'Time').value.trim()});if(kind==='radar')panel.titleText=this.node('radarTitle').value.trim();
   this.controls();this.draw();this.node('editStatus').textContent=`선택한 이미지를 ${kind==='satellite'?'위성':'레이더'} 영역에 적용했습니다. 시각을 확인하고 시각·제목 적용을 눌러 주세요. 이미지 비율은 유지됩니다.`;
  }catch{if(token===loadToken)this.node('editStatus').textContent='이미지를 읽지 못했습니다. 20MB 이하 PNG·JPG·WebP·GIF 파일을 선택해 주세요.';}finally{if(url)URL.revokeObjectURL(url);}
 }
 drawPanels(){
  const c=this.ctx;c.save();this.drawLabels();
  if(this.scene.publicationText&&!this.scene.labels){c.fillStyle='#ffc400';c.fillRect(1290,15,620,65);c.fillStyle='black';c.font='700 24px \"Malgun Gothic\", \"맑은 고딕\", sans-serif';c.textAlign='right';c.textBaseline='middle';c.fillText(this.scene.publicationText,1880,49,585);}
  if(this.page===1)for(const p of this.scene.panels||[]){
   const top=p.id==='satellite'?202:659,y=p.id==='satellite'?151:622;
   if(p.updated){const im=this.sprites.get(p.src);if(im){c.fillStyle='white';c.fillRect(65,top,435,365);const scale=Math.min((p.custom?435:365)/im.width,365/im.height),w=im.width*scale,h=im.height*scale;c.drawImage(im,282-w/2,top+(365-h)/2,w,h);}}
   if(p.updated||p.timeText){c.fillStyle='white';c.fillRect(310,y,190,36);c.fillStyle='#333333';c.font='21px \"Malgun Gothic\", \"맑은 고딕\", sans-serif';c.textAlign='right';c.textBaseline='middle';const time=p.timeText||(Number.isFinite(Date.parse(p.time))?new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Seoul',hour:'2-digit',minute:'2-digit',hour12:false}).format(new Date(p.time))+' KST':'');c.fillText(time,497,y+18,184);}
   if(p.titleText){c.fillStyle='#fff300';c.fillRect(67,y,240,35);c.strokeStyle='black';c.lineWidth=1;c.strokeRect(67,y,240,35);c.fillStyle='black';c.font='700 24px \"Malgun Gothic\", \"맑은 고딕\", sans-serif';c.textAlign='center';c.textBaseline='middle';c.fillText(p.titleText,187,y+18,228);}
  }c.restore();
 }

 draw(handles=this.editing){
  this.canvas.hidden=!this.editing&&!this.changed;el('page'+this.page).hidden=this.editing||this.changed;
  const c=this.ctx;c.clearRect(0,0,this.canvas.width,this.canvas.height);if(!this.background||!this.scene)return;c.drawImage(this.background,0,0,this.canvas.width,this.canvas.height);for(const g of this.scene.texts||[])if(g.kind==='anomaly')this.drawText(g);this.drawPanels();
  if(this.page===1)for(const b of this.scene.boundaries){const p=b.points;c.beginPath();c.moveTo(...p[0]);c.bezierCurveTo(...p[1],...p[2],...p[3]);c.strokeStyle=b.color;c.lineWidth=b.width;c.stroke();}
  c.save();if(this.page===2){const b=this.bounds();c.beginPath();c.rect(b.x,b.y,b.w,b.h);c.clip();}
  for(let i=0;i<this.scene.groups.length;i++){const g=this.scene.groups[i],im=this.sprites.get(g.src);if(im)c.drawImage(im,g.x,g.y,g.w,g.h);}c.restore();
  for(const g of this.scene.texts||[])if(g.kind!=='anomaly')this.drawText(g);
  for(const g of this.scene.texts||[])if(g.kind==='anomaly')this.drawAnomalyLabel(g);
  if(handles)this.drawSelection();
  if(handles&&this.page===1)for(const [bi,b] of this.scene.boundaries.entries())if(this.selection().some(s=>s.type==='boundary'&&s.index===bi)){c.strokeStyle='#6d28d9';c.lineWidth=1;c.setLineDash([6,6]);c.beginPath();c.moveTo(...b.points[0]);for(const xy of b.points.slice(1))c.lineTo(...xy);c.stroke();c.setLineDash([]);for(const xy of b.points){c.beginPath();c.arc(...xy,(xy===b.points[0]||xy===b.points[3]?8:5)*1920/Math.max(1,this.canvas.getBoundingClientRect().width),0,2*Math.PI);c.fillStyle='white';c.fill();c.strokeStyle='#7c3aed';c.lineWidth=3;c.stroke();}}
 }
 async load(day,version,token,custom){
  this.clear();this.day=day;
  try{
   const r=custom?{ok:true,json:()=>custom.scene}:await reportFetch(`${reportRoot}/${day}/editor${this.page===2?'2':''}.json?v=${version}`);if(!r.ok)throw Error('editor');const data=await r.json();
   if(!Array.isArray(data.groups)||!Array.isArray(data.boundaries)||!data.palette)throw Error('schema');
   data.palette={...data.palette,...editorSymbols};data.texts=Array.isArray(data.texts)?data.texts:[];
   const bg=custom?.bg||await image(`${reportRoot}/${day}/${data.background}?v=${version}`);if(token!==loadToken)return;
   this.original=data;this.original.revision=data.revision||1;this.scene=clone(data);this.background=bg;if(tfMode){this.canvas.width=data.width||1920;this.canvas.height=data.height||1080;el("page"+this.page).width=this.canvas.width;el("page"+this.page).height=this.canvas.height;}
   try{const saved=JSON.parse(localStorage.getItem(this.storageKey()));if(saved&&Array.isArray(saved.groups)&&Array.isArray(saved.boundaries)&&saved.groups.every(g=>['x','y','w','h'].every(k=>Number.isFinite(g[k]))&&g.w>0&&g.h>0&&typeof g.src==='string')){this.scene=migrateAnomalyScene(data,saved);this.scene.palette=clone(data.palette);this.scene.labels=data.labels?clone(data.labels):undefined;this.changed=true;}}catch{}
   this.scene.texts=(Array.isArray(this.scene.texts)?this.scene.texts:[]).filter(g=>g&&typeof g.text==='string'&&(g.kind==='anomaly'||g.text.trim())&&g.text.length<=(g.kind==='anomaly'?500:200)&&['x','y','w','h'].every(k=>Number.isFinite(g[k]))&&g.w>0&&g.h>0);this.scene.texts.forEach(g=>this.constrain(g,'text'));
   this.scene.panels=this.scene.panels||clone(data.panels||[]);if(this.page===2){this.scene.boundaries=[];this.scene.panels=[];this.scene.groups.forEach(g=>this.constrain(g));}
   await Promise.all([...this.original.groups,...this.scene.groups,...this.scene.panels.filter(p=>p.updated)].map(g=>this.sprite(g.src)));if(token!==loadToken)return;
   this.node('iconChoice').replaceChildren();for(const name of Object.keys(this.scene.palette)){const option=document.createElement('option');option.value=name;option.textContent=labels[name]||name;this.node('iconChoice').append(option);}
   this.node('edit').disabled=false;this.node('editStatus').textContent=this.page===2?'아이콘·화살표·글상자를 선택한 뒤 모서리(비율 유지) 또는 변 중앙의 네모를 끌어 크기를 조절하세요. 객체를 끌면 이동합니다. 주석 문구를 입력하고 글상자 삽입을 누르면 페이지 어디에나 주석을 놓을 수 있습니다.':'아이콘·화살표·글상자를 선택한 뒤 모서리(비율 유지) 또는 변 중앙의 네모를 끌어 크기를 조절하세요. 객체를 끌면 이동하고, 경계선은 보라색 조절점으로 수정합니다. 주석은 문구를 입력하고 글상자 삽입을 누르세요.';this.controls();this.draw();
  }catch{if(token===loadToken){this.scene=null;this.node('editStatus').textContent='이 날짜의 편집 정보를 불러오지 못했습니다.';}}
 }
 async download(edited=false){
  const day=this.day||el('date').value;
  try{let output;if(edited&&this.scene){this.draw(false);output=document.createElement('canvas');output.width=this.canvas.width;output.height=this.canvas.height;output.getContext('2d').drawImage(this.canvas,0,0);}
   else{const src=el('page'+this.page).src;output=document.createElement('canvas');const raster=await image(src);output.width=raster.naturalWidth||raster.width;output.height=raster.naturalHeight||raster.height;output.getContext('2d').drawImage(raster,0,0,output.width,output.height);}
   const blob=await new Promise(resolve=>output.toBlob(resolve,'image/png'));if(!blob)throw Error('PNG');const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=`${tfMode?'KPX_TF':'KPX_weather'}_${day}_0${this.page}${edited?'_edited':''}.png`;a.click();setTimeout(()=>URL.revokeObjectURL(url),10000);
  }catch{el('status').textContent='PNG 저장에 실패했습니다. 이미지를 모두 불러온 뒤 다시 시도해 주세요.';}finally{this.draw();}
 }
}
// Selection and clipboard are local to the report editor; text inputs retain native shortcuts.
let activeEditor=null,objectClipboard=[],clipboardPage=null;
const reportFont='"Malgun Gothic", "맑은 고딕", sans-serif';
const selectionKey=s=>s.type+':'+s.index;
Object.assign(labels,{mist:'박무',sun_rain:'해·비',sun_snow:'해·눈',sun_snow_rain_a:'해·눈비 ①',sun_snow_rain_b:'해·눈비 ②',snow_rain_b:'눈·비 ②'});
const originalControls=ReportEditor.prototype.controls,originalDraw=ReportEditor.prototype.draw;
const originalLoad=ReportEditor.prototype.load,originalChoose=ReportEditor.prototype.chooseIcon,originalEditText=ReportEditor.prototype.editText;
Object.assign(ReportEditor.prototype,{
 selection(){
  // Existing add/undo actions set `selected`; reconcile without stale object indexes.
  if(!this.selected)this.selections=[];
  else if(!(this.selections||[]).some(s=>selectionKey(s)===selectionKey(this.selected)))this.selections=[this.selected];
  return (this.selections||[]).filter(s=>this.objects(s.type)[s.index]);
 },
 setSelection(list){this.selections=list;this.selected=list.at(-1)||null;},
 objectRect(s){const g=this.objects(s.type)[s.index];if(s.type==='boundary'){const xs=g.points.map(p=>p[0]),ys=g.points.map(p=>p[1]);return {x:Math.min(...xs),y:Math.min(...ys),w:Math.max(1,Math.max(...xs)-Math.min(...xs)),h:Math.max(1,Math.max(...ys)-Math.min(...ys))};}return {x:g.x,y:g.y,w:g.w,h:g.h};},
 selectionRect(){const all=this.selection().map(s=>this.objectRect(s));if(!all.length)return null;const x=Math.min(...all.map(g=>g.x)),y=Math.min(...all.map(g=>g.y));return {x,y,w:Math.max(...all.map(g=>g.x+g.w))-x,h:Math.max(...all.map(g=>g.y+g.h))-y};},
 controls(){
  originalControls.call(this);const list=this.selection();const count=list.length;
  if(!this.node('selectionLabel'))return;
  this.node('selectionLabel').textContent=count?`${count}개 선택됨`:'객체를 선택하세요';
  this.node('size').disabled=!count;this.node('remove').disabled=!count;
  this.node('copyObjects').disabled=!count;this.node('pasteObjects').disabled=!objectClipboard.length;
  const isText=count===1&&list[0].type==='text';this.node('updateText').disabled=!isText;
  if(isText)this.node('textTools').hidden=false;
  else if(count)this.node('textTools').hidden=true;
 },
 singleAnomaly(){const list=this.selection();return list.length===1&&list[0].type==='text'&&this.objects('text')[list[0].index]?.kind==='anomaly';},
 selectionHandles(){const g=this.selectionRect();if(!g)return [];const handles=[['nw',g.x,g.y],['ne',g.x+g.w,g.y],['se',g.x+g.w,g.y+g.h],['sw',g.x,g.y+g.h]];if(this.selection().length===1&&this.selected.type==='boundary')return [];handles.push(['w',g.x,g.y+g.h/2],['e',g.x+g.w,g.y+g.h/2],['n',g.x+g.w/2,g.y],['s',g.x+g.w/2,g.y+g.h]);return handles;},
 drawSelection(){
  const g=this.selectionRect();if(!g)return;const c=this.ctx,unit=1920/Math.max(1,this.canvas.getBoundingClientRect().width);
  c.save();c.strokeStyle='#2769b0';c.fillStyle='#fff';c.lineWidth=1.5*unit;c.setLineDash([5*unit,3*unit]);
  for(const s of this.selection()){const b=this.objectRect(s);c.strokeRect(b.x,b.y,b.w,b.h);}
  c.setLineDash([]);c.strokeRect(g.x,g.y,g.w,g.h);for(const [,x,y] of this.selectionHandles()){c.fillRect(x-4*unit,y-4*unit,8*unit,8*unit);c.strokeRect(x-4*unit,y-4*unit,8*unit,8*unit);}c.restore();
 },
 anomalyLabelRect(g){
   const c=this.ctx;c.save();c.font=`700 24px ${reportFont}`;const w=Math.min(1904,Math.max(128,c.measureText(g.text).width+16));c.restore();
   const b=this.bounds('text'),dx=Number.isFinite(g.labelDx)?g.labelDx:0,dy=Number.isFinite(g.labelDy)?g.labelDy:0;
   return {x:Math.max(b.x,Math.min(b.x+b.w-w,g.x+g.w/2-w/2+dx)),y:Math.max(b.y,Math.min(b.y+b.h-36,g.y+dy)),w,h:36};
  },
  anomalyLabelHit(x,y){
   for(let i=this.objects('text').length-1;i>=0;i--){const g=this.objects('text')[i];if(g.kind!=='anomaly')continue;const r=this.anomalyLabelRect(g);if(x>=r.x&&x<=r.x+r.w&&y>=r.y&&y<=r.y+r.h)return {index:i,rect:r};}return null;
  },
  hit(x,y){
  for(const type of ['text','group'])for(let i=this.objects(type).length-1;i>=0;i--){const g=this.objects(type)[i];if(x>=g.x&&x<=g.x+g.w&&y>=g.y&&y<=g.y+g.h)return {type,index:i};}
  // Sample the visible Bezier curve, not its empty bounding box.
  for(let i=this.objects('boundary').length-1;i>=0;i--){const p=this.objects('boundary')[i].points;for(let t=0;t<=1.001;t+=.01){const q=[0,1].map(k=>(1-t)**3*p[0][k]+3*(1-t)**2*t*p[1][k]+3*(1-t)*t*t*p[2][k]+t**3*p[3][k]);if(Math.hypot(x-q[0],y-q[1])<12*1920/Math.max(1,this.canvas.getBoundingClientRect().width))return {type:'boundary',index:i};}}
  return null;
 },
 snapshotSelection(){return this.selection().map(s=>({...s,original:clone(this.objects(s.type)[s.index])}));},
 moveSnapshot(items,dx,dy){
  let minX=-Infinity,maxX=Infinity,minY=-Infinity,maxY=Infinity;
  for(const s of items){const b=this.bounds(s.type),g=s.original,r=s.type==='boundary'?{x:Math.min(...g.points.map(p=>p[0])),y:Math.min(...g.points.map(p=>p[1])),w:Math.max(...g.points.map(p=>p[0]))-Math.min(...g.points.map(p=>p[0])),h:Math.max(...g.points.map(p=>p[1]))-Math.min(...g.points.map(p=>p[1]))}:g;minX=Math.max(minX,b.x-r.x);maxX=Math.min(maxX,b.x+b.w-r.x-r.w);minY=Math.max(minY,b.y-r.y);maxY=Math.min(maxY,b.y+b.h-r.y-r.h);}
  dx=Math.max(minX,Math.min(maxX,dx));dy=Math.max(minY,Math.min(maxY,dy));
  for(const s of items){const g=this.objects(s.type)[s.index];if(s.type==='boundary')g.points=s.original.points.map(p=>[p[0]+dx,p[1]+dy]);else Object.assign(g,{x:s.original.x+dx,y:s.original.y+dy});}
 },
 curveHandle(x,y,pointer){
  if(this.page!==1)return null;
  const radius=(pointer==='touch'?24:15)*1920/Math.max(1,this.canvas.getBoundingClientRect().width);
  let nearest=null;
  this.objects('boundary').forEach((line,index)=>line.points.forEach(([px,py],k)=>{
   if(k!==0&&k!==3&&!(this.selected?.type==='boundary'&&this.selected.index===index))return;
   const distance=Math.hypot(x-px,y-py);
   if(distance<=radius&&(!nearest||distance<nearest.distance))nearest={index,k,distance,dx:px-x,dy:py-y};
  }));
  return nearest;
 },
 pointerDown(e){
  if(!this.editing||!this.scene)return;activeEditor=this;this.canvas.focus({preventScroll:true});const [x,y]=this.point(e);this.drag=null;
  const multi=e.ctrlKey||e.metaKey,corner=multi?null:this.handleAt(x,y,e.pointerType);
  if(corner){this.drag={type:this.singleAnomaly()?'anomalyResize':'multiResize',corner,box:this.selectionRect(),items:this.snapshotSelection(),remembered:false};}
  else{
   const point=multi?null:this.curveHandle(x,y,e.pointerType);
   if(point){this.setSelection([{type:'boundary',index:point.index}]);this.drag={type:'curvePoint',...point,remembered:false};}
   else {const label=this.anomalyLabelHit(x,y);const hit=label?{type:'text',index:label.index}:this.hit(x,y),list=this.selection();
    if(multi){if(hit){const key=selectionKey(hit);this.setSelection(list.some(s=>selectionKey(s)===key)?list.filter(s=>selectionKey(s)!==key):[...list,hit]);}this.controls();this.draw();return;}
    if(label){this.setSelection([hit]);this.drag={type:'anomalyLabelMove',index:label.index,x,y,rect:label.rect,remembered:false};}
    else {if(!hit)this.setSelection([]);else if(!list.some(s=>selectionKey(s)===selectionKey(hit)))this.setSelection([hit]);
    if(hit)this.drag={type:'multiMove',x,y,items:this.snapshotSelection(),remembered:false};}
   }
  }
  if(this.drag){e.preventDefault();this.canvas.setPointerCapture(e.pointerId);}this.controls();this.draw();
 },
 transformSelection(items,box,scale,ax,ay,sy=scale){
  for(const s of items){const src=s.original,g=this.objects(s.type)[s.index];if(s.type==='boundary')g.points=src.points.map(p=>[ax+(p[0]-box.x)*scale,ay+(p[1]-box.y)*sy]);else Object.assign(g,{x:ax+(src.x-box.x)*scale,y:ay+(src.y-box.y)*sy,w:src.w*scale,h:src.h*sy});}
 },
 resizeBounds(){const all=this.selection().map(s=>this.bounds(s.type));return {x:Math.max(...all.map(b=>b.x)),y:Math.max(...all.map(b=>b.y)),w:Math.min(...all.map(b=>b.x+b.w))-Math.max(...all.map(b=>b.x)),h:Math.min(...all.map(b=>b.y+b.h))-Math.max(...all.map(b=>b.y))};},
 pointerMove(e){
  if(!this.editing||!this.scene)return;const [x,y]=this.point(e);if(!this.drag){const corner=this.handleAt(x,y,e.pointerType);this.canvas.style.cursor=corner?(['e','w'].includes(corner)?'ew-resize':['n','s'].includes(corner)?'ns-resize':['nw','se'].includes(corner)?'nwse-resize':'nesw-resize') :this.curveHandle(x,y,e.pointerType)?'crosshair':'grab';return;}
  const d=this.drag;if(!d.remembered){if(['multiMove','anomalyLabelMove'].includes(d.type)&&Math.hypot(x-d.x,y-d.y)<2)return;this.remember();d.remembered=true;}
  if(d.type==='multiMove')this.moveSnapshot(d.items,x-d.x,y-d.y);
  if(d.type==='anomalyLabelMove'){
   const g=this.objects('text')[d.index],r=d.rect,b=this.bounds('text');
   const left=Math.max(b.x,Math.min(b.x+b.w-r.w,r.x+x-d.x)),top=Math.max(b.y,Math.min(b.y+b.h-r.h,r.y+y-d.y));
   g.labelDx=left+r.w/2-g.x-g.w/2;g.labelDy=top-g.y;
  }
  if(d.type==='anomalyResize'){const r=resizedAnomalyRect(d.box,d.corner,x,y,this.resizeBounds());Object.assign(this.objects('text')[d.items[0].index],r);}
   if(d.type==='multiResize'){const r=d.corner.length===1?resizedAnomalyRect(d.box,d.corner,x,y,this.resizeBounds(),18):resizedGroupRect(d.box,d.corner,x,y,this.resizeBounds(),1904);this.transformSelection(d.items,d.box,r.w/d.box.w,r.x,r.y,r.h/d.box.h);}
  if(d.type==='curvePoint'){const b=this.bounds();this.objects('boundary')[d.index].points[d.k]=[Math.max(b.x,Math.min(b.x+b.w,x+d.dx)),Math.max(b.y,Math.min(b.y+b.h,y+d.dy))];}
  this.draw();this.node('undo').disabled=!this.history.length;
 },
 resize(scale){const box=this.selectionRect();if(!box||!Number.isFinite(scale)||scale<=0)return;const b=this.resizeBounds();scale=Math.min(scale,b.w/box.w,b.h/box.h);const x=Math.max(b.x,Math.min(b.x+b.w-box.w*scale,box.x+(box.w-box.w*scale)/2)),y=Math.max(b.y,Math.min(b.y+b.h-box.h*scale,box.y+(box.h-box.h*scale)/2));this.remember();this.transformSelection(this.snapshotSelection(),box,scale,x,y);this.controls();this.draw();},
 copyObjects(){const list=this.selection();if(!list.length)return;clipboardPage=this.page;objectClipboard=list.map(s=>({type:s.type,object:clone(this.objects(s.type)[s.index])}));for(const ed of Object.values(editors))ed.controls();this.node('editStatus').textContent=`${list.length}개 객체를 복사했습니다. Ctrl+V로 붙여넣으세요.`;},
 async pasteObjects(){
  if(!this.scene||!objectClipboard.length)return;const active=this.scene,token=loadToken,items=clone(objectClipboard);
  try{await Promise.all(items.filter(s=>s.type==='group').map(s=>this.sprite(s.object.src)));}catch{this.node('editStatus').textContent='복사한 이미지를 불러오지 못했습니다.';return;}if(active!==this.scene||token!==loadToken)return;
  this.remember();this.scene.texts=this.scene.texts||[];const list=[];for(const s of items){const g=s.object;g.id='copy-'+Date.now()+'-'+list.length;const objects=this.objects(s.type);objects.push(g);list.push({type:s.type,index:objects.length-1});}this.setSelection(list);
  // Fit a cross-page paste as a whole so the relative layout remains intact.
  if(clipboardPage===this.page)this.moveSnapshot(this.snapshotSelection(),24,24);else{const box=this.selectionRect(),b=this.resizeBounds(),scale=Math.min(1,b.w/box.w,b.h/box.h);this.transformSelection(this.snapshotSelection(),box,scale,Math.max(b.x,Math.min(b.x+b.w-box.w*scale,box.x+24)),Math.max(b.y,Math.min(b.y+b.h-box.h*scale,box.y+24)));}
  this.controls();this.draw();this.canvas.focus({preventScroll:true});
 },
 deleteObjects(){const list=this.selection();if(!list.length)return;this.remember();for(const type of ['group','text','boundary'])for(const s of list.filter(s=>s.type===type).sort((a,b)=>b.index-a.index))this.objects(type).splice(s.index,1);this.setSelection([]);this.controls();this.draw();},
 async chooseIcon(replace){await originalChoose.call(this,replace);this.setSelection(this.selected?[this.selected]:[]);this.controls();this.draw();},
 editText(replace){originalEditText.call(this,replace);this.setSelection(this.selected?[this.selected]:[]);this.controls();this.draw();},
 buildSourceChoices(){
  if(this.page!==1||!this.original)return;
  let box=this.node('sourceChoices');if(box)box.remove();
  box=document.createElement('section');box.id='sourceChoices';box.className='source-choices';this.sourceButtons=[];
  const title=document.createElement('h3');title.textContent='위성영상 · 왼쪽 아래 자료 선택';box.append(title);
  const hint=document.createElement('p');hint.className='source-hint';hint.textContent='공통 조회 시각으로 자료를 불러온 뒤, 위성 카드의 ‘위쪽 위성영상 교체’를 누르면 위성영상과 관측시각이 바뀝니다. 썸네일을 누르면 왼쪽 아래에 적용됩니다. 최근 30일 이내 제공 자료만 조회할 수 있습니다.';box.append(hint);
  const query=document.createElement('div');query.className='source-query';
  const field=document.createElement('label');field.textContent='조회 시각 (KST)';
  const input=document.createElement('input');input.id='sourceQueryTime';input.type='datetime-local';input.step='60';input.setAttribute('aria-label','공통 조회 시각 (KST)');
  const today=new Date(),kst=ms=>new Date(ms+9*3600000).toISOString().slice(0,16);input.max=kst(today.getTime());input.min=kst(today.getTime()-30*86400000);
  input.value=this.sourceQueryTime||((/^\d{8}$/.test(this.day)?format(this.day):input.max.slice(0,10))+'T07:00');this.sourceQueryTime=input.value;input.disabled=!!this.sourceBatch;
  input.oninput=()=>{this.sourceQueryTime=input.value;};field.append(input);
  const fetchButton=document.createElement('button');fetchButton.type='button';fetchButton.className='primary';fetchButton.textContent=this.sourceBatch?'자료 불러오는 중…':'모든 자료 불러오기';fetchButton.disabled=!!this.sourceBatch;fetchButton.onclick=()=>this.queryAllSources(input.value);
  const queryStatus=document.createElement('p');queryStatus.className='source-query-summary';queryStatus.setAttribute('role','status');queryStatus.textContent=this.sourceQueryMessage||'각 썸네일에는 실제 관측·발표 시각이 표시됩니다.';
  query.append(field,fetchButton,queryStatus);box.append(query);
  const grid=document.createElement('div');grid.className='source-grid';box.append(grid);
  for(const [id,label,provider,interval] of [['satellite','위성','기상청','2분 간격'],['radar','레이더','기상청','5분 간격'],['warning','특보현황','기상청','지정 시각 이전 최신 발표'],['pm10','미세먼지(PM10)','기상청 황사 관측망','1시간 평균'],['fog','안개(위성)','기상청 천리안2A호','10분 간격 · 위성 안개 탐지']]){
   const saved=['satellite','radar'].includes(id)?this.original.panels?.find(p=>p.id===id):this.extraSources?.find(p=>p.id===id);
   const source={id,label,provider,title:id==='radar'?'강수현황(레이더)':id==='satellite'?'위성영상':label,reason:this.sourcesLoading?'불러오는 중…':this.sourcesError||'이 날짜에 저장된 자료가 없습니다.',...saved,...this.queriedSources?.[id]};source.label=label;
   const option=document.createElement('article');option.className='source-option';
   const button=document.createElement('button');button.type='button';button.className='source-card';button.setAttribute('aria-pressed','false');button.setAttribute('aria-label',label+' 적용');
   const preview=document.createElement(source.src?'img':'span');preview.className='source-thumbnail';
   if(source.src){preview.src=window.ENERGY_PREVIEW?.images?.[source.src.split('?')[0]]||source.src;preview.alt=label+' 미리보기';preview.onerror=()=>{preview.hidden=true;button.disabled=true;status.textContent='이미지를 불러오지 못했습니다';};}
   else preview.textContent='자료 없음';
   const name=document.createElement('strong');name.textContent=label;
   const status=document.createElement('span');status.className='source-time';status.textContent=source.time?this.sourceStamp(source):source.reason||'';
   const origin=document.createElement('span');origin.className='source-provider';origin.textContent=provider;
   button.append(preview,name,status,origin);button.disabled=!source.src;button.onclick=()=>this.applyPanelSource(source);option.append(button);this.sourceButtons.push([button,source]);
   if(id==='satellite'){
    const replace=document.createElement('button');replace.type='button';replace.className='source-replace-satellite';replace.textContent='위쪽 위성영상 교체';replace.disabled=!source.src;replace.setAttribute('aria-pressed','false');replace.onclick=()=>this.applyPanelSource(source,'satellite');option.append(replace);this.sourceButtons.push([replace,source,'satellite']);
    const failed=preview.onerror;preview.onerror=()=>{failed?.();replace.disabled=true;};
   }
   const detail=document.createElement('p');detail.className='source-query-status';detail.setAttribute('role','status');detail.textContent=this.sourceStates[id]?.message||interval;
   option.append(detail);grid.append(option);
  }
  this.node('reportFields').prepend(box);this.syncReportFields();
 },
 sourceStamp(source){return (source.timeKind?source.timeKind+' ':'')+this.sourceTime(source.time);},
 async renderRadar(src,time){
  if(!/^data:image\/png;base64,/.test(src||''))throw Error('radar');
  const [layer,map]=await Promise.all([image(src),reportFetch('energy-radar-map.json').then(r=>{if(!r.ok)throw Error('map');return r.json();})]);
  if(layer.width!==640||layer.height!==640||map.schema!==1||map.width!==640||map.height!==640||!Array.isArray(map.paths))throw Error('map dimensions');
  const canvas=document.createElement('canvas');canvas.width=740;canvas.height=710;const c=canvas.getContext('2d');c.fillStyle='white';c.fillRect(0,0,740,710);c.drawImage(layer,0,30,640,640);c.save();c.beginPath();c.rect(0,30,640,640);c.clip();c.strokeStyle='#526575';c.lineWidth=.9;
  for(const path of map.paths){c.beginPath();path.forEach(([x,y],i)=>{if(i)c.lineTo(x,y+30);else c.moveTo(x,y+30);});c.stroke();}c.restore();
  // Same thresholds and colors as KMA MAP_ATTR['cmp']['SFC-HSR'].
  const red=[0,0,0,0,0,0,0,255,255,249,224,204,255,255,210,180,224,201,179,147,179,76,0,51],green=[200,155,51,255,190,140,90,255,220,205,185,170,102,50,0,0,169,105,41,0,180,78,3,51],blue=[255,245,245,0,0,0,0,0,31,0,0,0,0,0,0,0,255,255,255,228,222,177,144,51],values=[0,.1,.5,1,2,3,4,5,6,7,8,9,10,15,20,25,30,40,50,60,70,80,90,110];
  c.font='15px '+reportFont;c.textAlign='left';c.textBaseline='middle';
  for(let i=0;i<24;i++){const y=50+(23-i)*24;c.fillStyle=`rgb(${red[i]},${green[i]},${blue[i]})`;c.fillRect(654,y,22,24);c.fillStyle='#172431';c.fillText(String(values[i]),683,y+12);}
  c.font='17px '+reportFont;c.fillText('mm/h',650,30);c.textAlign='center';c.font='bold 23px '+reportFont;c.fillText('레이더 강수강도(HSR)',320,15);c.font='20px '+reportFont;c.fillText(this.sourceTime(time)+' · 기상청',370,690);return canvas.toDataURL('image/png');
 },
 async renderPM10(map,time){
  if(!map||!/^data:image\/png;base64,/.test(map.basemap)||!Array.isArray(map.rows)||map.rows.length>50)throw Error('map');
  const bg=await image(map.basemap),canvas=document.createElement('canvas');canvas.width=760;canvas.height=940;const c=canvas.getContext('2d');
  c.fillStyle='white';c.fillRect(0,0,760,940);c.drawImage(bg,-36,54,756,780);c.textAlign='center';c.textBaseline='top';c.font='bold 30px '+reportFont;c.fillStyle='#172431';c.fillText('미세먼지(PM10) 1시간 평균',380,20);
  for(const r of map.rows){
   if(typeof r.name!=='string'||r.name.length>16||![r.x,r.y].every(Number.isFinite)||r.x<0||r.x>400||r.y<0||r.y>450||!(r.value===null||Number.isFinite(r.value)&&r.value>=0&&r.value<=100000))throw Error('station');
   const value=r.value===null?'–':String(r.value),x=40+r.x*2,y=90+r.y*2;c.font='21px '+reportFont;const nameWidth=c.measureText(r.name).width;c.font='23px '+reportFont;const w=nameWidth+c.measureText(value).width+16;
   c.fillStyle='white';c.fillRect(x,y,w,34);c.strokeStyle='#cbd5e1';c.strokeRect(x,y,w,34);c.textAlign='left';c.font='21px '+reportFont;c.fillStyle='#172431';c.fillText(r.name,x+4,y+5);c.textAlign='right';c.font='23px '+reportFont;c.fillStyle=r.value===null?'#64748b':'#b42318';c.fillText(value,x+w-4,y+4);
  }
  c.fillStyle='white';c.fillRect(0,878,760,62);c.textAlign='center';c.font='24px '+reportFont;c.fillStyle='#334155';c.fillText(this.sourceTime(time)+' · 단위: ㎍/㎥',380,879);c.font='20px '+reportFont;c.fillStyle='#64748b';c.fillText('기상청 황사 관측망 · 미관측: –',380,913);return canvas.toDataURL('image/png');
 },
 async queryAllSources(value){
  if(this.page!==1||!this.scene||this.sourceBatch)return;
  const requested=Date.parse(value+':00+09:00'),now=Date.now();
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)||!Number.isFinite(requested)||requested>now||requested<now-30*86400000){this.sourceQueryMessage='최근 30일 이내의 과거 시각을 입력하세요.';this.buildSourceChoices();return;}
  const batch={value,original:this.original,token:loadToken};this.sourceBatch=batch;this.sourceQueryTime=value;this.sourceQueryMessage='같은 시각으로 위성·레이더·특보·미세먼지·안개를 불러오고 있습니다.';this.buildSourceChoices();
  const results=await Promise.allSettled(['satellite','radar','warning','pm10','fog'].map(id=>this.querySource(id,value)));
  if(this.sourceBatch!==batch||this.original!==batch.original||loadToken!==batch.token)return;
  this.sourceBatch=null;const count=results.filter(r=>r.status==='fulfilled'&&r.value===true).length;
  this.sourceQueryMessage=count===5?'다섯 자료를 불러왔습니다. 실제 자료 시각을 확인하고 썸네일을 눌러 적용하세요.':`${count}/5개 자료를 불러왔습니다. 실패한 자료는 이전 썸네일과 실제 시각을 유지합니다.`;this.buildSourceChoices();
 },
 async querySource(id,value){
  if(this.page!==1||!this.scene)return;
  const requested=Date.parse(value+':00+09:00'),now=Date.now();
  if(!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value)||!Number.isFinite(requested)||requested>now||requested<now-30*86400000){this.sourceStates[id]={message:'최근 30일 이내의 과거 시각을 입력하세요.'};this.buildSourceChoices();return;}
  const original=this.original,token=loadToken,request=(this.sourceRequests[id]||0)+1;this.sourceRequests[id]=request;
  const current=()=>token===loadToken&&original===this.original&&request===this.sourceRequests[id];
  let succeeded=false;this.sourceStates[id]={loading:true,message:'지정한 시각의 자료를 확인하고 있습니다…'};this.buildSourceChoices();
  try{
   if(!window.energyShared?.imagery)throw Error('not_connected');
   const result=await window.energyShared.imagery(id,value.replace(/\D/g,''));const actual=Date.parse(result?.time);
   if(result?.id!==id||Date.parse(result.requestedTime)!==requested||!Number.isFinite(actual)||actual>requested||actual<requested-(id==='warning'?30*86400000:id==='pm10'?3600000:id==='satellite'?120000:id==='fog'?600000:300000))throw Error('invalid');
   const src=id==='pm10'?await this.renderPM10(result.map,result.time):id==='radar'?await this.renderRadar(result.src,result.time):result.src;
   if(typeof src!=='string'||src.length>7000000||!/^data:image\/png;base64,/.test(src))throw Error('image');
   const full=await image(src);if(full.width<200||full.height<200||full.width>2200||full.height>2200)throw Error('dimensions');
   // Keep saved/shared raster images within the existing 2 MiB storage limit.
   const canvas=document.createElement('canvas'),scale=Math.min(1000/full.width,1000/full.height,1);canvas.width=Math.round(full.width*scale);canvas.height=Math.round(full.height*scale);const c=canvas.getContext('2d');c.fillStyle='white';c.fillRect(0,0,canvas.width,canvas.height);c.drawImage(full,0,0,canvas.width,canvas.height);const raster=canvas.toDataURL('image/png');if(raster.length>2750000)throw Error('size');
   if(!current())return; succeeded=true;this.queriedSources[id]={...result,src:raster,map:undefined};
   const effective=Array.isArray(result.effectiveTimes)?result.effectiveTimes.map(t=>this.sourceTime(t)).filter(Boolean).join(', '):'';
   this.sourceStates[id]={message:'불러옴 · '+this.sourceStamp(result)+(effective?' · 발효 '+effective:'')};
  }catch(e){if(!current())return;this.sourceStates[id]={message:e.message==='not_connected'||e.status===404?'시간별 조회 연결을 준비 중입니다. 저장된 썸네일은 사용할 수 있습니다.':e.status===401||e.status===403?'편집을 종료한 뒤 다시 열어 권한을 확인해 주세요.':'해당 시각의 자료를 불러오지 못했습니다. 기존 이미지가 유지됩니다.'};}
  if(current()){this.buildSourceChoices();return succeeded;}return false;
 },
 sourceTime(time){
  if(!Number.isFinite(Date.parse(time)))return '';
  const parts=new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Seoul',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}).formatToParts(new Date(time));const value=type=>parts.find(p=>p.type===type)?.value;
  return `${value('month')}-${value('day')} ${value('hour')}:${value('minute')} KST`;
 },
 async applyPanelSource(source,target='radar'){
  if(!this.scene||!source.src||!['satellite','radar'].includes(target)||(target==='satellite'&&source.id!=='satellite'))return;
  this.panelSourceRequests??={};const active=this.scene,token=loadToken,request=this.panelSourceRequests[target]=(this.panelSourceRequests[target]||0)+1;
  try{
   await this.sprite(source.src);if(token!==loadToken||active!==this.scene||request!==this.panelSourceRequests[target])return;
   this.remember();this.scene.panels=this.scene.panels||[];
   const panel={id:target,src:source.src,time:source.time||'',updated:true,custom:false,titleText:source.title||source.label,timeText:this.sourceStamp(source),sourceId:source.id,provider:source.provider||'기상청'};
   const i=this.scene.panels.findIndex(p=>p.id===target);if(i<0)this.scene.panels.push(panel);else this.scene.panels[i]=panel;
   // Inline title/time edits must not hide the newly selected image's metadata.
   for(const [index,label] of (this.scene.labels||[]).entries())if(label.y===(target==='satellite'?169:640)&&['mm','rm'].includes(label.anchor))delete this.scene.labelOverrides?.[index];
   this.controls();this.draw();this.node('editStatus').textContent=source.label+(target==='satellite'?'를 위쪽 위성영역에 관측시각과 함께 적용했습니다.':'를 왼쪽 아래에 적용했습니다.')+' 편집 저장으로 보관할 수 있습니다.';
  }catch{if(token===loadToken&&active===this.scene&&request===this.panelSourceRequests[target])this.node('editStatus').textContent='이미지를 불러오지 못했습니다. 다시 선택해 주세요.';}
 },
 async loadSourceChoices(day,version,token){
  this.extraSources=[];this.sourcesError='';this.sourcesLoading=true;this.buildSourceChoices();const original=this.original;
  try{
   const response=await reportFetch(`${reportRoot}/${day}/sources.json?v=${version}`,{signal:AbortSignal.timeout(15000)});
   if(!response.ok)throw Error('sources');const data=await response.json();
   if(data.day!==day||!Array.isArray(data.sources))throw Error('date');
   if(token!==loadToken||this.day!==day||original!==this.original)return;
   this.extraSources=data.sources.filter(s=>['warning','pm10','fog'].includes(s.id)).map(s=>({...s,src:s.available&&/^data:image\/(png|jpeg|webp);base64,/.test(s.src||'')?s.src:null}));
  }catch{if(token!==loadToken||this.day!==day||original!==this.original)return;this.sourcesError='이 날짜의 저장 자료를 불러오지 못했습니다.';}
  if(token!==loadToken||this.day!==day||original!==this.original)return;this.sourcesLoading=false;this.buildSourceChoices();
 },
 drawLabels(){
  const c=this.ctx;c.save();c.textBaseline='middle';
  for(const t of this.scene.labels||[]){c.font=`${t.bold?700:400} ${t.size}px ${reportFont}`;c.fillStyle=t.color;c.textAlign=t.anchor.startsWith('r')?'right':t.anchor.startsWith('l')?'left':'center';let text=t.text;if(text.startsWith('발표시점:')&&this.scene.publicationText)text=this.scene.publicationText;if(t.text==='전국가중기온(전일대비 증감)'){const tail='(전일대비 증감)';c.font=`700 26.6667px ${reportFont}`;const w=c.measureText(tail).width;c.fillText(tail,t.x,t.y);c.font=`700 29.3333px ${reportFont}`;c.fillText('전국가중기온',t.x-w,t.y);}else c.fillText(text,t.x,t.y);}
  c.restore();
 },
 draw(handles=this.editing){if(this.scene?.labels)this.changed=true;originalDraw.call(this,handles);},
 addAnomaly(tone){
  if(this.page!==2||!this.scene||!this.editing||!['hot','cold'].includes(tone))return;
  this.remember();this.scene.texts??=[];
  const box={id:'anomaly-added-'+Date.now(),kind:'anomaly',tone,text:tone==='hot'?'이상고온':'이상저온',x:196,y: tone==='hot'?540:780,w:176,h:140};
  this.scene.texts.push(box);this.setSelection([{type:'text',index:this.scene.texts.length-1}]);this.controls();this.draw();this.node('editStatus').textContent='추가한 이상기온 박스를 끌어 옮기고 좌우·상하 핸들로 크기를 조절하세요.';
 },
 buildPalette(){
  for(const target of ['paletteGrid','symbolGrid'])this.node(target).replaceChildren();
  for(const name of Object.keys(this.scene.palette)){
   const symbol=['arrow_right','parentheses'].includes(name),button=document.createElement('button');button.type='button';button.className='palette-item';button.title=labels[name]||'날씨 아이콘';button.setAttribute('aria-label',(labels[name]||'날씨 아이콘')+' 추가');
   const im=document.createElement('img');im.src=this.scene.palette[name];im.alt='';const label=document.createElement('span');label.textContent=labels[name]||'날씨 아이콘';button.append(im,label);button.onclick=()=>{activeEditor=this;this.node('iconChoice').value=name;this.chooseIcon(false);};this.node(symbol?'symbolGrid':'paletteGrid').append(button);
  }
  const text=document.createElement('button');text.className='palette-item';text.innerHTML='<b style="font-size:20px">T</b><span>글상자</span>';text.onclick=()=>{this.setSelection([]);this.controls();this.draw();this.node('textTools').hidden=false;this.node('textInput').value='';this.node('textInput').focus();};this.node('symbolGrid').append(text);
  if(this.page===2)for(const [tone,label,color] of [['hot','이상고온','#e60012'],['cold','이상저온','#0074bf']]){const button=document.createElement('button');button.type='button';button.className='palette-item';button.title=label+' 박스 추가';button.setAttribute('aria-label',label+' 박스 추가');const sample=document.createElement('b');sample.textContent='▭';sample.style.cssText='color:'+color+';font-size:28px;line-height:1';const name=document.createElement('span');name.textContent=label;button.append(sample,name);button.onclick=()=>{activeEditor=this;this.addAnomaly(tone);};this.node('symbolGrid').append(button);}
  if(this.page===1){const boundary=document.createElement('button');boundary.className='palette-item';boundary.textContent='경계선';boundary.onclick=()=>this.node('addBoundary').click();this.node('symbolGrid').append(boundary);}
 },
 async load(day,version,token,custom){await originalLoad.call(this,day,version,token,custom);if(this.scene&&token===loadToken){this.buildPalette();if(this.page===1)this.loadSourceChoices(day,version,token);this.node('editStatus').textContent='아이콘을 클릭해 추가하고, 화면에서 선택해 이동·크기 조절하세요.';this.controls();this.draw();}},
});
function installEditorUX(){
 for(const ed of Object.values(editors)){
  const originalEdit=ed.node('edit').onclick;ed.node('edit').onclick=()=>{originalEdit();activeEditor=ed;el('figure'+ed.page).classList.toggle('report-preview-only',!ed.editing);ed.node('palettePanel').hidden=!ed.editing;ed.node('imageSettings').hidden=tfMode||!ed.editing;el('save'+ed.page).hidden=ed.editing;ed.node('edit').textContent=ed.editing?'편집 종료':ed.title();if(ed.editing)ed.canvas.focus({preventScroll:true});};
  ed.node('remove').onclick=()=>ed.deleteObjects();ed.node('copyObjects').onclick=()=>ed.copyObjects();ed.node('pasteObjects').onclick=()=>ed.pasteObjects();
  ed.node('editorControls').addEventListener('pointerdown',()=>{activeEditor=ed;});
 }
 document.querySelectorAll('[data-page]').forEach(button=>button.onclick=()=>{const page=Number(button.dataset.page);document.querySelectorAll('[data-page]').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));for(const ed of Object.values(editors)){ed.finishInline?.(true);el('figure'+ed.page).hidden=ed.page!==page;}activeEditor=editors[page];activeEditor.draw();});
 document.addEventListener('keydown',e=>{
  const ed=activeEditor;if(!ed?.editing||!ed.scene||el('figure'+ed.page).hidden)return;
  if(e.target.closest?.('input,textarea,select,[contenteditable="true"]'))return;
  const key=e.key.toLowerCase(),mod=e.ctrlKey||e.metaKey;
  if(mod&&['c','v','z'].includes(key)){e.preventDefault();if(key==='c')ed.copyObjects();if(key==='v')ed.pasteObjects();if(key==='z')ed.node('undo').click();return;}
  if(key==='delete'){e.preventDefault();ed.deleteObjects();}
  if(key==='escape'){ed.setSelection([]);ed.node('textTools').hidden=true;ed.controls();ed.draw();}
 });
}

const editors=tfMode?{2:new ReportEditor(2)}:{1:new ReportEditor(1),2:new ReportEditor(2)};
installEditorUX();
function refreshControls(){if(tfMode){el('refreshImages').hidden=true;return;}const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul'}).format(new Date()).replaceAll('-','');el('refreshImages').hidden=!imageryEndpoint;el('refreshImages').disabled=refreshing||!editors[1].scene||el('date').value!==today;}
el('refreshImages').onclick=async()=>{
 const ed=editors[1];if(refreshing||!ed.scene||!imageryEndpoint||el('refreshImages').disabled)return;const token=loadToken;refreshing=true;refreshControls();el('status').textContent='기상청에서 최신 공개 위성·레이더 영상을 확인하고 있습니다…';
 try{
  const result=await Promise.allSettled(['satellite','radar'].map(async kind=>{const r=await fetch(imageryEndpoint+'/latest/'+kind,{credentials:'omit',signal:AbortSignal.timeout(90000)});if(!r.ok)throw Error('unavailable');const p=await r.json();if(p.id!==kind||typeof p.src!=='string'||p.src.length>5500000||!p.src.startsWith('data:image/png;base64,')||!Number.isFinite(Date.parse(p.time)))throw Error('invalid');const ms=Date.parse(p.time);if(ms>Date.now()+60000||ms<Date.now()-3600000)throw Error('stale');const full=await image(p.src);if(full.width<500||full.height<500||full.width>2000||full.height>2000)throw Error('dimensions');const thumb=document.createElement('canvas'),scale=Math.min(365/full.width,365/full.height,1);thumb.width=Math.round(full.width*scale);thumb.height=Math.round(full.height*scale);thumb.getContext('2d').drawImage(full,0,0,thumb.width,thumb.height);p.src=thumb.toDataURL('image/png');await ed.sprite(p.src);return {...p,updated:true};}));
  if(token!==loadToken)return;const good=result.filter(r=>r.status==='fulfilled').map(r=>r.value);if(!good.length)throw Error('unavailable');ed.remember();ed.scene.panels=ed.scene.panels||clone(ed.original.panels||[]);for(const p of good){const i=ed.scene.panels.findIndex(x=>x.id===p.id);if(i<0)ed.scene.panels.push(p);else ed.scene.panels[i]=p;}ed.draw();el('status').textContent=(good.length===2?'최신 위성·레이더 영상을 적용했습니다.':'불러온 영상만 갱신했습니다. 실패한 영상은 기존 상태로 유지됩니다.')+' 영상별 관측 시각을 확인해 주세요. 예보와 지도 편집 내용은 유지됩니다. 1페이지 PNG 저장으로 내려받을 수 있습니다.';
 }catch{if(token===loadToken)el('status').textContent='최신 영상을 가져오지 못했습니다. 기존 영상과 편집 내용은 유지됩니다. 잠시 후 다시 시도해 주세요.';}finally{refreshing=false;refreshControls();}
};
// Read the archived report for the selected date, never substitute a newer forecast.
async function loadCityForecast(day,version,token,custom){
 const panel=el('cityForecast'),host=el('cityForecastTable'),meta=el('cityForecastMeta');
 panel.hidden=false;if(tfMode)el('tfSummary').hidden=true;host.replaceChildren();el('cityForecastWeights').textContent='';meta.textContent='도시별 예보를 불러오고 있습니다…';
 const cell=(tag,text,cls)=>{const n=document.createElement(tag);n.textContent=text;if(cls)n.className=cls;return n;};
 const num=value=>Number.isFinite(value)?value.toFixed(1):'—';
 try{
  const r=custom?{ok:true,json:()=>custom}:await reportFetch(`${reportRoot}/${day}/report.json?v=${version}`,{signal:AbortSignal.timeout(15000)});
  if(!r.ok)throw Error('report');const data=await r.json();if(token!==loadToken)return;
  if((!custom&&data.date!==format(day))||!Array.isArray(data.forecast))throw Error('date');
  if(tfMode){el('tfTemperature').textContent='(기온) '+(data.summary?.temperature||'—')+(data.minimum_note?' ※ '+data.minimum_note:'');el('tfWeather').textContent='(개황) '+(data.summary?.weather||'—');el('tfSummary').hidden=false;}
  const cities=['서울','인천','수원','원주','대전','대구','광주','부산'];
  const rows=new Map((data.forecast_table||data.forecast).map(r=>[r.date,r]));
  const dates=tfMode?data.forecast.map(row=>row.date):Array.from({length:10},(_,i)=>new Date(Date.parse(data.date+'T00:00:00Z')+i*86400000).toISOString().slice(0,10));
  const tables=[];
  for(let offset=0;offset<dates.length;offset+=5){
   const days=dates.slice(offset,offset+5),table=document.createElement('table');
   table.setAttribute('aria-label',`${days[0]}부터 ${days.length}일간 도시별 예보`);
   const cols=document.createElement('colgroup');
   for(const cls of ['city-col',...Array.from({length:days.length},()=>['temp-col','temp-col','weather-col','weather-col']).flat()]){const col=document.createElement('col');col.className=cls;cols.append(col);}table.append(cols);
   const head=document.createElement('thead'),top=document.createElement('tr'),middle=document.createElement('tr'),bottom=document.createElement('tr');
   for(const [name,cls] of [['도시','city-name']]){const th=cell('th',name,cls);th.rowSpan=3;th.scope='col';top.append(th);}
   days.forEach((date,i)=>{
    const dow=new Date(date+'T00:00:00Z').getUTCDay(),th=cell('th',date.slice(5).replace('-','/')+' ('+'일월화수목금토'[dow]+')'+(tfMode?'':offset+i===0?' · 오늘':' 전망'),'day-start');
    if(dow===0||dow===6)th.classList.add('weekend');if(tfMode){const src=rows.get(date)?.cities?.[cities[0]];if(src)th.append(document.createTextNode(' · '+(src.product_pm==='grid'?'동네':src.product_pm==='land'?'육상':src.source==='short'?'단기':'중기')+' '+(src.issue_pm||'').slice(8)+'시'));}th.colSpan=4;th.scope='colgroup';top.append(th);
    for(const [label,cls] of [['기온','day-start'],['개황','']]){const h=cell('th',label,cls);h.colSpan=2;h.scope='colgroup';middle.append(h);}
    ['최고','최저','오전','오후'].forEach((label,j)=>{const h=cell('th',label,j===0?'day-start':'');h.scope='col';bottom.append(h);});
   });head.append(top,middle,bottom);table.append(head);const body=document.createElement('tbody');
   cities.forEach(city=>{
    const tr=document.createElement('tr');
    const th=cell('th',city,'city-name');th.scope='row';tr.append(th);
    for(const date of days){const record=rows.get(date)?.cities?.[city];
     tr.append(cell('td',num(record?.max),'temp-max day-start'),cell('td',num(record?.min)+(tfMode&&record?.min_source==='observation'?' (관측)':tfMode&&record?.min_source==='previous_land_forecast'?' (전일 17시)':tfMode&&record?.issue_am!==record?.issue_pm?' ('+record.issue_am.slice(8)+'시)':''),'temp-min'));
     const daily=record?.weather_resolution==='day'||(!record?.weather_resolution&&record?.source==='mid'&&dates.indexOf(date)>=8);
     for(const period of (daily?[0]:[0,1])){
      const text=record?.weather?.[period]||'',td=cell('td',text||'—','weather-text');
      const kind=/비|눈|소나기/.test(text)?'precip':/흐/.test(text)?'overcast':/구름\s*많/.test(text)?'cloudy':'';if(kind)td.classList.add('weather-'+kind);
      if(daily){td.colSpan=2;if(text)td.append(cell('span','종일','day-label'));}else if(tfMode&&period===0&&record?.issue_am!==record?.issue_pm){td.append(cell('span',record.issue_am.slice(8)+'시','day-label'));}
      tr.append(td);
     }
    }body.append(tr);
   });
   const total=document.createElement('tr');total.className='weighted-row';const label=cell('th','전국가중','weighted-name');label.scope='row';total.append(label);
   for(const date of days){total.append(cell('td',num(rows.get(date)?.max),'temp-max day-start'),cell('td',num(rows.get(date)?.min),'temp-min'));const blank=cell('td','');blank.colSpan=2;blank.setAttribute('aria-label','전국 개황 해당 없음');total.append(blank);}
   body.append(total);table.append(body);tables.push(table);
  }
  host.replaceChildren(...tables);
  const issue=v=>/^\d{10}$/.test(v||'')?`${v.slice(4,6)}/${v.slice(6,8)} ${v.slice(8,10)}시`:'미기록';
  meta.textContent=tfMode?`${slotLabel(day)} 생산 기준 · 단기(육상) ${(data.short_issues_kst||[data.short_issue_kst]).map(issue).join('·')} / 중기 ${issue(data.mid_issue_kst)} 발표 · 생산 ${data.generated_kst?.slice(11,16)||'미기록'} · 단위 ℃`:`${data.date} 07시 기준 · 단기 ${issue(data.short_issue_kst)} / 중기 ${issue(data.mid_issue_kst)} 발표 · 단위 ℃`;
  if(tfMode){
    if(data.minimum_note)meta.textContent+=' · '+data.minimum_note;
    const caption=el('tfForecastCaption');
    if(caption)caption.textContent=slotLabel(day)+' 생산 · 단기(육상) '+(data.short_issues_kst||[data.short_issue_kst]).map(issue).join('·')+' / 중기 '+issue(data.mid_issue_kst)+(data.minimum_note?' · '+data.minimum_note:'');
  }
  el('cityForecastWeights').textContent=cities.map(c=>c+' '+(Number.isFinite(data.weights?.[c])?(data.weights[c]*100).toFixed(2)+'%':'미기록')).join(' · ')+' · 도시별 최고·최저에 각각 적용';
 }catch{if(token===loadToken){host.replaceChildren();meta.textContent='이 날짜의 도시별 예보 원자료를 불러오지 못했습니다.';}}
}
async function show(){
 if(tfMode)rangeMode(false);
 const token=++loadToken,day=el('date').value;if(!slotValid(day))return;for(const ed of Object.values(editors))ed.clear();refreshControls();
 const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul'}).format(new Date()).replaceAll('-','');el('status').textContent=tfMode?`${slotLabel(day)} 예보 기준 TF 주간전망 · 금요일 다음 주 / 월요일 이번 주`:`${format(day)} 자료입니다. `+(index.automatic_generation?'매일 오전 7시 기준 자동 생성 · ':'자동 생성 연결 중 · ')+(day!==today?'오늘 자료가 아니므로 날짜를 확인해 주세요.':'');
 if(tfMode){
  const caption=el('tfForecastCaption');if(caption)caption.textContent=slotLabel(day)+' 예보값으로 생산';
  const now=new Date(),hour=Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Seoul',hour:'2-digit',hourCycle:'h23'}).format(now));
  const monday=new Date(Date.parse(format(today)+'T00:00:00Z')).getUTCDay()===1;
  if(monday&&hour>=8&&day===today+'05'&&!index.dates.includes(today+'08'))el('status').textContent+=' · 08시 생산본 (05시 육상예보·07시 관측 최저) 대기';
 }
 const version=encodeURIComponent(index.updated_kst||'two-page-icons-1');loadCityForecast(day,version,token);for(const n of (tfMode?[2]:[1,2])){el('page'+n).src=window.ENERGY_PREVIEW?.images?.[`${reportRoot}/${day}/0${n}.webp`]||`${reportRoot}/${day}/0${n}.webp?v=${version}`;el('save'+n).hidden=false;}el('report').hidden=false;el('print').disabled=false;
 await Promise.all(Object.values(editors).map(ed=>ed.load(day,version,token)));if(token===loadToken)await window.energyShared?.load();if(token===loadToken){refreshControls();for(const ed of Object.values(editors)){el('figure'+ed.page).classList.add('report-preview-only');ed.node('palettePanel').hidden=true;ed.node('imageSettings').hidden=true;}if(window.ENERGY_PREVIEW&&!tfMode){el('status').textContent='검토용 시안 · 2026-11-04 저장 자료 · 편집 내용은 운영 페이지에 반영되지 않습니다.';editors[1].node('edit').click();}}
}
el('date').addEventListener('change',show);el('print').onclick=()=>window.print();
window.addEventListener('beforeprint',()=>Object.values(editors).forEach(ed=>ed.draw(false)));window.addEventListener('afterprint',()=>Object.values(editors).forEach(ed=>ed.draw()));
function updatePublicationWarning(dates){
 const alert=el('publishWarning');
 if(!alert||!dates.length)return;
 const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{
   timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit',
   hour:'2-digit',minute:'2-digit',hourCycle:'h23'
 }).formatToParts(new Date()).map(p=>[p.type,p.value]));
 const today=parts.year+parts.month+parts.day;
 const minutes=Number(parts.hour)*60+Number(parts.minute);
 const missing=minutes>=8*60+10 && dates[0]<today;
 alert.hidden=!missing;
 if(missing)alert.textContent=
   `${parts.year}-${parts.month}-${parts.day} 07시 기준 에너지기상 보고서가 아직 발행되지 않았습니다. 최신 게시 자료는 ${format(dates[0])}입니다. 자동 재시도 결과를 확인해 주세요.`;
}
function rangeMode(custom){
 const ed=editors[2];
 el('pdf').hidden=custom;
 ed.node('saveLayout').textContent=custom?'브라우저 저장':window.energyShared?'공유 저장':'편집 저장';
 document.querySelectorAll('.shared-reload,.city-forecast-note').forEach(n=>n.hidden=custom);
 el('cityForecast').querySelector('h2').textContent=custom?'8대도시 기간별 예보':'8대도시 5일예보';
}
function rangeScene(rows,normals,palette){
 const bg=document.createElement('canvas');bg.width=1920;bg.height=620;
 const c=bg.getContext('2d'),w=1774/rows.length,x=i=>146+w*(i+.5);
 const scene={width:1920,height:620,revision:1,palette,groups:[],texts:[],labels:[],panels:[],boundaries:[],group_bounds:{x:146,y:62,w:1774,h:120}};
 const label=(x,y,text,size,color='#151515')=>scene.labels.push({x,y,text,size,color,bold:true,anchor:'mm'});
 c.fillStyle='white';c.fillRect(0,0,1920,620);c.fillStyle='#f8bd8a';c.fillRect(0,62,146,558);
 c.fillStyle='#222';for(const y of [0,60,181,617])c.fillRect(0,y,1920,3);
 label(73,103,'기상',34);label(73,146,'개황',34);label(73,405,'기온',34);
 const vals=rows.flatMap(r=>['min','max'].flatMap(k=>[r[k],normals[r.date][k].lower,normals[r.date][k].upper]));
 const low=Math.min(...vals),high=Math.max(...vals),y=v=>562-260*(v-low)/Math.max(1,high-low);
 function path(v,reverse=false){
  const ids=rows.map((_,i)=>i);if(reverse)ids.reverse();
  const first=ids.shift();c[reverse?'lineTo':'moveTo'](x(first),y(v[first]));
  let last=first;
  for(const i of ids){const m=(x(last)+x(i))/2;c.bezierCurveTo(m,y(v[last]),m,y(v[i]),x(i),y(v[i]));last=i;}
 }
 for(const k of ['max','min']){
  c.beginPath();path(rows.map(r=>normals[r.date][k].upper));path(rows.map(r=>normals[r.date][k].lower),true);
  c.fillStyle=k==='max'?'#f9dcdc':'#dbe8f6';c.fill();
 }
 for(const k of ['max','min']){
  const color=k==='max'?'#e60012':'#0074bf';
  c.strokeStyle=color;c.lineWidth=6;c.beginPath();path(rows.map(r=>r[k]));c.stroke();
  rows.forEach((r,i)=>{c.beginPath();c.arc(x(i),y(r[k]),9,0,7);c.fillStyle=color;c.fill();
   label(x(i),y(r[k])+((k==='max')===(r.max>=r.min)?-28:32),r[k].toFixed(1),36,color);});
 }
 const regions=['수도권','수도권','수도권','강원','충청','영남','호남','영남'];
 rows.forEach((r,i)=>{
  const date=new Date(r.date+'T00:00Z'),dow=date.getUTCDay(),cx=x(i);
  c.fillStyle='#aaa';for(let yy=3;yy<181;yy+=6)c.fillRect(cx-w/2,yy,2,3);
  label(cx,31,(date.getUTCMonth()+1)+'/'+date.getUTCDate()+'('+'일월화수목금토'[dow]+')',31,dow===0||['01-01','03-01','05-05','06-06','08-15','10-03','10-09','12-25'].includes(r.date.slice(5))?'#dc2626':dow===6?'#1561a6':'#111');
  const wet=new Set(),icons=[0,1].map(p=>{
   const texts=Object.values(r.cities).map(o=>o.weather[p]);
   texts.forEach((s,j)=>{if(/눈|비|소나기/.test(s))wet.add(regions[j]);});
   const sky=texts.map(s=>/흐/.test(s)?'cloudy':/구름/.test(s)?'sun_cloud_b':'clear');
   const counts=sky.reduce((a,k)=>{a[k]=(a[k]||0)+1;return a;},{});
   const main=Object.keys(counts).sort((a,b)=>counts[b]-counts[a])[0];
   const rain=texts.some(s=>/비|소나기/.test(s)),snow=texts.some(s=>/눈/.test(s));
   const precip=snow?rain?'snow_rain_a':'snow':rain?'rain':null;
   return precip?[main,precip]:[main];
  });
  const parts=icons[0].join()===icons[1].join()?icons[0]:[...icons[0],'arrow_right',...icons[1]];
  const widths=parts.map(k=>k==='arrow_right'?.46:1),size=Math.min(108,(w-16)/widths.reduce((a,b)=>a+b));
  let left=cx-size*widths.reduce((a,b)=>a+b)/2;
  parts.forEach((key,j)=>{
   const width=size*widths[j],small=/^(snow|rain)/.test(key),h=small?size*.62:width;
   scene.groups.push({src:palette[key]||editorSymbols[key],x:left+(width-h)/2,y:122-h/2,w:h,h});
   if(small){label(left+width*.11,122,'(',size*.53);label(left+width*.89,122,')',size*.53);}
   left+=width;
  });
  if(wet.size){const a=[...wet],bw=Math.min(w-16,265);scene.texts.push({x:cx-bw/2,y:187,w:bw,h:43,text:a.length===5?'전국 곳곳':a.length>2?a.slice(0,2).join('·')+'\n'+a.slice(2).join('·'):a.join('·')});}
  const flags=['min','max'].map(k=>r[k]<normals[r.date][k].p10?'이상저온':r[k]>normals[r.date][k].p90?'이상고온':'');
  const names=[...new Set(flags.filter(Boolean))];if(names.length)label(cx,249,names.join('·'),names.length>1?18:24,names[0]==='이상저온'?'#0074bf':'#e60012');
 });
 return {scene,bg};
}
if(tfMode&&el('rangeTF')){
 const issue=el('rangeIssue'),start=el('rangeStart'),days=el('rangeDays'),build=el('rangeBuild'),note=el('rangeNote');
 let bundle,rows=[];
 function update(){
  if(!rows.length){build.disabled=true;return [];}
  const i=rows.findIndex(r=>r.date===start.value),slice=rows.slice(i,i+Number(days.value));
  build.disabled=i<0||slice.length!==Number(days.value)||slice.some((r,j)=>Date.parse(r.date)!==Date.parse(start.value)+86400000*j||!bundle.normals[r.date]||![r.min,r.max].every(Number.isFinite));
  el('rangeEnd').textContent=build.disabled?'제공 기간을 확인하세요':'~ '+slice.at(-1).date;
  return slice;
 }
 function choose(){
  rows=bundle.reports[issue.value].rows;
  start.min=rows[0].date;start.max=rows.at(-3).date;start.value=rows[0].date;
  days.value=String(Math.min(5,rows.length));update();
 }
 for(let n=3;n<=10;n++)days.add(new Option(n+'일',n));
 issue.onchange=choose;start.oninput=days.onchange=update;el('rangeBack').onclick=show;
 el('rangeTF').ontoggle=async()=>{
  if(!el('rangeTF').open||bundle)return;
  try{
   const data=await (await reportFetch('energy_main/latest.json',{cache:'no-store'})).json();
   for(const key of Object.keys(data.reports).sort().reverse()){
    const r=data.reports[key];if(r.short_product!=='land'||r.rows.length<3)continue;
    issue.add(new Option((key===data.today_ymd?'최신 · ':'')+format(key)+' 육상 '+r.short_issue.slice(8)+'시 / 중기 '+r.mid_issue.slice(4,6)+'월 '+r.mid_issue.slice(6,8)+'일 18시',key));
   }
   if(!issue.length)throw Error();bundle=data;choose();note.textContent='자유생성본은 이 브라우저에서만 저장됩니다.';
  }catch{note.textContent='일별 예보를 불러오지 못했습니다. 닫았다가 다시 열어 주세요.';}
 };
 build.onclick=async()=>{
  const slice=update(),ed=editors[2];if(build.disabled)return;
  if(!ed.scene){note.textContent='정기본 아이콘이 준비된 뒤 다시 시도하세요.';return;}
  const cities=['서울','인천','수원','원주','대전','대구','광주','부산'];
  try{
   const forecast=slice.map(r=>({...r,cities:Object.fromEntries(cities.map(city=>{
    const v=r.cities[city];return [city,{...v,weather:v.wx,source:r.source==='land'?'short':'mid',product_pm:r.source,weather_resolution:r.display_only_day_wx?'day':'half_day'}];
   }))}));
   const custom=rangeScene(forecast,bundle.normals,ed.scene.palette);
   const title=slice[0].date+' ~ '+slice.at(-1).date;
   const key='custom-'+title.replaceAll(' ~ ','_')+'_'+[...new Set(slice.map(r=>r.issue))].join('_');
   const token=++loadToken;
   await ed.load(key,'',token,custom);if(token!==loadToken)return;if(!ed.scene)throw Error();
   rangeMode(true);el('figure2').classList.add('report-preview-only');ed.node('palettePanel').hidden=true;ed.node('imageSettings').hidden=true;el('save2').hidden=false;
   const values=k=>forecast.map(r=>r[k]),span=k=>Math.min(...values(k)).toFixed(1)+'~'+Math.max(...values(k)).toFixed(1)+'℃';
   const wet=forecast.filter(r=>Object.values(r.cities).some(v=>/비|눈|소나기/.test(v.wx.join(''))));
   const data={forecast,date:format(issue.value),weights:Object.fromEntries(cities.map((c,i)=>[c,[.4376,.0558,.0448,.0306,.0633,.0838,.0647,.2194][i]])),summary:{temperature:'전국가중 최저 '+span('min')+', 최고 '+span('max'),weather:wet.length?'8대도시 중 강수 예보가 있는 날 '+wet.map(r=>r.date.slice(5)).join(', '):'8대도시 강수 예보 없음'}};
   await loadCityForecast(issue.value+'05','',token,data);if(token!==loadToken)return;
   el('status').textContent='자유생성 · '+title;el('cityForecastMeta').textContent=el('tfForecastCaption').textContent=title+' · '+issue.selectedOptions[0].text;
   note.textContent='자유생성본은 이 브라우저에서만 저장됩니다.';ed.draw();
  }catch{note.textContent='자료 생성에 실패했습니다. 정기 발행본을 다시 불러와 주세요.';}
 };
}

(async()=>{if(document.readyState==='loading')await new Promise(resolve=>document.addEventListener('DOMContentLoaded',resolve,{once:true}));await window.energyAccess?.ready;try{const r=await reportFetch(reportRoot+'/index.json',{cache:'no-store'});if(!r.ok)throw Error('index');index=await r.json();const dates=index.dates.filter(slotValid);if(!dates.length){el('status').textContent='최근 30일 이내 게시된 자료가 없습니다.';return;}for(const d of dates){const o=document.createElement('option');o.value=d;o.textContent=slotLabel(d);el('date').append(o);}el('date').disabled=false;await show();if(!tfMode)updatePublicationWarning(dates);}catch{el('status').textContent='자료 목록을 불러오지 못했습니다. 잠시 후 새로고침해 주세요.';}})();









