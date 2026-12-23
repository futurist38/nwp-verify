import {test,beforeEach} from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import worker,{satelliteUrl,pngData,parseTime} from './worker.mjs';
import scheduler,{JOBS,latestVilageIssue,tfDueSlot,tfNextWeekDay,ensureTf} from '../scheduler/worker.js';
const request=(path='/latest/radar',headers={Origin:'https://kpx-energy-met.github.io'})=>new Request('https://example.workers.dev'+path,{headers});
const env={IMAGERY_LIMITER:{limit:async()=>({success:true})}};
const bytes=new Uint8Array(24);bytes.set([137,80,78,71,13,10,26,10]);const view=new DataView(bytes.buffer);view.setUint32(16,678);view.setUint32(20,663);
const tm=()=>new Date(Date.now()+9*3600000-300000).toISOString().slice(0,16).replace(/[-T:]/g,'');
let saved,calls;
beforeEach(()=>{saved=null;calls=[];globalThis.caches={default:{match:async()=>saved?.clone(),put:async(k,r)=>{saved=r;}}};globalThis.fetch=async(url,options)=>{url=new URL(url);calls.push({url,options});if(url.pathname.endsWith('.do'))return Response.json([{tm:tm(),url:'/w/repositary/image/sat/gk2a/KO/gk2a_ami_le1b_rgb-s-daynight_ko020lc_202610290000.png'}]);return new Response(bytes);};});
test('rejects unknown routes, queries, methods and foreign origins before upstream',async()=>{
 for(const [req,code] of [[request('/latest/radar?url=https://evil.test'),404],[request('/latest/fire'),404],[request('/latest/radar',{Origin:'https://evil.test'}),403],[request('/latest/radar',{Origin:'https://futurist38.github.io'}),403],[new Request('https://example.workers.dev/latest/radar',{method:'POST'}),405]])assert.equal((await worker.fetch(req,env,{})).status,code);
 assert.equal(calls.length,0);
});
test('requires limiter, never requires an API key, and enforces rate limit',async()=>{
 assert.equal((await worker.fetch(request(),{},{})).status,503);
 assert.equal((await worker.fetch(request(),{IMAGERY_LIMITER:{limit:async()=>({success:false})}},{})).status,429);
 assert.equal((await worker.fetch(request(),env,{})).status,200);
});
test('allows only fixed satellite products and validates date/PNG bounds',()=>{
 for(const path of ['https://evil.test/x.png','//evil.test/x.png','/w/other.png'])assert.throws(()=>satelliteUrl(path));
 assert.throws(()=>pngData(new TextEncoder().encode('<html>API error</html>')));
 assert.throws(()=>parseTime('202602310900'));
 assert.equal(parseTime('202610290900').iso,'2026-10-29T09:00:00+09:00');
});
test('radar is public complete HSR with real frame time and 60-second cache',async()=>{
 const r=await worker.fetch(request(),env,{});assert.equal(r.status,200);assert.equal(r.headers.get('Access-Control-Allow-Origin'),'https://kpx-energy-met.github.io');assert.equal(r.headers.get('Cache-Control'),'public, max-age=60');
 const data=await r.json();assert.equal(data.time,parseTime(tm()).iso);assert.match(data.src,/^data:image\/png;base64,/);
 const u=calls[1].url;assert.equal(u.hostname,'radar.kma.go.kr');assert.equal(u.pathname,'/cgi-bin/center/nph-rdr_cmp2_img');for(const [k,v] of Object.entries({cmp:'HSR',map:'HR',legend:'1'}))assert.equal(u.searchParams.get(k),v);assert.equal(u.searchParams.has('authKey'),false);
 assert.equal((await worker.fetch(request(),env,{})).status,200);assert.equal(calls.length,2);
});
test('parallel requests share one upstream fetch',async()=>{
 const results=await Promise.all([worker.fetch(request(),env,{}),worker.fetch(request(),env,{})]);assert.deepEqual(results.map(r=>r.status),[200,200]);assert.equal(calls.length,2);
});
test('rejects stale/future metadata and upstream HTML instead of fabricating imagery',async()=>{
 globalThis.fetch=async()=>Response.json([{tm:'200001010000'},{tm:'209901010000'}]);assert.equal((await worker.fetch(request(),env,{})).status,502);
 globalThis.fetch=async url=>String(url).includes('.do')?Response.json([{tm:tm()}]):new Response('<html>Error</html>');assert.equal((await worker.fetch(request(),env,{})).status,502);
});
test('errors do not echo authenticated scheduler secrets or upstream details',async()=>{
 globalThis.fetch=async()=>{throw Error('private-token-test');};const r=await scheduler.fetch(request(),{...env,GH_TOKEN:'private-token-test'},{});assert.equal(r.status,502);assert.equal(await r.text(),'{"error":"image_unavailable"}');
});
test('scheduler cron still dispatches the same workflow',async()=>{
 let task;globalThis.fetch=async(url,options)=>{calls.push({url,options});return new Response(null,{status:204});};await scheduler.scheduled({cron:'25 * * * *'},{GH_TOKEN:'test-token'},{waitUntil:p=>task=p});await task;assert.match(calls[0].url,/obs-hourly.yml\/dispatches$/);assert.equal(JSON.parse(calls[0].options.body).ref,'main');
});
test('public image route cannot dispatch workflows, original protected test route remains protected',async()=>{
 await scheduler.fetch(request('/latest/radar?wf=daily.yml&key=test'),{...env,GH_TOKEN:'test-token',TEST_KEY:'test'},{});assert.equal(calls.length,0);
 const r=await scheduler.fetch(request('/?wf=daily.yml'),{...env,GH_TOKEN:'test-token',TEST_KEY:'test'},{});assert.equal(await r.text(),'nwp-verify scheduler alive\n');assert.equal(calls.length,0);
});

test('energy cron requests the workflow when today report is missing',async()=>{
 const requests=[];
 globalThis.fetch=async(url,options)=>{
  const u=String(url);requests.push(u);
  if(u.includes('/energy/'))return new Response(null,{status:404});
  if(u.includes('/runs?'))return Response.json({workflow_runs:[]});
  if(u.endsWith('/dispatches'))return new Response(null,{status:204});
  throw Error('unexpected URL');
 };
 let pending;await scheduler.scheduled({cron:'10 22,23 * * *',scheduledTime:Date.now()},
  {GH_TOKEN:'fake-token'},{waitUntil:p=>pending=p});await pending;
 assert.ok(requests.some(url=>url.endsWith('/energy-daily.yml/dispatches')));
});
test('energy cron skips duplicate when report is already published',async()=>{
 const requests=[];
 const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(p=>[p.type,p.value]));
 const day=parts.year+'-'+parts.month+'-'+parts.day;
 globalThis.fetch=async(url)=>{
  requests.push(String(url));
  return Response.json({date:day,forecast:Array(9).fill({}),forecast_table:Array(10).fill({})});
 };
 let pending;await scheduler.scheduled({cron:'40 22 * * *',scheduledTime:Date.now()},
  {GH_TOKEN:'fake-token'},{waitUntil:p=>pending=p});await pending;
 assert.equal(requests.length,1);
 assert.ok(requests[0].includes('/energy/'));
});
test('energy cron skips duplicate while recent Actions run is active',async()=>{
 const requests=[];
 globalThis.fetch=async(url)=>{
  const u=String(url);requests.push(u);
  if(u.includes('/energy/'))return new Response(null,{status:404});
  if(u.includes('/runs?'))return Response.json({workflow_runs:[{status:'in_progress',created_at:new Date().toISOString()}]});
  throw Error('unexpected dispatch');
 };
 let pending;await scheduler.scheduled({cron:'10 22,23 * * *',scheduledTime:Date.now()},
  {GH_TOKEN:'fake-token'},{waitUntil:p=>pending=p});await pending;
 assert.equal(requests.filter(u=>u.endsWith('/dispatches')).length,0);
});

test('merged energy cron handles both 07:10 and 08:10 schedules with one trigger',async()=>{
 const fired=[];
 globalThis.fetch=async(url)=>{
   const u=String(url);fired.push(u);
   if(u.includes('/energy/'))return new Response(null,{status:404});
   if(u.includes('/runs?'))return Response.json({workflow_runs:[]});
   if(u.endsWith('/dispatches'))return new Response(null,{status:204});
   throw Error('unexpected URL');
 };
 const d=new Date();
 const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(d).map(p=>[p.type,p.value]));
 const date=`${parts.year}-${parts.month}-${parts.day}`;
 for(const hour of [7,8]){
   fired.length=0;
   let task;
   const time=Date.parse(`${date}T0${hour}:10:00+09:00`);
   await scheduler.scheduled({cron:'10 22,23 * * *',scheduledTime:time},
     {GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
   await task;
   assert.equal(fired.filter(u=>u.endsWith('/energy-daily.yml/dispatches')).length,1);
 }
});

test('wrangler.toml keeps within 5-cron limit and matches JOBS keys exactly',()=>{
 const toml=fs.readFileSync(new URL('../scheduler/wrangler.toml',import.meta.url),'utf8');
 const block=toml.match(/crons\s*=\s*\[([\s\S]*?)\]/);
 assert.ok(block,'crons array present');
 const crons=[...block[1].matchAll(/"([^"]+)"/g)].map(m=>m[1]);
 assert.equal(crons.length,5);
 assert.deepEqual(crons,Object.keys(JOBS));
});

test('merged 10 21,22,23 * * * routes 06:10 KST to daily.yml and 07:10/08:10 KST to energy-daily.yml',async()=>{
 const fired=[];
 globalThis.fetch=async(url)=>{
   const u=String(url);fired.push(u);
   if(u.includes('/energy/'))return new Response(null,{status:404});
   if(u.includes('/runs?'))return Response.json({workflow_runs:[]});
   if(u.endsWith('/dispatches'))return new Response(null,{status:204});
   throw Error('unexpected URL');
 };
 const parts=Object.fromEntries(new Intl.DateTimeFormat('en-US',{timeZone:'Asia/Seoul',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date()).map(p=>[p.type,p.value]));
 const date=`${parts.year}-${parts.month}-${parts.day}`;
 let task;
 await scheduler.scheduled({cron:'10 21,22,23 * * *',scheduledTime:Date.parse(`${date}T06:10:00+09:00`)},
   {GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
 await task;
 assert.equal(fired.filter(u=>u.endsWith('/daily.yml/dispatches')).length,1);
 assert.equal(fired.filter(u=>u.endsWith('/energy-daily.yml/dispatches')).length,0);

 for(const hour of [7,8]){
   fired.length=0;
   await scheduler.scheduled({cron:'10 21,22,23 * * *',scheduledTime:Date.parse(`${date}T0${hour}:10:00+09:00`)},
     {GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
   await task;
   assert.equal(fired.filter(u=>u.endsWith('/energy-daily.yml/dispatches')).length,1);
 }
});

test('fast vilage-d1 cron computes KST announcement slot and deduplicates :12 and :17 triggers',async()=>{
 assert.equal(latestVilageIssue(Date.parse('2026-12-14T17:12:00+09:00')),'2026121417');
 assert.equal(latestVilageIssue(Date.parse('2026-12-14T17:17:00+09:00')),'2026121417');
 assert.equal(latestVilageIssue(Date.parse('2026-12-14T17:05:00+09:00')),'2026121414');
 assert.equal(latestVilageIssue(Date.parse('2026-01-01T01:00:00+09:00')),'2025123123');

 const cron='12,17 2,5,8,11,14,17,20,23 * * *';
 const now=Date.now();
 const expectedIssue=latestVilageIssue(now);
 const requests=[];
 let published=false;
 let activeRun=false;

 globalThis.fetch=async(url)=>{
   const u=String(url);requests.push(u);
   if(u.includes('/vilage_d1/index.json')){
     return Response.json({days:published?[{base_date:expectedIssue.slice(0,8),issues:[expectedIssue]}]:[]});
   }
   if(u.includes('/vilage-d1.yml/runs?')){
     return Response.json({workflow_runs:activeRun?[{status:'in_progress',created_at:new Date().toISOString()}]:[]});
   }
   if(u.endsWith('/vilage-d1.yml/dispatches'))return new Response(null,{status:204});
   throw Error('unexpected URL '+u);
 };

 // 1) :12 trigger when announcement is not yet published -> dispatches vilage-d1.yml
 let task;
 await scheduler.scheduled({cron,scheduledTime:now},{GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
 await task;
 assert.equal(requests.filter(u=>u.endsWith('/vilage-d1.yml/dispatches')).length,1);

 // 2) :17 retry when :12 already published -> skips duplicate without hitting GitHub API
 requests.length=0;published=true;
 await scheduler.scheduled({cron,scheduledTime:now},{GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
 await task;
 assert.equal(requests.length,1);
 assert.equal(requests.filter(u=>u.endsWith('/vilage-d1.yml/dispatches')).length,0);

 // 3) :17 retry while :12 run is still in progress -> skips duplicate
 requests.length=0;published=false;activeRun=true;
 await scheduler.scheduled({cron,scheduledTime:now},{GH_TOKEN:'fake-token'},{waitUntil:p=>task=p});
 await task;
 assert.equal(requests.filter(u=>u.endsWith('/vilage-d1.yml/dispatches')).length,0);

 // 4) TEST_KEY manual route accepts vilage-d1.yml
 requests.length=0;
 const manual=await scheduler.fetch(request('/?wf=vilage-d1.yml&key=secret'),{...env,GH_TOKEN:'fake-token',TEST_KEY:'secret'},{});
 assert.equal(await manual.text(),'vilage-d1.yml -> 204\n');
 assert.equal(requests.filter(u=>u.endsWith('/vilage-d1.yml/dispatches')).length,1);
});


test('TF slots reuse five cron triggers, use KST weekday and reject stale events',()=>{
 const village='12,17 2,5,8,11,14,17,20,23 * * *', hourly='25 * * * *', daily='10 21,22,23 * * *';
 for(const [date,cron,expected] of [
  ['2026-12-21T05:12:00+09:00',village,'2026122105'],
  ['2026-12-21T07:10:00+09:00',daily,'2026122105'],
  ['2026-12-21T07:40:00+09:00','40 22 * * *','2026122105'],
  ['2026-12-21T08:10:00+09:00',daily,'2026122108'],
  ['2026-12-21T08:12:00+09:00',village,'2026122108'],
  ['2026-12-21T08:17:00+09:00',village,'2026122108'],
  ['2026-12-21T08:25:00+09:00',hourly,'2026122108'],
  ['2026-12-21T10:25:00+09:00',hourly,'2026122108'],
  ['2026-12-18T14:12:00+09:00',village,'2026121814'],
  ['2026-12-18T14:25:00+09:00',hourly,'2026121814'],
  ['2026-12-17T14:12:00+09:00',village,null],
  ['2026-12-24T14:12:00+09:00',village,'2026122414'], // 12/25(금) 휴일
  ['2026-12-24T14:25:00+09:00',hourly,'2026122414'],
  ['2026-12-25T14:12:00+09:00',village,null],
  ['2026-12-25T14:25:00+09:00',hourly,null],
  ['2026-12-31T14:12:00+09:00',village,'2026123114'], // 1/1(금) 휴일
  ['2027-02-08T08:12:00+09:00',village,'2027020808'], // 휴일 월요일도 자동 갱신은 유지
  ['2026-12-22T08:12:00+09:00',village,null]
 ]){
  const ts=Date.parse(date),event={cron,scheduledTime:ts};
  assert.equal(tfDueSlot(event,ts),expected);
  assert.equal(tfDueSlot(event,ts+31*60_000),null);
 }
});
test('TF next-week report moves before a Friday holiday',()=>{
 for(const [date,expected] of [['2026-12-21','20261224'],['2026-12-27','20261224'],['2026-12-28','20261231'],['2027-01-04','20270108'],
  ['2026-09-21','20260923'],['2027-02-01','20270205'],['2099-12-21','20991225']])
  assert.equal(tfNextWeekDay(Date.parse(date+'T00:10:00+09:00')),expected);
});
test('TF dispatch exact slot without waiting for the partial village archive; skip published or active',async()=>{
 const ts=Date.parse('2026-12-21T08:12:00+09:00'),slot='2026122108';
 const event={cron:'12,17 2,5,8,11,14,17,20,23 * * *',scheduledTime:ts};
 let published=false,active=false,previous=false;
 globalThis.fetch=async(url,options)=>{
  const u=String(url);calls.push({url:u,options});
  if(u.includes('/energy_tf/'))return published?Response.json({slot,automatic_generation:true,short_issue_kst:slot,forecast:Array(5).fill({})}):new Response(null,{status:404});
  if(u.includes('/runs?'))return Response.json({workflow_runs:active||previous?[{status:'in_progress',display_title:'TF weekly '+(active?slot:'2026122105'),created_at:new Date().toISOString()}]:[]});
  if(u.endsWith('/dispatches'))return new Response(null,{status:204});
  throw Error('unexpected '+u);
 };
 const dispatches=()=>calls.filter(c=>c.url.endsWith('/dispatches'));
 await ensureTf(event,{GH_TOKEN:'fake'},ts);
 assert.deepEqual(JSON.parse(dispatches()[0].options.body),{ref:'main',inputs:{slot}});
 calls=[];previous=true;await ensureTf(event,{GH_TOKEN:'fake'},ts);assert.equal(dispatches().length,1);
 calls=[];active=true;await ensureTf(event,{GH_TOKEN:'fake'},ts);assert.equal(dispatches().length,0);
 calls=[];active=false;published=true;await ensureTf(event,{GH_TOKEN:'fake'},ts);assert.equal(calls.length,1);
});
