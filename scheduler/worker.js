import imagery from '../imagery-service/worker.mjs';
import KR_HOLIDAYS from './kr_holidays.json' with { type: 'json' };

// GitHub Actions 예약 대행 (Cloudflare Worker, 2026-09-01)
//
// 왜 필요한가: GitHub 의 schedule 이 이 저장소에서 신뢰할 수 없다.
// 매시 예약인데 8/27~9/1 닷새간 하루 1~6회만 떴고, 발동 분도 제멋대로였다.
// 공식 문서가 "부하가 높으면 대기 작업 일부가 버려질 수 있다"고 인정한 동작이다.
// 반면 workflow_dispatch 는 언제나 즉시 실행된다 → 밖에서 정확한 시각에 깨운다.
//
// 필요한 비밀값 (Worker Settings > Variables and Secrets):
//   GH_TOKEN  — 세분화 PAT. futurist38/nwp-verify 한 곳, Actions = Read and write 만.
//   TEST_KEY  — (선택) 브라우저로 수동 시험할 때 쓸 임의 문자열. 없으면 시험 경로 비활성.
//
// 만료 주의: PAT 는 최대 1년. 만료되면 이 Worker 는 계속 돌지만 GitHub 가 401 로 거절해
// 사이트가 조용히 멈춘다. 갱신일은 구글 캘린더에 등록해 두었다.

const REPO = "futurist38/nwp-verify";

// cron 식 → 깨울 워크플로. wrangler.toml 의 crons(5개 한도)와 문자열이 정확히 같아야 한다.
export const JOBS = {
  "25 * * * *": "obs-hourly.yml",  // hourly observation refresh
  "10 21,22,23 * * *": "daily.yml", // 21 UTC(06:10 KST)=daily.yml / 22,23 UTC(07:10,08:10 KST)=energy-daily.yml
  "40 1 * * *": "daily.yml",       // 10:40 KST
  "40 22 * * *": "energy-daily.yml", // 07:40 KST verify/retry
  "12,17 2,5,8,11,14,17,20,23 * * *": "vilage-d1.yml", // 동네예보 8회 발표 직후(:12) 및 미개방 재확인(:17)
};
const LEGACY_JOBS = {
  "10 21 * * *": "daily.yml",
  "10 22,23 * * *": "energy-daily.yml",
};
const ALLOWED_WORKFLOWS = new Set([...Object.values(JOBS), ...Object.values(LEGACY_JOBS)]); // TF has mandatory slot input; scheduled paths only.
const ENERGY_CRONS = new Set(["10 22,23 * * *", "40 22 * * *"]);
const VILAGE_CRONS = new Set(["12,17 2,5,8,11,14,17,20,23 * * *"]);
const VILAGE_HOURS = [23, 20, 17, 14, 11, 8, 5, 2];

function kstDay(date) {
  const parts = Object.fromEntries(new Intl.DateTimeFormat("en-US", {
    timeZone:"Asia/Seoul",year:"numeric",month:"2-digit",day:"2-digit"
  }).formatToParts(date).map(p=>[p.type,p.value]));
  return parts.year+parts.month+parts.day;
}

export function latestVilageIssue(ms, graceMin = 10) {
  const adj = new Date(ms + 9 * 3600_000 - graceMin * 60_000);
  const h = adj.getUTCHours();
  const slot = VILAGE_HOURS.find((bh) => bh <= h);
  if (slot !== undefined) {
    const y = adj.getUTCFullYear();
    const m = String(adj.getUTCMonth() + 1).padStart(2, "0");
    const d = String(adj.getUTCDate()).padStart(2, "0");
    return `${y}${m}${d}${String(slot).padStart(2, "0")}`;
  }
  const prev = new Date(Date.UTC(adj.getUTCFullYear(), adj.getUTCMonth(), adj.getUTCDate() - 1));
  const y = prev.getUTCFullYear();
  const m = String(prev.getUTCMonth() + 1).padStart(2, "0");
  const d = String(prev.getUTCDate()).padStart(2, "0");
  return `${y}${m}${d}23`;
}

async function energyPublished(day) {
  // Directly verify the published daily report. Do not trust only a stale index.
  const url = `https://kpx-energy-met.github.io/energy/${day}/report.json?check=${Date.now()}`;
  const r = await fetch(url, {cache:"no-store",signal:AbortSignal.timeout(12000)});
  if (r.status===404) return false;
  if (!r.ok) throw Error("energy status "+r.status);
  const d = await r.json();
  return d.date===`${day.slice(0,4)}-${day.slice(4,6)}-${day.slice(6,8)}`
    && Array.isArray(d.forecast) && d.forecast.length===9
    && Array.isArray(d.forecast_table) && d.forecast_table.length===10;
}

async function workflowRunActive(wf, env, windowMs, matches = () => true) {
  // Actions-only token also grants workflow run read; avoid duplicate dispatch.
  const r=await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${wf}/runs?per_page=8`,
    {headers:{
       Authorization:`Bearer ${env.GH_TOKEN}`,
       Accept:"application/vnd.github+json",
       "X-GitHub-Api-Version":"2022-11-28",
       "User-Agent":"nwp-verify-scheduler",
     },signal:AbortSignal.timeout(12000)});
  if(!r.ok)throw Error(`${wf} runs status `+r.status);
  const body=await r.json();
  return (body.workflow_runs||[]).some(run =>
    matches(run) && run.status!=="completed" && Number.isFinite(Date.parse(run.created_at))
    && Date.now()-Date.parse(run.created_at)<windowMs
  );
}

async function ensureEnergy(event, env) {
  const ts=event.scheduledTime||Date.now();
  const day=kstDay(new Date(ts));
  if(day!==kstDay(new Date())) {
    console.warn("[energy] stale cron skipped",event.cron,day);
    return;
  }
  try{
    if(await energyPublished(day)){
      console.log("[energy] already published",day,event.cron);
      return;
    }
  }catch(err){console.warn("[energy] publication check unavailable",String(err));}
  try{
    if(await workflowRunActive("energy-daily.yml", env, 25*60*1000)){
      console.log("[energy] existing job active; skip duplicate",day,event.cron);
      return;
    }
  }catch(err){console.warn("[energy] run-state check unavailable",String(err));}
  if((event.cron==="10 22,23 * * *" || event.cron==="10 21,22,23 * * *") && new Date(ts).getUTCHours()===23)
    console.warn("[energy] still unpublished at 08:10 KST",day);
  return dispatch("energy-daily.yml",env);
}

async function vilagePublished(issue) {
  const url = `https://kpx-energy-met.github.io/vilage_d1/index.json?check=${Date.now()}`;
  const r = await fetch(url, {cache:"no-store",signal:AbortSignal.timeout(12000)});
  if (r.status===404) return false;
  if (!r.ok) throw Error("vilage status "+r.status);
  const d = await r.json();
  return Array.isArray(d.days) && d.days.some(
    day => Array.isArray(day.issues) && day.issues.includes(issue)
  );
}

async function ensureVilage(event, env) {
  const ts = event.scheduledTime || Date.now();
  if (ts < Date.now() - 18 * 3600_000) {
    console.warn("[vilage] stale cron skipped", event.cron, ts);
    return;
  }
  const issue = latestVilageIssue(ts, 10);
  try {
    if (await vilagePublished(issue)) {
      console.log("[vilage] already published", issue, event.cron);
      return;
    }
  } catch (err) {
    console.warn("[vilage] publication check unavailable", String(err));
  }
  try {
    if (await workflowRunActive("vilage-d1.yml", env, 10 * 60 * 1000)) {
      console.log("[vilage] existing job active; skip duplicate", issue, event.cron);
      return;
    }
  } catch (err) {
    console.warn("[vilage] run-state check unavailable", String(err));
  }
  return dispatch("vilage-d1.yml", env);
}

// 다음 주 그림은 금요일 14시에 만든다. 금요일이 휴일이면 그 주의 마지막 근무일로 당긴다.
// energy_runtime/tf_calendar.py 와 같은 규칙, 같은 표. 표에 없는 해는 평소대로 금요일.
const HOLIDAYS = new Set(Object.values(KR_HOLIDAYS).flatMap(year => Object.keys(year)));
export function tfNextWeekDay(ts) {
  const kst = new Date(ts + 9 * 3600_000);
  const friday = Date.UTC(kst.getUTCFullYear(), kst.getUTCMonth(), kst.getUTCDate() + 5 - (kst.getUTCDay() || 7));
  const days = [0, 1, 2, 3].map(i => new Date(friday - i * 86400_000).toISOString().slice(0, 10));
  return (days.find(d => !HOLIDAYS.has(d)) || days[0]).replaceAll("-", "");
}

// Reuse existing five cron triggers; TF fetches the exact KMA issue itself.
export function tfDueSlot(event, now = Date.now()) {
  const ts = event.scheduledTime;
  if (!Number.isFinite(ts) || Math.abs(now - ts) > 30 * 60_000) return null;
  const kst = new Date(ts + 9 * 3600_000);
  const day = kstDay(new Date(ts));
  if (day !== kstDay(new Date(now))) return null;
  const dow = kst.getUTCDay(), h = kst.getUTCHours(), m = kst.getUTCMinutes();
  const nextWeekDay = day === tfNextWeekDay(ts);
  if (VILAGE_CRONS.has(event.cron) && (m === 12 || m === 17)) {
    if (dow === 1 && (h === 5 || h === 8)) return day + String(h).padStart(2,"0");
    if (nextWeekDay && h === 14) return day + "14";
  }
  if (dow === 1) {
    if ((event.cron === "10 21,22,23 * * *" || event.cron === "10 22,23 * * *") && h === 7 && m === 10) return day + "05";
    if (event.cron === "40 22 * * *" && h === 7 && m === 40) return day + "05";
    if ((event.cron === "10 21,22,23 * * *" || event.cron === "10 22,23 * * *") && h === 8 && m === 10) return day + "08";
    if (event.cron === "25 * * * *" && m === 25 && h >= 5 && h <= 12) return day + (h < 8 ? "05" : "08");
  }
  if (nextWeekDay && event.cron === "25 * * * *" && m === 25 && h >= 14 && h <= 18) return day + "14";
  return null;
}

async function tfPublished(slot) {
  const r = await fetch(`https://kpx-energy-met.github.io/energy_tf/${slot}/report.json?check=${Date.now()}`,
    {cache:"no-store",signal:AbortSignal.timeout(12000)});
  if (r.status === 404) return false;
  if (!r.ok) throw Error("TF publication status " + r.status);
  const d = await r.json();
  return d.slot === slot && d.automatic_generation === true
    && Array.isArray(d.forecast) && d.forecast.length === 5
    && (slot.slice(-2) !== "08" || d.short_issue_kst === slot);
}

export async function ensureTf(event, env, now = Date.now()) {
  const slot = tfDueSlot(event, now);
  if (!slot) return;
  try {
    if (await tfPublished(slot)) {
      console.log("[tf] already published", slot); return;
    }
  } catch(err) { console.warn("[tf] publication check unavailable", slot, String(err)); }
  try {
    const active = await workflowRunActive("tf-weekly.yml", env, 25*60_000,
      run => run.display_title === "TF weekly " + slot
        || (!/^TF weekly \d{10}$/.test(run.display_title || "") && Date.now()-Date.parse(run.created_at)<4*60_000));
    if (active) { console.log("[tf] existing job active", slot); return; }
  } catch(err) { console.warn("[tf] run-state check unavailable", slot, String(err)); }
  // Village archive contains only a subset of categories; never use it as a
  // hard prerequisite. The workflow retries and validates complete KMA inputs.
  const status = await dispatch("tf-weekly.yml", env, {slot});
  if (status !== 204) throw Error("TF dispatch failed " + slot + ": " + status);
}

async function dispatch(wf, env, inputs) {
  const res = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${wf}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "nwp-verify-scheduler",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main", ...(inputs ? {inputs} : {}) }),
    },
  );
  // 204 가 정상. 401 = 토큰 만료/오타, 403 = 권한 부족(Actions 쓰기 확인), 404 = 저장소·파일명.
  const detail = res.status === 204 ? "" : ` ${await res.text()}`;
  console.log(`[dispatch] ${wf} -> ${res.status}${detail}`);
  return res.status;
}

export default {
  async scheduled(event, env, ctx) {
    const tf = tfDueSlot(event);
    const schedule = task => ctx.waitUntil(tf ? Promise.allSettled([task, ensureTf(event, env)]).then(results => {
      for (const [i,result] of results.entries()) if (result.status === "rejected") console.error(i ? "[tf]" : "[scheduler]", String(result.reason));
    }) : task);
    if (event.cron === "10 21,22,23 * * *") {
      const utcHour = new Date(event.scheduledTime || Date.now()).getUTCHours();
      schedule(utcHour === 21 ? dispatch("daily.yml", env) : ensureEnergy(event, env));
      return;
    }
    if (VILAGE_CRONS.has(event.cron)) {
      schedule(ensureVilage(event, env));
      return;
    }
    if (ENERGY_CRONS.has(event.cron)) {
      schedule(ensureEnergy(event, env));
      return;
    }
    const wf = JOBS[event.cron] || LEGACY_JOBS[event.cron];
    if (!wf) return console.log(`[skip] 등록되지 않은 cron: ${event.cron}`);
    schedule(dispatch(wf, env));
  },

  async fetch(req, env, ctx) {
    // Imagery never reaches dispatch and never receives a token in its requests.
    if (new URL(req.url).pathname.startsWith('/latest/')) return imagery.fetch(req, env, ctx);
    const key = new URL(req.url).searchParams.get("key");
    const wf = new URL(req.url).searchParams.get("wf");
    // 시험 경로는 TEST_KEY 를 설정한 경우에만 열린다 (열어두면 그 자체가 남용 통로)
    if (!wf || !env.TEST_KEY || key !== env.TEST_KEY) {
      return new Response("nwp-verify scheduler alive\n");
    }
    if (!ALLOWED_WORKFLOWS.has(wf)) {
      return new Response("unknown workflow\n", { status: 400 });
    }
    return new Response(`${wf} -> ${await dispatch(wf, env)}\n`);
  },
};


