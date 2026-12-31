const {test}=require('node:test');const assert=require('node:assert/strict');const vm=require('node:vm');const fs=require('node:fs');
const raw=fs.readFileSync(__dirname+'/../site/energy-weather.js','utf8');const source=raw.slice(0,raw.lastIndexOf("(async()=>{if(document.readyState"));
function setup(fetcher){
 const calls={events:{},exports:0,draws:[],downloads:[],texts:[],rects:[]},nodes={},saved=new Map();let created=0;
 function makeCanvas(id){const ctx=new Proxy({measureText(text){return {width:[...text].length*32};},fillText(text){calls.texts.push({canvas:id,text,color:this.fillStyle,font:this.font});},fillRect(){calls.rects.push({canvas:id,kind:'fill',color:this.fillStyle});},strokeRect(){calls.rects.push({canvas:id,kind:'stroke',color:this.strokeStyle});},drawImage(im,...rest){calls.draws.push({canvas:id,source:im.id||im._src,...rest});}},{get:(obj,k)=>obj[k]??(()=>{})});return {id,style:{},hidden:true,width:1920,height:1080,getContext:()=>ctx,focus(){},addEventListener(){},setPointerCapture(){},getBoundingClientRect:()=>({left:0,top:0,width:1920,height:1080}),toDataURL:()=> 'data:image/png;base64,AA',toBlob(cb){calls.exports++;cb(new Blob(['PNG'],{type:'image/png'}));}};}
 function node(id){return nodes[id]??=(id.startsWith('editorCanvas')?makeCanvas(id):{id,style:{},classList:{add(){},toggle(){}},setAttribute(){},remove(){},prepend(...items){this.children.unshift(...items);},children:[],value:'',disabled:false,hidden:false,textContent:'',focus(){},addEventListener(){},click(){if(this.download)calls.downloads.push(this.download);return this.onclick?.({preventDefault(){}});},replaceChildren(){this.value='';},append(...options){this.children.push(...options);for(const option of options){if(option.id)nodes[option.id]=option;if(!this.value)this.value=option.value;}}});}
 class Image{constructor(){this.width=678;this.height=663;}set src(x){this._src=x;queueMicrotask(()=>this.onload());}get src(){return this._src;}}
 const sandbox={document:{addEventListener(type,handler){calls.events[type]=handler;},querySelectorAll:()=>[],getElementById:node,querySelector:()=>({content:'https://example.workers.dev'}),createElement:tag=>tag==='canvas'?makeCanvas('export'):node('created-'+tag+'-'+(++created))},Image,TextEncoder,console,Intl,Date,Map,Promise,Number,JSON,Error,Boolean,AbortSignal,Blob,URL:{createObjectURL:()=> 'blob:test',revokeObjectURL(){}},setTimeout:()=>0,localStorage:{getItem:k=>saved.get(k)||null,setItem:(k,v)=>saved.set(k,v),removeItem:k=>saved.delete(k)},window:{addEventListener(){},print(){}},fetch:fetcher};
 const context=vm.createContext(sandbox);vm.runInContext(source,context);vm.runInContext(fs.readFileSync(__dirname+'/../site/inline-edit.js','utf8'),context);node('date').value=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Seoul'}).format(new Date()).replaceAll('-','');
 vm.runInContext("for(const ed of Object.values(editors)){ed.day=el('date').value;ed.original={revision:1,background:'bg'+ed.page,groups:[{id:'moved',x:ed.page===2?240:777,y:ed.page===2?260:200,w:100,h:100,src:'icon'}],boundaries:ed.page===2?[]:[{points:[[1,2],[3,4],[5,6],[7,8]],color:'blue',width:2}],panels:ed.page===2?[]:[{id:'radar',src:'old-radar',time:'old'},{id:'satellite',src:'old-satellite',time:'old'}],palette:{clear:'clear-icon',rain:'rain-icon'},forecastMarker:14.5};ed.scene=clone(ed.original);ed.background={id:'fixed-background-'+ed.page};}refreshControls();",context);
 return {nodes,calls,saved,context,run:s=>vm.runInContext(s,context)};
}
const panel=kind=>({ok:true,json:async()=>({id:kind,src:'data:image/png;base64,AA',time:new Date(Date.now()-300000).toISOString()})});
test('both pages add and edit readable text boxes with independent undo, delete and reset',()=>{
 for(const page of [1,2]){
  const t=setup(),suffix=page===2?'2':'',ed='editors['+page+']';
  const original=t.run('JSON.stringify('+ed+'.scene)'),other=t.run('JSON.stringify(editors['+(3-page)+'].scene)');
  t.nodes['textInput'+suffix].value='   ';t.nodes['addText'+suffix].click();assert.equal(t.run(ed+'.history.length'),0);
  t.nodes['textInput'+suffix].value='늦은 오후';t.nodes['addText'+suffix].click();
  assert.equal(t.run(ed+'.scene.texts[0].text'),'늦은 오후');assert.equal(t.nodes['replaceIcon'+suffix].disabled,true);assert.equal(t.nodes['size'+suffix].disabled,false);
  assert.ok(t.calls.texts.some(d=>d.text==='늦은 오후'&&d.color==='#0653b8'&&d.font.startsWith('700')));
  assert.ok(t.calls.rects.some(d=>d.kind==='fill'&&d.color==='#ffffff'));assert.ok(t.calls.rects.some(d=>d.kind==='stroke'&&d.color==='#000000'));
  t.nodes['textInput'+suffix].value='늦은 오후\n비 시작';t.nodes['updateText'+suffix].click();assert.equal(t.run(ed+'.scene.texts[0].text'),'늦은 오후\n비 시작');
  t.nodes['undo'+suffix].click();assert.equal(t.run(ed+'.scene.texts[0].text'),'늦은 오후');
  t.run(ed+".selected={type:'text',index:0}");t.nodes['remove'+suffix].click();assert.equal(t.run(ed+'.scene.texts.length'),0);
  t.nodes['undo'+suffix].click();assert.equal(t.run(ed+'.scene.texts.length'),1);
  assert.equal(t.run('JSON.stringify(editors['+(3-page)+'].scene)'),other);
  t.nodes['reset'+suffix].click();assert.equal(t.run('JSON.stringify('+ed+'.scene)'),original);
 }
});
test('text boxes drag beyond page 2 weather strip, resize at corners and remain on page',()=>{
 const t=setup();t.nodes.edit2.click();t.nodes.textInput2.value='늦은 오후';t.nodes.addText2.click();
 t.run('editors[2].pointerDown({clientX:850,clientY:330,pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:1400,clientY:850})');
 let g=JSON.parse(t.run('JSON.stringify(editors[2].scene.texts[0])'));assert.ok(g.y>444);
 const history=t.run('editors[2].history.length');
 t.run('editors[2].pointerDown({clientX:'+(g.x+g.w)+',clientY:'+(g.y+g.h)+',pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:'+(g.x+g.w*1.5)+',clientY:'+(g.y+g.h*1.5)+'})');
 let resized=JSON.parse(t.run('JSON.stringify(editors[2].scene.texts[0])'));assert.equal(resized.x,g.x);assert.equal(resized.y,g.y);assert.ok(Math.abs(resized.w/g.w-1.5)<1e-9);assert.equal(t.run('editors[2].history.length'),history+1);
 t.nodes.undo2.click();assert.deepEqual(JSON.parse(t.run('JSON.stringify(editors[2].scene.texts[0])')),g);
 t.run('editors[2].pointerDown({clientX:'+(g.x+40)+',clientY:'+(g.y+30)+',pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:3000,clientY:3000})');
 g=JSON.parse(t.run('JSON.stringify(editors[2].scene.texts[0])'));assert.ok(g.x+g.w<=1912&&g.y+g.h<=1072);
});
test('saved annotations reload outside weather strip, export and ignore malformed text objects',async()=>{
 const scene={background:'bg',groups:[],boundaries:[],palette:{},revision:1};
 const t=setup(async()=>({ok:true,json:async()=>({...scene})}));
 t.nodes.textInput2.value='늦은 오후';t.nodes.addText2.click();t.run('editors[2].scene.texts[0].y=800');t.nodes.saveLayout2.click();
 const key=t.run('editors[2].storageKey()'),stored=JSON.parse(t.saved.get(key));stored.texts.push(null,{text:'bad',w:-1,h:10,x:0,y:0});t.saved.set(key,JSON.stringify(stored));
 await t.run("editors[2].load(el('date').value,'v',loadToken)");assert.equal(t.run('editors[2].scene.texts.length'),1);assert.equal(t.run('editors[2].scene.texts[0].y'),800);
 t.nodes.edit2.click();t.nodes.edit2.click();assert.equal(t.nodes.editorCanvas2.hidden,false);
 t.calls.texts.length=0;await t.nodes.save2.click();assert.ok(t.calls.texts.some(d=>d.text==='늦은 오후'));assert.match(t.calls.downloads.at(-1),/_02_edited\.png$/);
});
test('refresh preserves map edits and page 2; closing editor and normal PNG keep updates',async()=>{
 const t=setup(async url=>panel(url.split('/').at(-1)));const before=t.run('JSON.stringify([editors[1].scene.groups,editors[1].scene.boundaries,editors[2].scene])');await t.nodes.refreshImages.click();assert.equal(t.run('JSON.stringify([editors[1].scene.groups,editors[1].scene.boundaries,editors[2].scene])'),before);assert.equal(t.run('editors[1].scene.panels.every(p=>p.updated)'),true);assert.equal(t.nodes.editorCanvas.hidden,false);
 t.nodes.edit.click();t.nodes.edit.click();assert.equal(t.nodes.editorCanvas.hidden,false);await t.nodes.save1.click();assert.equal(t.calls.exports,1);
});
test('partial and total imagery failures preserve existing content',async()=>{
 const t=setup(async url=>url.endsWith('/radar')?{ok:false}:panel('satellite'));await t.nodes.refreshImages.click();assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').src"),'old-radar');
 const fail=setup(async()=>{throw Error('unavailable');});const before=fail.run('JSON.stringify(editors[1].scene)');await fail.nodes.refreshImages.click();assert.equal(fail.run('JSON.stringify(editors[1].scene)'),before);assert.equal(fail.run('editors[1].history.length'),0);
});
test('date switch while refreshing discards the old response',async()=>{
 let release;const gate=new Promise(r=>release=r);const t=setup(async url=>{await gate;return panel(url.split('/').at(-1));});const before=t.run('JSON.stringify(editors[1].scene)');const pending=t.nodes.refreshImages.click();t.run('loadToken++');release();await pending;assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});
test('page 2 drag and resize stay inside weather area and leave page 1 unchanged',()=>{
 const t=setup();const before=t.run('JSON.stringify(editors[1].scene)');t.nodes.edit2.click();t.run('editors[2].pointerDown({clientX:250,clientY:270,pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:1900,clientY:900});editors[2].resize(1.5)');const g=JSON.parse(t.run('JSON.stringify(editors[2].scene.groups[0])'));assert.ok(g.y+g.h<=444&&g.x+g.w<=1836);assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);assert.equal(t.nodes.addBoundary2,undefined);
});
test('page 2 replacement, add, delete, undo and reset affect weather groups only',async()=>{
 const t=setup();const initial=t.run('JSON.stringify(editors[2].scene)');t.run("editors[2].selected={type:'group',index:0};editors[2].node('iconChoice').value='rain'");await t.nodes.replaceIcon2.click();assert.equal(t.run('editors[2].scene.groups[0].src'),'rain-icon');assert.equal(t.run('editors[2].scene.forecastMarker'),14.5);t.nodes.undo2.click();assert.equal(t.run('JSON.stringify(editors[2].scene)'),initial);await t.nodes.addIcon2.click();assert.equal(t.run('editors[2].scene.groups.length'),2);t.nodes.remove2.click();assert.equal(t.run('editors[2].scene.groups.length'),1);t.nodes.reset2.click();assert.equal(t.run('JSON.stringify(editors[2].scene)'),initial);
});
test('page-specific storage and page 2 PNG preserve edits after closing',async()=>{
 const t=setup();t.run("editors[2].selected={type:'group',index:0};editors[2].resize(1.25)");t.nodes.saveLayout.click();t.nodes.saveLayout2.click();assert.equal(t.saved.size,2);assert.ok([...t.saved.keys()].some(k=>k.endsWith('-page2')));t.nodes.edit2.click();t.nodes.edit2.click();assert.equal(t.nodes.editorCanvas2.hidden,false);await t.nodes.save2.click();assert.match(t.calls.downloads.at(-1),/_02_edited\.png$/);assert.ok(t.calls.draws.some(d=>d.canvas==='export'&&d.source==='editorCanvas2'));
});
test('page 2 loads saved icons without accepting saved boundary or graph objects',async()=>{
 const scene={background:'background2.webp',groups:[{x:240,y:250,w:70,h:70,src:'icon'}],boundaries:[],panels:[],palette:{clear:'icon'},revision:1};const t=setup(async()=>({ok:true,json:async()=>scene}));const key=t.run('editors[2].storageKey()');t.saved.set(key,JSON.stringify({...scene,groups:[{x:240,y:900,w:70,h:70,src:'icon'}],boundaries:[{points:[]}],panels:[{updated:true}]}));await t.run("editors[2].load(el('date').value,'v',loadToken)");assert.equal(t.run('editors[2].scene.boundaries.length'),0);assert.equal(t.run('editors[2].scene.panels.length'),0);assert.ok(t.run('editors[2].scene.groups[0].y+editors[2].scene.groups[0].h<=444'));assert.equal(t.nodes.edit2.disabled,false);
});
test('date switch during page 2 metadata loading cannot restore stale layout',async()=>{
 let release;const gate=new Promise(r=>release=r);const scene={background:'bg',groups:[],boundaries:[],palette:{}};const t=setup(async()=>{await gate;return {ok:true,json:async()=>scene};});const pending=t.run("editors[2].load('20261029','v',loadToken)");t.run("loadToken++;editors[2].clear()");release();await pending;assert.equal(t.run('editors[2].scene'),null);assert.equal(t.nodes.edit2.disabled,true);
});

test('corner drag resizes both pages with fixed aspect ratio and one undo step',()=>{
 for(const page of [1,2]){
  const t=setup(),other=page===1?2:1;
  const unchanged=t.run('JSON.stringify(editors['+other+'].scene)');
  t.nodes[page===1?'edit':'edit2'].click();
  const start=JSON.parse(t.run('JSON.stringify(editors['+page+'].scene.groups[0])'));
  t.run('editors['+page+'].pointerDown({clientX:'+(start.x+50)+',clientY:'+(start.y+50)+',pointerId:1,preventDefault(){}})');
  const history=t.run('editors['+page+'].history.length');
  t.run('editors['+page+'].pointerDown({clientX:'+(start.x+start.w)+',clientY:'+(start.y+start.h)+',pointerId:1,preventDefault(){}})');
  assert.equal(t.run('editors['+page+'].drag.type'),'multiResize');
  for(const size of [130,160])t.run('editors['+page+'].pointerMove({clientX:'+(start.x+size)+',clientY:'+(start.y+size)+'})');
  const end=JSON.parse(t.run('JSON.stringify(editors['+page+'].scene.groups[0])'));
  assert.equal(end.x,start.x);assert.equal(end.y,start.y);assert.equal(end.w,160);assert.equal(end.h,160);
  assert.equal(t.run('editors['+page+'].history.length'),history+1);
  assert.equal(t.run('JSON.stringify(editors['+other+'].scene)'),unchanged);
  t.nodes[page===1?'undo':'undo2'].click();
  assert.deepEqual(JSON.parse(t.run('JSON.stringify(editors['+page+'].scene.groups[0])')),start);
 }
});


test('custom satellite and radar uploads restore independently and survive save/export',async()=>{
 const t=setup();
 for(const kind of ['satellite','radar']){
  t.nodes[kind+'Time'].value='09:00 KST';
  await t.run("editors[1].uploadPanel('"+kind+"',{files:[{size:100,type:'image/png'}],value:'test'})");
  assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='"+kind+"').custom"),true);
  assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='"+kind+"').timeText"),'09:00 KST');
 }
 t.nodes.saveLayout.click();assert.ok([...t.saved.values()].some(s=>JSON.parse(s).panels.every(p=>p.custom)));
 const button=Object.values(t.nodes).find(n=>n.textContent==='기존 위성 복원');button.click();
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').src"),'old-satellite');
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').custom"),true);
 t.nodes.undo.click();assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').custom"),true);
 await t.nodes.save1.click();assert.ok(t.calls.downloads.at(-1).endsWith('_01_edited.png'));
});

test('Ctrl selection copies, moves and deletes a set with one undo and keeps text input native',async()=>{
 const t=setup();t.nodes.edit.click();
 t.run("editors[1].scene.groups=[{id:'a',src:'one',x:650,y:300,w:100,h:100},{id:'b',src:'two',x:900,y:450,w:120,h:80}]");
 t.run("editors[1].pointerDown({clientX:700,clientY:350,pointerId:1,preventDefault(){}});editors[1].pointerDown({clientX:950,clientY:490,ctrlKey:true,pointerId:1,preventDefault(){}})");
 assert.equal(t.run('editors[1].selection().length'),2);
 let intercepted=0;const key=(key,ctrlKey=true,input=false)=>t.calls.events.keydown({key,ctrlKey,preventDefault(){intercepted++},target:{closest(){return input?{}:null}}});
 key('c');key('v');await new Promise(r=>setImmediate(r));
 assert.equal(t.run('editors[1].scene.groups.length'),4);
 assert.equal(t.run('editors[1].scene.groups[3].x-editors[1].scene.groups[2].x'),250);
 assert.equal(t.run('editors[1].selection().length'),2);
 t.run("editors[1].pointerDown({clientX:724,clientY:374,pointerId:1,preventDefault(){}});editors[1].pointerMove({clientX:774,clientY:404})");
 assert.equal(t.run('editors[1].scene.groups[3].x-editors[1].scene.groups[2].x'),250);
 assert.equal(t.run('editors[1].scene.groups[3].y-editors[1].scene.groups[2].y'),150);
 key('Delete',false);assert.equal(t.run('editors[1].scene.groups.length'),2);
 key('z');assert.equal(t.run('editors[1].scene.groups.length'),4);
 const before=intercepted;key('c',true,true);key('Delete',false,true);assert.equal(intercepted,before);
});
test('automatic and edited publication labels use identical original font and size',()=>{
 const t=setup();t.run("editors[1].scene.labels=[{x:1880,y:63,text:'발표시점: 07시 기준',size:24,bold:true,color:'black',anchor:'rm'}];editors[1].draw()");
 const auto=t.calls.texts.find(x=>x.text==='발표시점: 07시 기준');
 t.run("editors[1].scene.publicationText='발표시점: 09시 기준';editors[1].draw()");
 const edited=t.calls.texts.find(x=>x.text==='발표시점: 09시 기준');
 assert.equal(auto.font,edited.font);assert.match(auto.font,/700 24px.*Malgun Gothic/);
});

test('all label overrides persist, undo, and forecast dates render red',()=>{
 const t=setup();t.run("editors[1].scene.labels=[{x:880,y:176,text:'오늘예보(11/4, 수)',size:29.3333,bold:true,color:'#00235b',anchor:'mm'},{x:1880,y:1053,text:'출처',size:23,color:'black',anchor:'rm'}];editors[1].remember();editors[1].setLabel(1,'출처 수정');editors[1].draw()");
 assert.equal(t.run('editors[1].labelValue(1)'),'출처 수정');
 assert.ok(t.calls.texts.some(x=>x.text==='(11/4, 수)'&&x.color==='#e60012'));
 assert.ok(t.calls.texts.some(x=>x.text==='오늘예보'&&x.color==='#00235b'));
 t.nodes.saveLayout.click();assert.ok([...t.saved.values()].some(x=>JSON.parse(x).labelOverrides?.[1]==='출처 수정'));
 t.nodes.undo.click();assert.equal(t.run('editors[1].labelValue(1)'),'출처');
});
test('PDF serializer builds exactly one 16:9 page with valid xref offsets',async()=>{
 const t=setup();const pdf=await t.run('reportPDF(new Uint8Array([255,216,255,217])).text()');
 assert.match(pdf,/\/MediaBox \[0 0 1920 1080\]/);assert.match(pdf,/\/Count 1/);
 const offset=Number(pdf.match(/startxref\n(\d+)/)[1]);assert.equal(pdf.slice(offset,offset+4),'xref');
});
test('four allowed text colors support partial ranges, undo and annotation persistence',()=>{
 const t=setup();assert.equal(t.run('TEXT_COLORS.length'),4);
 assert.equal(t.run("JSON.stringify(applyTextColor([], 'abcd',1,3,'#e60012'))"),'[null,"#e60012","#e60012"]');
 assert.equal(t.run("JSON.stringify(applyTextColor([], 'abcd',1,3,'purple'))"),'[]');
 t.nodes.textInput.value='기온 설명';t.nodes.addText.click();t.run("editors[1].colorText('#666666')");
 assert.ok(t.run("editors[1].scene.texts[0].colors.every(c=>c==='#666666')"));t.nodes.saveLayout.click();
 assert.ok([...t.saved.values()].some(s=>JSON.parse(s).texts?.[0]?.colors?.[0]==='#666666'));
 t.nodes.undo.click();assert.equal(t.run('editors[1].scene.texts[0].colors'),undefined);
});


test('reset restores deleted original sprites and removes only this page saved edits across reload',async()=>{
 for(const page of [1,2]){
  const scene={background:'bg',groups:[{x:240,y:250,w:70,h:70,src:'original-icon'}],boundaries:[],panels:[],palette:{clear:'original-icon'},revision:1};
  const t=setup(async()=>({ok:true,json:async()=>JSON.parse(JSON.stringify(scene))})),ed='editors['+page+']',suffix=page===2?'2':'';
  const key=t.run(ed+'.storageKey()');t.saved.set(key,JSON.stringify({...scene,groups:[],labelOverrides:{0:'edited'}}));t.saved.set('other-date-page','untouched');
  await t.run(ed+".load(el('date').value,'v',loadToken)");
  assert.equal(t.run(ed+'.scene.groups.length'),0);assert.equal(t.run(ed+".sprites.has('original-icon')"),true);
  t.run(ed+".setSelection([{type:'group',index:0}])");t.nodes['reset'+suffix].click();
  assert.equal(t.run(ed+'.scene.groups.length'),1);assert.equal(t.run(ed+'.selection().length'),0);assert.equal(t.saved.has(key),false);assert.equal(t.saved.get('other-date-page'),'untouched');
  assert.ok(t.calls.draws.some(d=>d.source==='original-icon'));
  t.nodes['undo'+suffix].click();assert.equal(t.run(ed+'.scene.groups.length'),0);
  await t.run(ed+".load(el('date').value,'v',loadToken)");assert.equal(t.run(ed+'.scene.groups.length'),1);assert.equal(t.run(ed+'.scene.labelOverrides'),undefined);
 }
});


test('source thumbnails apply only the lower panel and survive undo, save and export',async()=>{
 const t=setup(),before=t.run('JSON.stringify(editors[1].scene)'),other=t.run('JSON.stringify(editors[2].scene)');
 await t.run("editors[1].applyPanelSource({id:'warning',label:'특보현황',title:'특보현황',time:'2026-11-03T02:00:00+09:00',src:'data:image/png;base64,AA'})");
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').titleText"),'특보현황');
 assert.match(t.run("editors[1].scene.panels.find(p=>p.id==='radar').timeText"),/11-03/);
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').src"),'old-satellite');
 assert.equal(t.run('JSON.stringify(editors[2].scene)'),other);
 t.nodes.saveLayout.click();assert.equal(JSON.parse([...t.saved.values()][0]).panels[0].sourceId,'warning');
 await t.run('editors[1].download(true)');assert.equal(t.calls.exports,1);
 t.nodes.undo.click();assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});
test('failed or superseded image selection preserves the current panel',async()=>{
 const t=setup(),before=t.run('JSON.stringify(editors[1].scene)');
 t.run("editors[1].sprite=async()=>{throw Error('image unavailable')}");
 await t.run("editors[1].applyPanelSource({id:'warning',label:'특보현황',src:'broken'})");
 assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);assert.equal(t.run('editors[1].history.length'),0);
 t.run("var resolveSource;editors[1].sprite=()=>new Promise(r=>resolveSource=r);var pendingSource=editors[1].applyPanelSource({id:'warning',label:'특보현황',src:'slow'});loadToken++;resolveSource({});");
 await t.run('pendingSource');assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});

test('source lookup updates thumbnails before explicit application',async()=>{
 const t=setup();const value=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,13)+':00';
 t.run(`window.energyShared={imagery:async(id,tm)=>({id,requestedTime:'${value}:00+09:00',time:'${value}:00+09:00',src:'data:image/png;base64,AA',title:'위성영상'})}`);
 const before=t.run('JSON.stringify(editors[1].scene)');await t.run(`editors[1].querySource('satellite','${value}')`);
 assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);assert.equal(t.run("editors[1].queriedSources.satellite.time"),value+':00+09:00');assert.equal(t.run('editors[1].sourceButtons.length'),6);
 assert.ok(t.nodes.sourceQueryTime);assert.equal(t.nodes['sourceTime-satellite'],undefined);
 await t.run("editors[1].applyPanelSource({...editors[1].queriedSources.satellite,label:'위성'})");assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').time"),value+':00+09:00');t.nodes.undo.click();assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});
test('time lookup rejects future/mismatched times and discards responses after report switch',async()=>{
 const t=setup();const value=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,13)+':00';
 t.run(`window.energyShared={imagery:async(id)=>({id,requestedTime:'${value}:00+09:00',time:'2099-01-01T00:00:00+09:00',src:'data:image/png;base64,AA'})}`);
 await t.run(`editors[1].querySource('radar','${value}')`);assert.equal(t.run('editors[1].queriedSources.radar'),undefined);
 await t.run("editors[1].querySource('radar','2099-01-01T00:00')");assert.match(t.run('editors[1].sourceStates.radar.message'),/30일/);
 t.run(`window.energyShared={imagery:()=>new Promise(r=>window.resolveSource=r)}`);
 const pending=t.run(`editors[1].querySource('radar','${value}')`);t.run(`loadToken++;editors[1].clear();window.resolveSource({id:'radar',requestedTime:'${value}:00+09:00',time:'${value}:00+09:00',src:'data:image/png;base64,AA'})`);await pending;assert.equal(t.run('editors[1].queriedSources.radar'),undefined);assert.equal(t.run('editors[1].scene'),null);
});


test('one shared query sends the same KST time to every source and preserves failed thumbnails',async()=>{
 const t=setup(),value=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,13)+':00';
 t.run(`var sourceCalls=[];editors[1].querySource=async(id,time)=>{sourceCalls.push([id,time]);return id!=='pm10';}`);
 const before=t.run('JSON.stringify(editors[1].scene)');await t.run(`editors[1].queryAllSources('${value}')`);
 assert.deepEqual(JSON.parse(t.run('JSON.stringify(sourceCalls)')),[['satellite',value],['radar',value],['warning',value],['pm10',value],['fog',value]]);
 assert.equal(t.run('editors[1].sourceQueryTime'),value);assert.equal(t.nodes.sourceQueryTime.value,value);assert.match(t.run('editors[1].sourceQueryMessage'),/4\/5/);assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});
test('common lookup cannot repeat while pending or finish on a different report',async()=>{
 const t=setup(),value=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,13)+':00';
 t.run('var sourceCalls=0,resolvers=[];editors[1].querySource=()=>{sourceCalls++;return new Promise(r=>resolvers.push(r));}');
 const pending=t.run(`editors[1].queryAllSources('${value}')`);await t.run(`editors[1].queryAllSources('${value}')`);assert.equal(t.run('sourceCalls'),5);assert.equal(t.nodes.sourceQueryTime.disabled,true);
 t.run('loadToken++;editors[1].clear();resolvers.forEach(r=>r(true))');await pending;assert.equal(t.run('editors[1].sourceQueryMessage'),'');assert.equal(t.run('editors[1].sourceBatch'),null);
});

test('queried satellite replaces the upper panel with its time, preserves lower panel, saves and undoes',async()=>{
 const t=setup(),value=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,13)+':00';
 t.run("editors[1].scene.labels=[{y:169,anchor:'mm',text:'위성영상'},{y:169,anchor:'rm',text:'07:00 KST'},{y:640,anchor:'rm',text:'아래 시각'}];editors[1].scene.labelOverrides={0:'수동 제목',1:'수동 시각',2:'유지할 시각'}");
 const before=t.run('JSON.stringify(editors[1].scene)'),other=t.run('JSON.stringify(editors[2].scene)');
 t.run(`window.energyShared={imagery:async(id)=>({id,requestedTime:'${value}:00+09:00',time:'${value}:00+09:00',src:'data:image/png;base64,AA',title:'위성영상'})}`);
 await t.run(`editors[1].querySource('satellite','${value}')`);assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
 await t.run("editors[1].sourceButtons.find(entry=>entry[2]==='satellite')[0].click()");
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').time"),value+':00+09:00');
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').src"),'old-radar');
 assert.equal(t.run('editors[1].labelValue(0)'),'위성영상');assert.match(t.run('editors[1].labelValue(1)'),/KST/);assert.equal(t.run('editors[1].labelValue(2)'),'유지할 시각');
 assert.equal(t.run('JSON.stringify(editors[2].scene)'),other);
 t.nodes.saveLayout.click();assert.equal(JSON.parse([...t.saved.values()][0]).panels.find(p=>p.id==='satellite').time,value+':00+09:00');
 await t.run('editors[1].download(true)');assert.equal(t.calls.exports,1);
 t.nodes.undo.click();assert.equal(t.run('JSON.stringify(editors[1].scene)'),before);
});
test('separate panel selections can finish independently and last selection wins within a panel',async()=>{
 const t=setup();
 t.run("var pendingImages={};editors[1].sprite=src=>new Promise(r=>pendingImages[src]=r);var upper=editors[1].applyPanelSource({id:'satellite',label:'위성',src:'upper'},'satellite');var lower=editors[1].applyPanelSource({id:'warning',label:'특보',src:'lower'});pendingImages.lower({});pendingImages.upper({});");
 await t.run('Promise.all([upper,lower])');assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').src"),'upper');assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').src"),'lower');
 t.run("var slow=editors[1].applyPanelSource({id:'satellite',src:'slow'},'satellite');var fast=editors[1].applyPanelSource({id:'satellite',src:'fast'},'satellite');pendingImages.fast({});pendingImages.slow({});");
 await t.run('Promise.all([slow,fast])');assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').src"),'fast');
});
test('fog lookup rounds to its observed time and applies to lower panel without changing upper satellite',async()=>{
 const t=setup(),day=new Date(Date.now()-86400000+9*3600000).toISOString().slice(0,10),value=day+'T07:07';
 t.run(`window.energyShared={imagery:async(id)=>({id,requestedTime:'${value}:00+09:00',time:'${day}T07:00:00+09:00',src:'data:image/png;base64,AA',title:'안개(위성)'})}`);
 await t.run(`editors[1].querySource('fog','${value}')`);
 assert.equal(t.run('editors[1].queriedSources.fog.time'),day+'T07:00:00+09:00');
 await t.run("editors[1].sourceButtons.find(entry=>entry[1].id==='fog')[0].click()");
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='radar').titleText"),'안개(위성)');
 assert.equal(t.run("editors[1].scene.panels.find(p=>p.id==='satellite').src"),'old-satellite');
});


test('anomaly box side handles resize independently and preserve label size',()=>{
 const t=setup();t.nodes.edit2.click();
 t.run("editors[2].scene.texts=[{kind:'anomaly',tone:'hot',text:'이상고온',x:200,y:550,w:176,h:130}];editors[2].setSelection([{type:'text',index:0}]);editors[2].draw()");
 assert.equal(t.run("editors[2].selectionHandles().length"),8);
 const font=t.calls.texts.filter(x=>x.text==='이상고온').at(-1).font;
 t.run("editors[2].pointerDown({clientX:376,clientY:615,pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:744,clientY:630})");
 assert.equal(t.run("editors[2].scene.texts[0].w"),544);
 assert.equal(t.run("editors[2].scene.texts[0].h"),130);
 assert.equal(t.run("editors[2].scene.texts[0].x"),200);
 assert.equal(t.calls.texts.filter(x=>x.text==='이상고온').at(-1).font,font);
 t.nodes.undo2.click();assert.equal(t.run("editors[2].scene.texts[0].w"),176);
 t.run("editors[2].setSelection([{type:'text',index:0}]);editors[2].pointerDown({clientX:288,clientY:680,pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:320,clientY:780})");
 assert.equal(t.run("editors[2].scene.texts[0].w"),176);
 assert.equal(t.run("editors[2].scene.texts[0].h"),230);
});

test('page 2 can insert hot and cold anomaly boxes even when none were forecast',()=>{
 const t=setup();t.nodes.edit2.click();
 t.run("editors[2].addAnomaly('hot');editors[2].addAnomaly('cold')");
 assert.equal(t.run("editors[2].scene.texts.length"),2);
 assert.equal(t.run("editors[2].scene.texts[0].text"),'이상고온');
 assert.equal(t.run("editors[2].scene.texts[1].text"),'이상저온');
 assert.equal(t.run("editors[2].scene.texts[1].tone"),'cold');
 t.nodes.undo2.click();assert.equal(t.run("editors[2].scene.texts.length"),1);
 t.nodes.saveLayout2.click();assert.ok([...t.saved.values()].some(v=>JSON.parse(v).texts?.[0]?.kind==='anomaly'));
});

test('anomaly label moves independently and remains editable away from box',()=>{
 const t=setup();t.nodes.edit2.click();
 t.run("editors[2].scene.texts=[{kind:'anomaly',tone:'hot',text:'이상고온',x:200,y:550,w:360,h:130}];editors[2].draw()");
 t.run("editors[2].pointerDown({clientX:380,clientY:568,pointerId:1,preventDefault(){}});editors[2].pointerMove({clientX:480,clientY:788})");
 const g=JSON.parse(t.run("JSON.stringify(editors[2].scene.texts[0])"));
 assert.deepEqual([g.x,g.y,g.w,g.h],[200,550,360,130]);assert.equal(g.labelDx,100);assert.equal(g.labelDy,220);
 assert.equal(t.run("editors[2].inlineTarget(480,788).value"),'이상고온');
 t.nodes.saveLayout2.click();assert.ok([...t.saved.values()].some(v=>JSON.parse(v).texts?.[0]?.labelDy===220));
 t.nodes.undo2.click();assert.equal(t.run("editors[2].scene.texts[0].labelDy"),undefined);
});


test('TF callouts use a uniform font without nonuniform canvas scaling',()=>{
 const t=setup();
 const result=JSON.parse(t.run(`(()=>{const sizes=[],scales=[];const c={save(){},restore(){},setLineDash(){},fillRect(){},strokeRect(){},scale(...args){scales.push(args)},measureText(s){return {width:[...s].length*parseFloat(this.font.split(' ')[1])*.8}},fillText(){sizes.push(parseFloat(this.font.split(' ')[1]))}};drawTfTextBox(c,{x:200,y:164,w:111,h:42,text:'눈비 영남'});return JSON.stringify({sizes,scales});})()`));
 assert.deepEqual(result.scales,[]);
 assert.equal(result.sizes.length,1);
 assert.ok(result.sizes[0]>=20&&result.sizes[0]<=32);
});
test('edge drags change one dimension on both pages',()=>{
 for(const page of [1,2])for(const side of ['e','w','s','n']){
  const t=setup();
  const size=t.run(`(()=>{const ed=editors[${page}];ed.editing=true;ed.setSelection([{type:'group',index:0}]);
   const [,x,y]=ed.selectionHandles().find(h=>h[0]==='${side}');
   ed.pointerDown({clientX:x,clientY:y,preventDefault(){}});
   ed.pointerMove({clientX:x+12,clientY:y+12});return [ed.scene.groups[0].w,ed.scene.groups[0].h]})()`);
  assert.deepEqual([...size].map(Math.round),[100+(side==='e'?12:side==='w'?-12:0),100+(side==='s'?12:side==='n'?-12:0)]);
 }
});
test('curve endpoint wins over bounding corner at half scale',()=>{
 const t=setup();
 assert.equal(t.run(`(()=>{const ed=editors[1];ed.editing=true;ed.scene.boundaries[0].points=[[200,200],[300,300],[400,300],[500,400]];
 ed.setSelection([{type:'boundary',index:0}]);ed.canvas.getBoundingClientRect=()=>({left:0,top:0,width:960,height:540});
 ed.pointerDown({clientX:111,clientY:100,pointerType:'touch',preventDefault(){}});
 ed.pointerMove({clientX:131,clientY:110});return JSON.stringify(ed.scene.boundaries[0].points)})()`),'[[240,220],[300,300],[400,300],[500,400]]');
});
test('custom 3 to 10 day layouts stay inside the TF canvas',()=>{
 for(let n=3;n<=10;n++){
 const t=setup();
 assert.ok(t.run(`(()=>{const rows=Array.from({length:${n}},(_,i)=>({date:new Date(Date.UTC(2026,11,30+i)).toISOString().slice(0,10),min:-7,max:2,cities:{a:{weather:['맑음','흐리고 눈']}}}));
 const norms=Object.fromEntries(rows.map(r=>[r.date,{min:{upper:0,lower:-4,p10:-5},max:{upper:4,lower:1}}]));
 const s=rangeScene(rows,norms,{clear:'sun',snow:'snow',cloudy:'cloud'}).scene;
 return s.groups.length===rows.length*4&&s.groups.every(g=>g.src&&g.x>=146&&g.x+g.w<=1920&&g.y>=62&&g.y+g.h<=182)&&s.texts.length===rows.length;})()`));
 }
});
