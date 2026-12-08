const {chromium}=require('playwright');const {spawn,execFileSync}=require('node:child_process');const assert=require('node:assert/strict');const fs=require('node:fs');
(async()=>{
 const server=spawn('python',['-m','http.server','8765','--bind','127.0.0.1','--directory','energy_editor_stage'],{stdio:'ignore'});let browser;
 try{
  for(let i=0;i<50;i++){try{await fetch('http://127.0.0.1:8765/energy/index.json');break;}catch{await new Promise(r=>setTimeout(r,100));}}
  browser=await chromium.launch({channel:process.env.PLAYWRIGHT_CHANNEL});const page=await browser.newPage({viewport:{width:1600,height:1100}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/energy-shared-ui.js*',route=>route.fulfill({body:'',contentType:'application/javascript'}));
  // Entry gate: key verified by mocked Supabase; reloads reuse the stored, still-unlocked session.
  let unlockedAt=null;
  await page.route('https://lfxajxconibunipejdjz.supabase.co/**',async route=>{
   const req=route.request(),path=new URL(req.url()).pathname,headers={'access-control-allow-origin':'*'};
   const reply=(v,status=200)=>route.fulfill({status,headers,contentType:'application/json',body:JSON.stringify(v)});
   if(req.method()==='OPTIONS')return route.fulfill({headers:{...headers,'access-control-allow-headers':'*','access-control-allow-methods':'*'}});
   if(path.startsWith('/auth/'))return reply({access_token:'test',refresh_token:'test',expires_at:9999999999,user:{id:'11111111-1111-4111-8111-111111111111'}});
   if(path.endsWith('/energy_unlock')){if(req.postDataJSON()?.p_key!=='test-only-edit-key')return reply({message:'invalid_edit_key'},403);unlockedAt=new Date().toISOString();return reply(true);}
   if(path.endsWith('/energy_editors'))return reply(unlockedAt?[{unlocked_at:unlockedAt}]:[]);
   return reply({message:'unexpected'},500);
  });
  await page.goto('http://127.0.0.1:8765/energy-weather.html');await page.waitForFunction(()=>!document.getElementById('energyGateKey').disabled);
  await page.fill('#energyGateKey','test-only-edit-key');await page.click('#energyGateSubmit');
  await page.waitForFunction(()=>!document.getElementById('edit').disabled);await page.click('#edit');
  assert.ok(await page.locator('#paletteGrid button').count()>10);
  await page.waitForFunction(()=>!editors[1].sourcesLoading);
  assert.equal(await page.locator('.source-card').count(),5);
  assert.ok(await page.locator('.source-card img').count()>=2);
  assert.equal(await page.locator('.source-query input[type=datetime-local]').count(),1);
  assert.equal(await page.getByText('산불위험지수',{exact:true}).count(),0);
  assert.equal(await page.locator('#imageSettings').getAttribute('open'),'');
  const panelsBefore=await page.evaluate(()=>JSON.stringify(editors[1].scene.panels));
  await page.getByRole('button',{name:'위성 적용',exact:true}).click();
  await page.waitForFunction(()=>editors[1].scene.panels.find(p=>p.id==='radar').titleText==='위성영상');
  assert.ok(await page.evaluate(()=>editors[1].canvas.toDataURL('image/png').startsWith('data:image/png;')));
  await page.click('#undo');assert.equal(await page.evaluate(()=>JSON.stringify(editors[1].scene.panels)),panelsBefore);
  const lowerBefore=await page.evaluate(()=>JSON.stringify(editors[1].scene.panels.find(p=>p.id==='radar')));
  await page.evaluate(()=>{const ed=editors[1],source=ed.original.panels.find(p=>p.id==='satellite');ed.queriedSources.satellite={...source,time:'2026-11-04T08:30:00+09:00',title:'위성영상'};for(const [i,t] of ed.scene.labels.entries())if(t.y===169&&t.anchor==='rm')ed.setLabel(i,'이전 시각');ed.buildSourceChoices();});
  await page.getByRole('button',{name:'위쪽 위성영상 교체',exact:true}).click();
  await page.waitForFunction(()=>editors[1].scene.panels.find(p=>p.id==='satellite').time==='2026-11-04T08:30:00+09:00');
  assert.equal(await page.evaluate(()=>JSON.stringify(editors[1].scene.panels.find(p=>p.id==='radar'))),lowerBefore);
  assert.equal(await page.getByRole('button',{name:'위쪽 위성영상 교체',exact:true}).getAttribute('aria-pressed'),'true');
  assert.ok(await page.evaluate(()=>{const ed=editors[1],i=ed.scene.labels.findIndex(t=>t.y===169&&t.anchor==='rm');return ed.labelValue(i).includes('08:30');}));
  await page.click('#saveLayout');await page.reload();await page.waitForFunction(()=>!document.getElementById('edit').disabled);
  assert.equal(await page.evaluate(()=>editors[1].scene.panels.find(p=>p.id==='satellite').time),'2026-11-04T08:30:00+09:00');await page.click('#edit');
  const locate=async(index)=>{const t=await page.evaluate(i=>editors[1].scene.labels[i],index),b=await page.locator('#editorCanvas').boundingBox();return {x:b.x+t.x*b.width/1920-10,y:b.y+t.y*b.height/1080};};
  const title=await locate(0);await page.mouse.dblclick(title.x,title.y);const input=page.locator('.inline-report-text');await input.fill('KPX 검토 완료');await input.evaluate(e=>e.setSelectionRange(4,6));await page.getByRole('button',{name:'빨강',exact:true}).first().click();await input.press('Enter');
  assert.equal(await page.evaluate(()=>editors[1].labelValue(0)),'KPX 검토 완료');assert.equal(await page.evaluate(()=>editors[1].scene.labelColors[0][4]),'#e60012');assert.equal(await page.evaluate(()=>editors[1].scene.labelColors[0][0]||null),null);
  await page.click('#saveLayout');await page.reload();await page.waitForFunction(()=>!document.getElementById('edit').disabled);assert.equal(await page.evaluate(()=>editors[1].labelValue(0)),'KPX 검토 완료');await page.click('#edit');
  const before=await page.evaluate(()=>editors[1].scene.groups.length);await page.locator('#paletteGrid button').first().click();await page.waitForFunction(n=>editors[1].scene.groups.length===n+1,before);await page.click('#copyObjects');await page.click('#pasteObjects');await page.waitForFunction(n=>editors[1].scene.groups.length===n+2,before);
  await page.locator('#editorCanvas').focus();await page.keyboard.press('Delete');assert.equal(await page.evaluate(()=>editors[1].scene.groups.length),before+1);await page.keyboard.press('Control+z');assert.equal(await page.evaluate(()=>editors[1].scene.groups.length),before+2);
  await page.click('[data-page="2"]');await page.click('#edit2');await page.evaluate(()=>{editors[2].setSelection([{type:'group',index:0}]);editors[2].controls();});await page.click('#copyObjects2');await page.click('#pasteObjects2');
  fs.mkdirSync('energy-browser-results',{recursive:true});const event=page.waitForEvent('download');await page.click('#pdf');const download=await event;await download.saveAs('energy-browser-results/report.pdf');
  await page.pdf({path:'energy-browser-results/print.pdf',preferCSSPageSize:true,printBackground:true});
  execFileSync('python',['-c',"import fitz; a=fitz.open('energy-browser-results/report.pdf');b=fitz.open('energy-browser-results/print.pdf');assert len(a)==len(b)==1;assert abs(a[0].rect.width/a[0].rect.height-16/9)<.001;assert abs(b[0].rect.width/b[0].rect.height-16/9)<.01;print('PDF and browser print: one 16:9 page')"],{stdio:'inherit'});
  const bothEvent=page.waitForEvent('download');await page.click('#pdfAll');await (await bothEvent).saveAs('energy-browser-results/both.pdf');
  execFileSync('python',['-c',"import fitz;d=fitz.open('energy-browser-results/both.pdf');a=fitz.open('energy-browser-results/report.pdf');assert len(d)==2;assert all(abs(p.rect.width/p.rect.height-16/9)<.001 for p in d);assert d[1].get_pixmap().samples==a[0].get_pixmap().samples;assert d[0].get_pixmap().samples!=d[1].get_pixmap().samples;print('Two-page PDF: page order and current edits verified')"],{stdio:'inherit'});
  await page.screenshot({path:'energy-browser-results/page2.png',fullPage:true});await page.evaluate(()=>{for(const ed of Object.values(editors)){ed.scene.groups=[];ed.scene.labelOverrides={0:'reset regression'};localStorage.setItem(ed.storageKey(),JSON.stringify(ed.scene));}});
  await page.reload();await page.waitForFunction(()=>!document.getElementById('edit').disabled&&!document.getElementById('edit2').disabled);
  for(const n of [1,2]){
   await page.click('[data-page="'+n+'"]');await page.click(n===1?'#edit':'#edit2');await page.click(n===1?'#reset':'#reset2');
   assert.ok(await page.evaluate(n=>{const ed=editors[n];return ed.scene.groups.length===ed.original.groups.length&&ed.scene.groups.every(g=>ed.sprites.has(g.src))&&localStorage.getItem(ed.storageKey())===null&&!ed.scene.labelOverrides;},n));
  }
  await page.reload();await page.waitForFunction(()=>!document.getElementById('edit').disabled&&!document.getElementById('edit2').disabled);
  assert.ok(await page.evaluate(()=>Object.values(editors).every(ed=>ed.scene.groups.length===ed.original.groups.length&&!ed.scene.labelOverrides)));
  console.log('Reset restores original sprites and survives reload on both pages');
  await page.waitForSelector('#cityForecastTable tbody tr');
  assert.equal(await page.locator('#cityForecastTable table').count(),2);
  assert.equal(await page.locator('#cityForecastTable thead th').count(),72);
  assert.equal(await page.locator('#cityForecastTable tbody tr').count(),18);
  assert.equal(await page.locator('#cityForecastTable .region-divider').count(),0);
  assert.equal(await page.locator('#cityForecastTable .region-name').count(),0);
  assert.equal(await page.locator('#cityForecastTable tbody .city-name').first().textContent(),'서울');
  const report=await page.evaluate(async()=>{const r=await fetch('energy/'+document.getElementById('date').value+'/report.json');return r.json();});
  assert.equal(await page.locator('#cityForecastTable tbody tr').first().locator('td').first().textContent(),report.forecast[0].cities['서울'].max.toFixed(1));
  assert.equal(await page.locator('#cityForecastTable .weighted-row').first().locator('td').first().textContent(),report.forecast[0].max.toFixed(1));
  await page.locator('#cityForecast').screenshot({path:'energy-browser-results/city-forecast.png'});
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.locator('#cityForecastTable').evaluate(n=>n.scrollWidth>n.clientWidth));
  console.log('Ten-day city table, original source values, weighted values and mobile scrolling passed');
  assert.deepEqual(errors,[]);console.log('Browser editing, partial color, persistence, clipboard, PDF and print passed');
 }finally{await browser?.close();server.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});






