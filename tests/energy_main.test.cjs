const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

const em = require("../site/energy-main.js");

function makeSampleBundle(withWarnings = true) {
  const mkCities = (minBase, maxBase, wxAm, wxPm) => {
    const out = {};
    for (const c of [...em.CITY_ORDER, "제주"]) {
      out[c] = {min: minBase, max: maxBase, wx: [wxAm, wxPm]};
    }
    return out;
  };
  const curRows = [];
  const prevRows = [];
  const normals = {};
  const seoulNormals = {};
  for (let k = 0; k < 10; k++) {
    const d = `2026-12-${String(15 + k).padStart(2, "0")}`;
    curRows.push({
      date: d,
      min: k === 3 ? -3.0 : 2.0 - k * 0.3,
      max: k === 3 ? 3.0 : 8.0 - k * 0.3,
      display_only_day_wx: k >= 7,
      cities: mkCities(k === 3 ? -3.0 : 2.0, k === 3 ? 3.0 : 8.0, "흐림", k === 1 ? "흐리고 비" : "맑음")
    });
    if (k < 9) {
      prevRows.push({
        date: d,
        min: 3.0 - k * 0.2,
        max: 9.0 - k * 0.2,
        cities: mkCities(3.0, 9.0, "구름많음", "구름많음")
      });
    }
    normals[d] = {min:{mean:-2.0, lower:-3.8, upper:-0.2, p10:-7.0, p90:3.0}, max:{mean:5.5, lower:3.6, upper:7.4, p10:0.0, p90:11.0}};
    seoulNormals[d] = {min:{mean:-3.4, lower:-5.3, upper:-1.5, p10:-9.0, p90:2.4}, max:{mean:4.2, lower:2.1, upper:6.3, p10:-2.4, p90:10.0}};
  }
  const windClusterDay = {};
  for (const st of em.WIND_STATIONS) {
    windClusterDay[st] = {avg: 4.5, max: 8.6, obsAvg: 4.1, obsMax: 8.9, deg: 315, dir: "북서"};
  }
  return {
    schema: 1,
    generated_kst: "2026-12-15 09:35",
    today: "2026-12-15",
    today_ymd: "20261215",
    base_presets: [
      {key: "20261214", tag: "D-1", label: "D-1(12/14)"},
      {key: "20261213", tag: "D-2", label: "D-2(12/13)"},
      {key: "20261212", tag: "D-3", label: "D-3(12/12)"}
    ],
    warnings: withWarnings
      ? {
          active: true,
          severe: false,
          items: [
            {cls: "active", kind: "대설주의보 발효", area: "고성군산지·인제군산지", count: 2, detail: "고성군산지, 인제군산지"},
            {cls: "pre", kind: "강풍예비특보 발표", area: "경북동해안", count: 2, detail: "영덕, 울진"}
          ],
          impact: "적설·운량에 따른 태양광 감소 유의 · 산지·해안·도서 풍력 변동 유의",
          basis: "기상청 육상특보 현황 · 2026-12-15 09:35"
        }
      : {active: false, severe: false, items: [], impact: "", basis: ""},
    reports: {
      "20261215": {date: "2026-12-15", short_issue: "2026121505", mid_issue: "2026121418", rows: curRows},
      "20261214": {date: "2026-12-14", short_issue: "2026121405", mid_issue: "2026121318", rows: prevRows}
    },
    normals,
    seoul_normals: seoulNormals,
    wind: {
      "20261215": {issue: "2026121505", days: {"2026-12-15": windClusterDay, "2026-12-16": windClusterDay}},
      "20261214": {issue: "2026121405", days: {"2026-12-15": windClusterDay, "2026-12-16": windClusterDay}}
    },
    hourly_kmaf: {
      date: "2026-12-15",
      lastObsHour: 8,
      issues: [
        {key: "2026121417", label: "전일 17시 발표", short: "전일 17시", vlineIdx: null, available: true},
        {key: "2026121505", label: "당일 05시 발표", short: "05시", vlineIdx: 4, available: true},
        {key: "2026121511", label: "당일 11시 발표", short: "11시", vlineIdx: 10, available: false},
        {key: "2026121517", label: "당일 17시 발표", short: "17시", vlineIdx: 16, available: false}
      ],
      obs: {
        "전국가중": [5.9, 5.8, 5.6, 5.5, 5.4, 5.4, 5.3, 5.4, ...Array(16).fill(null)],
        "서울": [4.9, 4.8, 4.7, 4.6, 4.5, 4.5, 4.6, 4.7, ...Array(16).fill(null)]
      },
      obs_rn: {"서울":[0.1,0,null],"전국가중":[35,34.99,null]},
      obs_ca: {
        "전국가중": [9.0, 9.0, 9.0, 9.0, 9.5, 9.5, 9.5, 9.0, ...Array(16).fill(null)],
        "서울": [9, 9, 9, 9, 10, 10, 10, 9, ...Array(16).fill(null)]
      },
      fcst: {
        "2026121417": {
          "전국가중": Array.from({length: 24}, (_, i) => 4.4 + (i % 6) * 0.5),
          "서울": Array.from({length: 24}, (_, i) => 3.5 + (i % 6) * 0.5)
        },
        "2026121505": {
          "전국가중": [...Array(5).fill(null), ...Array.from({length: 19}, (_, i) => 4.8 + (i % 5) * 0.5)],
          "서울": [...Array(5).fill(null), ...Array.from({length: 19}, (_, i) => 4.0 + (i % 5) * 0.5)]
        }
      },
      sky: {"2026121417": {"전국가중": Array(24).fill(4), "서울": Array(24).fill(4)}, "2026121505": {"전국가중": Array(24).fill(4), "서울": Array(24).fill(4)}},
      pty: {"2026121417": {"전국가중": Array(24).fill(0), "서울": Array(24).fill(0)}, "2026121505": {"전국가중": Array(24).fill(0), "서울": Array(24).fill(0)}},
      pop: {"2026121417": {"전국가중": Array(24).fill(30), "서울": Array(24).fill(30)}, "2026121505": {"전국가중": Array(24).fill(30), "서울": Array(24).fill(30)}}
    }
  };
}

test("index.html sets 에너지기상 as default tab, keeps 에너지기상(보고용) link, and preserves saved v1/v2 mockups", () => {
  const html = fs.readFileSync("site/index.html", "utf8");
  assert.match(html, /<title>에너지기상정보 플랫폼<\/title>/);
  assert.match(html, /<h1>에너지기상정보 플랫폼<\/h1>/);
  assert.ok(!/기상정보\s*분석\s*플랫폼/.test(html));
  assert.match(html, /href="energy-weather\.html"[^>]*>에너지기상\(보고용\)\s*↗<\/a>/);
  assert.match(html, /<button data-tab="energy" class="on">에너지기상<\/button>/);
  assert.ok(!html.includes('<button data-tab="today"'));
  assert.match(html, /href="energy-main\.css\?v=13"/);
  assert.match(html, /src="energy-main\.js\?v=13"/);
  assert.match(html, /data-role-min="admin" data-tab="krsi">K-RSI 지수<\/button>/);
  assert.match(html, /<section id="tab-krsi" class="tab card">/);
  assert.ok(html.indexOf("overview.js") < html.indexOf("app.js"));
  assert.ok(html.indexOf("energy-main.js") < html.indexOf("app.js"));
  assert.ok(fs.existsSync("docs/mockups/energy_briefing_mockup_v1.html"));
  assert.ok(fs.existsSync("docs/mockups/energy_briefing_mockup_v2.html"));
});

test("energy-main.js and energy-main.css contain all 17 provinces, 9 wind clusters, keep-all wrapping, and zero forbidden terms", () => {
  assert.equal(em.KR_PROVINCES.length, 17);
  assert.deepEqual(em.CITY_ORDER, ["서울", "인천", "수원", "원주", "대전", "대구", "부산", "광주"]);
  assert.equal(em.WIND_STATIONS.length, 9);
  const src = fs.readFileSync("site/energy-main.js", "utf8");
  const forbidden = /(거점|순부하|추워짐|온난화|온화화|풀림|난방압력|리스크|완화|다운량|상방|하방|예비특보 발효)/;
  assert.equal(forbidden.test(src), false);
  const css = fs.readFileSync("site/energy-main.css", "utf8");
  assert.match(css, /\.em-sum-card\s*\{[^}]*word-break:\s*keep-all/);
  assert.match(css, /\.em-sum-dd\s*\{[^}]*min-width:\s*0;[^}]*word-break:\s*keep-all/);
  assert.match(css, /\.em-nw\s*\{[^}]*white-space:\s*nowrap/);
});

test("mounted EnergyMain switches cleanly between 01~24h dual chart, 10-day chart, map modes, and conditional warning banner", async () => {
  const els = {};
  class MockEl {
    constructor(id = "") {
      this.id = id;
      this.hidden = false;
      this.disabled = false;
      this.className = "";
      this.textContent = "";
      this.style = {};
      this.dataset = {};
      this.attributes = {};
      this._html = "";
      this._children = [];
      this.classList = {
        toggle: (cls, on) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          if (on) set.add(cls); else set.delete(cls);
          this.className = [...set].join(" ");
        }
      };
    }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    addEventListener() {}
    appendChild(child) { this._children.push(child); if (child.id) els[child.id] = child; }
    set innerHTML(v) {
      this._html = String(v);
      for (const m of this._html.matchAll(/\bid="([^"]+)"/g)) {
        if (!els[m[1]]) els[m[1]] = new MockEl(m[1]);
      }
      this._buttons = [...this._html.matchAll(/<button\b([^>]*)>/g)].map(m => {
        const b = new MockEl();
        b.disabled = /\bdisabled\b/.test(m[1]);
        for (const dm of m[1].matchAll(/data-([a-z]+)="([^"]+)"/g)) b.dataset[dm[1]] = dm[2];
        const cm = m[1].match(/class="([^"]+)"/);
        if (cm) b.className = cm[1];
        return b;
      });
    }
    get innerHTML() { return this._html; }
    querySelectorAll(sel) {
      const list = this._buttons || [];
      if (sel.startsWith(".")) {
        const cls = sel.slice(1);
        return list.filter(b => b.className.split(/\s+/).includes(cls));
      }
      if (sel === "[data-daytile]") return list.filter(b => b.dataset.daytile);
      if (sel === "[data-chartpick]") return [];
      return list;
    }
  }

  const host = new MockEl("energyMainApp");
  els.energyMainApp = host;
  const document = {
    body: new MockEl("body"),
    getElementById: id => els[id] || (els[id] = new MockEl(id)),
    createElement: tag => new MockEl(tag)
  };
  let activeBundle = makeSampleBundle(true);
  const context = {
    window: {document, innerWidth: 1440, navigator: {clipboard: {writeText: async () => {}}}},
    document,
    console,
    setTimeout,
    fetch: async () => ({ok: true, json: async () => activeBundle})
  };
  context.window.window = context.window;
  vm.runInNewContext(fs.readFileSync("site/energy-main.js", "utf8"), context);

  // 1) 특보 있는 날: 배너 노출, 오늘(01~24시) 예보-관측 기본 표출 및 요약 섹션 제목 확인
  await context.window.EnergyMain.mount({generated_utc: "2026-12-15 00:35"});
  assert.equal(host.attributes["aria-busy"], "false");
  assert.match(host.innerHTML, /전력수요·발전 영향 요약/);
  assert.ok(!host.innerHTML.includes("예보 변화 요약"));
  assert.equal(els.emWarningBanner.hidden, false);
  assert.match(els.emWarningBanner.innerHTML, /대설주의보 발효/);
  assert.match(els.emWarningBanner.innerHTML, /강풍예비특보 발표/);
  assert.equal(els.emMainChart.innerHTML.split("rgba(142,201,255,0.52)").length-1,2);
  assert.match(els.emMainChart.innerHTML, /viewBox="0 0 750 576"/);
  assert.match(els.emMainChart.innerHTML, /전국가중 \(8대도시 수요가중\)/);
  assert.match(els.emMainChart.innerHTML, /서울 \(ASOS 108 · 가중치 43\.8%\)/);

  // 2) 10일 예보 변화 탭으로 전환 시 동일한 750×576 viewBox 유지 + 서울 전환 확인
  const tenBtn = host.querySelectorAll(".em-leftview-btn").find(b => b.dataset.leftview === "tenDay");
  tenBtn.onclick();
  assert.match(els.emMainChart.innerHTML, /viewBox="0 0 750 576"/);
  assert.match(els.emLeftLegend.innerHTML, /전국가중기온 · 날씨 · 예보 기온 변화폭/);
  const seoulBtn = host.querySelectorAll(".em-scope-btn").find(b => b.dataset.chartscope === "seoul");
  seoulBtn.onclick();
  assert.match(els.emLeftLegend.innerHTML, /서울 기온 · 날씨 · 예보 기온 변화폭/);

  // 3) 우측 지도 모드 전환 (풍력 모드: 단기일 표출 및 중기일 안내)
  const windModeBtn = host.querySelectorAll(".em-mapmode-btn").find(b => b.dataset.mapmode === "wind");
  windModeBtn.onclick();
  assert.match(els.emKoreaMapBox.innerHTML, /평창·대관령/);

  // 4) 특보 없는 평시: 배너가 hidden=true(0px)로 완전히 숨겨짐
  activeBundle = makeSampleBundle(false);
  await context.window.EnergyMain.mount({generated_utc: "2026-12-15 00:36"});
  assert.equal(els.emWarningBanner.hidden, true);
  assert.equal(els.emWarningBanner.innerHTML, "");
});

test("index.html includes Open Graph and Twitter Card link-preview metadata pointing to 1200x630 site/og-image.png", () => {
  const html = fs.readFileSync("site/index.html", "utf8");
  const getMeta = (attr, key) => {
    const m = html.match(new RegExp(`<meta\\s+${attr}="${key}"\\s+content="([^"]+)"`, "i"));
    return m ? m[1] : null;
  };
  assert.equal(getMeta("name", "description"), "에너지기상정보 플랫폼");
  assert.equal(getMeta("property", "og:title"), "에너지기상정보 플랫폼");
  assert.equal(getMeta("property", "og:description"), "에너지기상정보 플랫폼");
  assert.equal(getMeta("name", "twitter:title"), "에너지기상정보 플랫폼");
  assert.equal(getMeta("name", "twitter:description"), "에너지기상정보 플랫폼");
  assert.equal(getMeta("property", "og:url"), "https://kpx-energy-met.github.io/");
  assert.match(getMeta("property", "og:image") || "", /^https:\/\/kpx-energy-met\.github\.io\/og-image\.png(\?v=[^"]+)?$/);
  assert.match(getMeta("name", "twitter:image") || "", /^https:\/\/kpx-energy-met\.github\.io\/og-image\.png(\?v=[^"]+)?$/);
  assert.equal(getMeta("property", "og:image:width"), "1200");
  assert.equal(getMeta("property", "og:image:height"), "630");
  assert.equal(getMeta("name", "twitter:card"), "summary_large_image");

  assert.ok(fs.existsSync("site/og-image.png"));
  const png = fs.readFileSync("site/og-image.png");
  assert.deepEqual([...png.subarray(0, 8)], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  assert.equal(png.toString("ascii", 12, 16), "IHDR");
  assert.equal(png.readUInt32BE(16), 1200);
  assert.equal(png.readUInt32BE(20), 630);
});

// ───────────── 공용 마운트 하네스 (신규 기능 테스트용) ─────────────
function createHarness({staging = false, historyFetch, role} = {}) {
  const els = {};
  class MockEl {
    constructor(id = "") {
      this.id = id; this.hidden = false; this.disabled = false; this.className = "";
      this.textContent = ""; this.style = {}; this.dataset = {}; this.attributes = {};
      this._html = ""; this._buttons = [];
      this.classList = {
        toggle: (cls, on) => {
          const set = new Set(this.className.split(/\s+/).filter(Boolean));
          if (on) set.add(cls); else set.delete(cls);
          this.className = [...set].join(" ");
        }
      };
    }
    setAttribute(k, v) { this.attributes[k] = String(v); }
    addEventListener() {}
    appendChild(child) { if (child.id) els[child.id] = child; }
    set innerHTML(v) {
      this._html = String(v);
      for (const m of this._html.matchAll(/\bid="([^"]+)"/g)) if (!els[m[1]]) els[m[1]] = new MockEl(m[1]);
      this._buttons = [...this._html.matchAll(/<button\b([^>]*)>/g)].map(m => {
        const b = new MockEl();
        b.disabled = /\bdisabled\b/.test(m[1]);
        for (const dm of m[1].matchAll(/data-([a-z]+)="([^"]+)"/g)) b.dataset[dm[1]] = dm[2];
        const cm = m[1].match(/class="([^"]+)"/);
        if (cm) b.className = cm[1];
        const im = m[1].match(/\bid="([^"]+)"/);
        if (im) els[im[1]] = Object.assign(els[im[1]] || new MockEl(im[1]), {dataset: b.dataset, className: b.className});
        return b;
      });
    }
    get innerHTML() { return this._html; }
    querySelectorAll(sel) {
      const list = this._buttons || [];
      if (sel.startsWith(".")) return list.filter(b => b.className.split(/\s+/).includes(sel.slice(1)));
      const am = sel.match(/^\[data-([a-z]+)\]$/);
      if (am) return list.filter(b => b.dataset[am[1]] !== undefined);
      return list;
    }
  }
  const host = new MockEl("energyMainApp");
  els.energyMainApp = host;
  const document = {
    body: new MockEl("body"),
    getElementById: id => els[id] || (els[id] = new MockEl(id)),
    createElement: () => new MockEl(),
    querySelector: sel => (staging && sel === ".staging-pill") ? new MockEl("stagingPill") : null
  };
  const copied = [];
  let activeBundle = null;
  const context = {
    window: {document, innerWidth: 1440, navigator: {clipboard: {writeText: async t => { copied.push(t); }}}},
    document, console, setTimeout,
    fetch: async () => ({ok: true, json: async () => activeBundle})
  };
  if (historyFetch) context.window.fetch = historyFetch;
  const listeners = {};
  if (role) {
    context.window.energyRoleGate = {getRole: () => role};
    context.window.addEventListener = (name, handler) => { listeners[name] = handler; };
  }
  context.window.window = context.window;
  vm.runInNewContext(fs.readFileSync("site/energy-main.js", "utf8"), context);
  return {
    els, host, copied,
    setRole(next) { role = next; return listeners["em-role-change"](); },
    async mount(bundle) { activeBundle = bundle; await context.window.EnergyMain.mount({generated_utc: String(Math.random())}); },
    btn(cls, key, val) { return host.querySelectorAll(cls).find(b => b.dataset[key] === val); },
    async copy() { await els.emCopySummary.onclick(); return copied.at(-1); }
  };
}

const NAT_BAND_MIN = {mean: -2.0, lower: -3.8, upper: -0.2, p10: -7.0, p90: 3.0};

test("#1 평년 백분위: 5구간 등급·anomalyFlags 엄격 경계 일치·꼬리 ℃ 표기·5% 단위·02-29 마커 숨김", () => {
  const {evaluateNormalPercentile, NORM_AXIS_SEG, NORM_CLAMP} = em._normApi;
  assert.deepEqual(NORM_AXIS_SEG.map(v => Math.round(v * 10) / 10), [10, 23.3, 33.3, 23.3, 10]);

  const b = NAT_BAND_MIN;
  assert.equal(evaluateNormalPercentile(-8.0, b, "2026-12-16").grade, 1);
  assert.equal(evaluateNormalPercentile(-5.0, b, "2026-12-16").grade, 2);
  assert.equal(evaluateNormalPercentile(-2.0, b, "2026-12-16").grade, 3);
  assert.equal(evaluateNormalPercentile(1.0, b, "2026-12-16").grade, 4);
  assert.equal(evaluateNormalPercentile(4.0, b, "2026-12-16").grade, 5);
  assert.equal(evaluateNormalPercentile(-2.0, b, "2026-12-16").pct, 50);
  assert.match(evaluateNormalPercentile(-2.0, b, "2026-12-16").text, /추정 약 50% \(평년 중앙 · 참고\)/);
  assert.match(evaluateNormalPercentile(-5.0, b, "2026-12-16").text, /추정 약 25% \(하위 25% · 참고\)/);
  assert.match(evaluateNormalPercentile(1.0, b, "2026-12-16").text, /추정 약 75% \(상위 25% · 참고\)/);

  // 경계값: anomalyFlags(엄격 < p10 / > p90)와 등급 1·5 판정이 정확히 일치
  for (const v of [-7.0, -7.05, -6.95, 3.0, 3.05, 2.95, -3.8, -0.2]) {
    const r = evaluateNormalPercentile(v, b, "2026-12-16");
    const an = em.anomalyFlags({min: v, max: 5}, {min: b, max: {p10: -50, p90: 50}});
    assert.equal(r.grade === 1, an.coldKinds.includes("min"), `cold boundary ${v}`);
    assert.equal(r.grade === 5, an.hotKinds.includes("min"), `hot boundary ${v}`);
  }

  // 정상 구간: 5% 단위 + 등급별 클램핑
  for (let v = -6.95; v <= 2.95; v += 0.07) {
    const r = evaluateNormalPercentile(Math.round(v * 100) / 100, b, "2026-12-16");
    if (r.tail) continue;
    assert.equal(r.pct % 5, 0);
    const [lo, hi] = NORM_CLAMP[r.grade];
    assert.ok(r.pct >= lo && r.pct <= hi, `clamp ${v} → ${r.pct}`);
  }

  // 꼬리: 백분위 외삽 금지, 경계 대비 ±X.X℃만
  const cold = evaluateNormalPercentile(-8.0, b, "2026-12-16");
  assert.equal(cold.pct, null);
  assert.match(cold.text, /10% 경계 대비 -1\.0℃/);
  assert.ok(!/백분위/.test(cold.text));
  const hot = evaluateNormalPercentile(4.2, b, "2026-12-16");
  assert.equal(hot.pct, null);
  assert.match(hot.text, /90% 경계 대비 \+1\.2℃/);

  // 02-29: 등급만, 마커 위치 없음
  const leap = evaluateNormalPercentile(-2.0, b, "2028-02-29");
  assert.equal(leap.grade, 3);
  assert.equal(leap.axisPos, null);
  assert.equal(leap.pct, null);

  // 서울 평년 누락 → 비교 보류
  const hold = evaluateNormalPercentile(-2.0, undefined, "2026-12-16", true);
  assert.equal(hold.status, "hold");
  assert.match(hold.text, /서울 평년 자료 없음 \(비교 보류\)/);
});

test("#1 평년 백분위 패널: 전국가중|서울 연동, 서울 평년 누락 시 전국 평년 대체 금지, 난방/냉방 기준 미표시, 요약 복사 % 미혼입", async () => {
  const h = createHarness();
  const bundle = makeSampleBundle(false);
  await h.mount(bundle);
  const panel = h.els.emNormalPanel;
  assert.equal(panel.hidden, false);
  assert.match(panel.innerHTML, /30년 평년 대비 기온 위치/);
  assert.match(panel.innerHTML, /em-norm-bar/);
  assert.match(panel.innerHTML, /em-norm-mark-pct/);
  assert.match(panel.innerHTML, /약 \d+%|&lt;10%|&gt;90%/);
  assert.match(panel.innerHTML, /<em>10%<\/em>/);
  assert.match(panel.innerHTML, /<em>50%<\/em>/);
  assert.match(panel.innerHTML, /<em>90%<\/em>/);
  assert.match(panel.innerHTML, /ⓘ 산출 기준/);
  assert.ok(!/난방 기준|냉방 기준/.test(panel.innerHTML));
  assert.match(h.els.emDayStrip.innerHTML, /em-tile-norm-bar/);
  assert.match(h.els.emFourSummary.innerHTML, /평년 대비/);

  const txt = await h.copy();
  assert.match(txt, /평년 대비/);
  assert.ok(!/백분위|추정|%\s*\(참고\)/.test(txt));

  // 서울 평년 누락 → 서울 범위에서 '비교 보류', 전국 평년 값(-7.0 등) 사용 금지
  const b2 = makeSampleBundle(false);
  b2.seoul_normals = {};
  await h.mount(b2);
  h.btn(".em-scope-btn", "chartscope", "seoul").onclick();
  assert.match(h.els.emNormalPanel.innerHTML, /서울 평년 자료 없음 \(비교 보류\)/);
  assert.ok(!/em-norm-mark/.test(h.els.emNormalPanel.innerHTML));
  assert.ok(!/-7\.0<\/span>/.test(h.els.emNormalPanel.innerHTML));

  // 토글로 패널 숨김
  h.els.emToggleNorm.onclick();
  assert.equal(h.els.emNormalPanel.hidden, true);
  assert.equal(h.els.emNormalPanel.innerHTML, "");
});

function makeFetchEnsSummary({seoulGapIdx = null, nationalNull = false} = {}) {
  // fetch_ens.py steps_for(00UTC 런): D+1~D+6 06·15 KST 중 144h 이내 11스텝, valid_kst=YYYYMMDDHH
  const run = "2026121500";
  const steps = [], valid = [];
  for (let d = 1; d <= 6; d++) for (const hh of [6, 15]) {
    const step = 24 * d + hh - 9;
    if (step <= 144) { steps.push(step); valid.push(`202612${String(15 + d).padStart(2, "0")}${String(hh).padStart(2, "0")}`); }
  }
  const mk = (base, gap) => {
    const s = {step: steps, valid_kst: valid, mean: [], sd: [], p10: [], p50: [], p90: [], min: [], max: []};
    steps.forEach((st, i) => {
      const nul = gap === "all" || gap === i;
      const m = base + (i % 2 ? 6 : 0);
      s.mean.push(nul ? null : m); s.sd.push(nul ? null : 0.6 + i * 0.1);
      s.p10.push(nul ? null : m - 1); s.p50.push(nul ? null : m); s.p90.push(nul ? null : m + 1);
      s.min.push(nul ? null : m - 2.5); s.max.push(nul ? null : m + 2.5);
    });
    return s;
  };
  return {run, param: "2t", n_members: 50, national: mk(1.0, nationalNull ? "all" : null), cities: {"서울": mk(0.0, seoulGapIdx), "부산": mk(4.0, null)}};
}

test("#4 앙상블 헬퍼: fetch_ens 병렬 배열·YYYYMMDDHH·객체 배열 스키마 수용, 리드시간 계산", () => {
  const {normalizeEnsSeries, normalizeValidKst, formatEnsRun, formatEnsRunKst, ensLeadHours, summarizeEnsMembers} = em._ensApi;
  assert.equal(normalizeValidKst("2026121606"), "2026-12-16 06:00");
  assert.equal(normalizeValidKst("2026-12-16T15:00"), "2026-12-16 15:00");
  assert.equal(formatEnsRun("2026121500"), "2026-12-15 00UTC");
  assert.equal(formatEnsRunKst("2026121500"), "12/15 09시 KST");
  assert.equal(formatEnsRunKst("2026122212"), "12/22 21시 KST");
  assert.equal(formatEnsRunKst("2026122218"), "12/23 03시 KST");
  assert.equal(ensLeadHours("2026121500", "2026-12-16", "06"), 21);
  assert.equal(ensLeadHours("2026121500", "2026-12-21", "15"), 150);

  const ens = makeFetchEnsSummary({seoulGapIdx: 3});
  const nat = normalizeEnsSeries(ens.national);
  assert.equal(nat.length, 11);
  assert.ok(nat.every(e => e.stats));
  const seo = normalizeEnsSeries(ens.cities["서울"]);
  assert.equal(seo.filter(e => e.stats).length, 10);
  assert.equal(seo[3].stats, null);

  const objs = normalizeEnsSeries([{step: 21, valid_kst: "2026-12-16 06:00", stats: {mean: 1, sd: 0.5, p10: 0, p50: 1, p90: 2, min: -1, max: 3}}, {valid_kst: "2026121615", mean: null}]);
  assert.equal(objs.length, 2);
  assert.equal(objs[0].stats.p50, 1);
  assert.equal(objs[1].stats, null);

  const sm = summarizeEnsMembers(Array.from({length: 50}, (_, i) => i));
  assert.equal(sm.mean, 24.5);
  assert.equal(summarizeEnsMembers([1, 2, 3]), null);
});

test("#4 앙상블 탭: bundle.ens 미수신 시 수신 대기 안내(가짜 데이터 없음), 실제 요약 주입 시 11/10개 σ 막대·144h 초과 vs 자료 없음, 요약 복사 미혼입", async () => {
  const h = createHarness();
  await h.mount(makeSampleBundle(false));
  assert.ok(h.btn(".em-leftview-btn", "leftview", "ensemble"));
  // 기본 뷰는 오늘(01~24시) 유지
  assert.match(h.els.emMainChart.innerHTML, /전국가중 \(8대도시 수요가중\)/);

  h.btn(".em-leftview-btn", "leftview", "ensemble").onclick();
  assert.equal(h.els.emTenDayControls.hidden, false);
  assert.match(h.els.emMainChart.innerHTML, /ECMWF 50멤버 앙상블 자료를 수신 대기 중입니다/);
  assert.match(h.els.emMainChart.innerHTML, /05~07시·17~19시 KST/);
  assert.ok(!/<svg/.test(h.els.emMainChart.innerHTML));
  assert.ok(!/SAMPLE|예시/.test(h.els.emMainChart.innerHTML + h.els.emLeftLegend.innerHTML));

  const b = makeSampleBundle(false);
  b.ens = makeFetchEnsSummary({seoulGapIdx: 3});
  await h.mount(b);
  h.btn(".em-leftview-btn", "leftview", "ensemble").onclick();
  let svg = h.els.emMainChart.innerHTML;
  assert.match(svg, /viewBox="0 0 750 576"/);
  assert.equal((svg.match(/data-enssd=/g) || []).length, 11);
  assert.match(svg, /\(144h 초과\)/);
  assert.ok(!/\(자료 없음\)/.test(svg));
  assert.ok((svg.match(/stroke="#0f172a" stroke-width="1\.5"/g) || []).length >= 10); // ◇ 기상청 일최저·일최고 오버레이
  assert.match(h.els.emChartFootnote.textContent, /멤버 분포 범위이며 예보 신뢰구간이 아닙니다/);
  assert.match(h.els.emLeftLegend.innerHTML, /2026-12-15 00UTC/);
  assert.match(h.els.emLeftLegend.innerHTML, /12\/15 09시 KST/);
  assert.match(svg, /2026-12-15 00UTC \(12\/15 09시 KST\) 기준/);

  h.btn(".em-scope-btn", "chartscope", "seoul").onclick();
  svg = h.els.emMainChart.innerHTML;
  assert.equal((svg.match(/data-enssd=/g) || []).length, 10);
  assert.match(svg, /\(144h 초과\)/);
  assert.match(svg, /\(자료 없음\)/);

  const txt = await h.copy();
  assert.ok(!/앙상블|ENS|σ|ECMWF/.test(txt));

  // 해당 지역 유효 자료 0건 → 빈 상태
  const b3 = makeSampleBundle(false);
  b3.ens = makeFetchEnsSummary({nationalNull: true});
  await h.mount(b3);
  h.btn(".em-leftview-btn", "leftview", "ensemble").onclick();
  assert.match(h.els.emMainChart.innerHTML, /수신 대기 중입니다/);
  assert.match(h.els.emMainChart.innerHTML, /유효 자료 0건/);
});

// ───────────── 광역 태양광 연속 부진 + 제주 복합 저조 ─────────────
const DOW_KO = ["일", "월", "화", "수", "목", "금", "토"];
function mkLowRenRows(startIso, n, spec) {
  const rows = [];
  for (let k = 0; k < n; k++) {
    const d = new Date(Date.parse(startIso + "T00:00:00Z") + k * 864e5);
    const date = d.toISOString().slice(0, 10);
    const s = spec(k, date) || {};
    const land = s.land || ["맑음", "맑음"];
    const cities = {};
    for (const c of [...em.CITY_ORDER, "제주"]) {
      cities[c] = {min: s.min ?? 0, max: s.max ?? 6, wx: c === "제주" ? (s.jeju || ["맑음", "맑음"]) : c === "서울" ? (s.seoul || land) : land};
      if (s.cityMax?.[c] !== undefined) cities[c].max = s.cityMax[c];
      if (s.cityWx?.[c]) cities[c].wx = s.cityWx[c];
    }
    const norm = s.norm || {min: {...NAT_BAND_MIN}, max: {mean: 5.5, lower: 3.6, upper: 7.4, p10: 0.0, p90: 11.0}};
    const cur = {date, min: s.min ?? 0, max: s.max ?? 6, cities};
    const windCur = {};
    for (const st of em.WIND_STATIONS) windCur[st] = {avg: 5.0, max: 9.0};
    if (s.jejuWind) { windCur["제주서부"] = {...s.jejuWind}; windCur["제주동부"] = {...s.jejuWind}; }
    rows.push({date, md: `${date.slice(5, 7)}/${date.slice(8, 10)}`, dow: DOW_KO[d.getUTCDay()],
      isWeekend: d.getUTCDay() === 0 || d.getUTCDay() === 6, month: d.getUTCMonth() + 1,
      cur, norm, curAnom: em.anomalyFlags(cur, norm), windCur});
  }
  return rows;
}
const OVC = ["흐림", "흐리고 비"];

test("광역 태양광 연속 부진·제주 복합 저조: 미충족 시 미표출(1일·주말 전용·경부하기 평일 1일·서울만 흐림·동계 고온·구름많음·D+5~9 미합산)", () => {
  const {evaluateLowRen, SOLAR_WEIGHTS} = em._lowRenApi;
  assert.deepEqual(SOLAR_WEIGHTS, {광주: 0.40, 대전: 0.20, 대구: 0.20, 부산: 0.10, 수원: 0.05, 원주: 0.05});
  const none = rows => { const r = evaluateLowRen(rows); assert.equal(r.landAlert, null); assert.equal(r.jejuAlert, null); };
  const COLD = -8.0; // < p10(-7.0)

  // 1일 단독(이상저온 평일)
  none(mkLowRenRows("2026-12-15", 10, k => k === 1 ? {land: OVC, min: COLD} : {min: COLD}));
  // 주말 전용 2일(12/19 토·12/20 일)
  none(mkLowRenRows("2026-12-17", 10, k => (k === 2 || k === 3) ? {land: OVC, min: COLD} : {}));
  // 경부하기 2일(이상기온 없음) · 경부하기 주말 2일+평일 1일(3일이지만 평일 1일뿐) 미표출
  const springNorm = {min: {mean: 7, lower: 5, upper: 9, p10: 2, p90: 12}, max: {mean: 17, lower: 15, upper: 19, p10: 12, p90: 22}};
  none(mkLowRenRows("2026-04-14", 10, k => k <= 1 ? {land: OVC, min: 8, max: 16, norm: springNorm} : {min: 8, max: 16, norm: springNorm}));
  // 2026-04-18(토), 04-19(일), 04-20(월) — 평일 1일뿐인 경부하기 3일은 미표출
  none(mkLowRenRows("2026-04-18", 10, k => k <= 2 ? {land: OVC, min: 8, max: 16, norm: springNorm} : {min: 8, max: 16, norm: springNorm}));
  // 서울만 흐림(태양광 설비 가중치 0) 5일 이상저온
  none(mkLowRenRows("2026-12-15", 10, () => ({seoul: OVC, min: COLD})));
  // 동계 최저 > 평년 상한(이상저온 없음) 3일
  none(mkLowRenRows("2026-12-15", 10, k => k <= 2 ? {land: OVC, min: 2.0, max: 9} : {}));
  // 구름많음은 저일사로 보지 않음
  none(mkLowRenRows("2026-12-15", 10, () => ({land: ["구름많음", "구름많음"], min: COLD})));
  // D+5~D+9 흐림·이상저온은 합산하지 않음 (D+4 1일만 구간 내)
  none(mkLowRenRows("2026-12-15", 10, k => k >= 4 ? {land: OVC, min: COLD} : {}));
  // NWP 투과율이 있으면 wx 흐림보다 우선(투과율 40% → 미충족), 2모델 미만 동의도 미충족
  const rowsOvc = mkLowRenRows("2026-12-15", 10, k => (k === 1 || k === 2) ? {land: OVC, min: COLD} : {});
  assert.equal(evaluateLowRen(rowsOvc, {solarByDate: {"2026-12-16": {transPct: 40, modelsAgree: 3}, "2026-12-17": {transPct: 45, modelsAgree: 3}}}).landAlert, null);
  const rowsClr = mkLowRenRows("2026-12-15", 10, k => (k === 1 || k === 2) ? {min: COLD} : {});
  assert.equal(evaluateLowRen(rowsClr, {solarByDate: {"2026-12-16": {transPct: 22, modelsAgree: 1}, "2026-12-17": {transPct: 25, modelsAgree: 1}}}).landAlert, null);
  // 제주 1일만 동시 저조
  none(mkLowRenRows("2026-12-15", 10, k => k === 2 ? {jeju: OVC, jejuWind: {avg: 2.5, max: 4.5}} : {}));
});

test("광역 태양광 연속 부진·제주 복합 저조: 유의/경고 등급·경부하기 조건부·기상청 기준 정합(이상저온/이상고온/열대야 25℃)", () => {
  const {evaluateLowRen} = em._lowRenApi;
  const COLD = -8.0;

  // 2일 + 평일 이상저온 → 유의(warn)
  const r2 = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k => (k === 1 || k === 2) ? {land: OVC, min: COLD} : {}));
  assert.equal(r2.landAlert.level, "warn");
  assert.equal(r2.landAlert.days, 2);
  assert.deepEqual(r2.landAlert.dates, ["2026-12-16", "2026-12-17"]);
  assert.deepEqual(r2.landAlert.demandTags, ["이상저온"]);
  assert.equal(r2.jejuAlert, null);

  // 동계 평상 3일(이상저온·적설 없음) → 유의(warn, 경고로 과상향 금지)
  const r3mild = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k => k <= 2 ? {land: OVC, min: -2, max: 5} : {}));
  assert.equal(r3mild.landAlert.level, "warn");
  assert.equal(r3mild.landAlert.days, 3);

  // 호남·충청 강설 2일 + 다음날 광주 최고 ≤ 1℃(맑음) → 적설 지속으로 3일 연속 경고(alert)
  const r3 = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k =>
    k === 1 || k === 2 ? {land: ["눈", "눈"], min: -2, max: 2} : k === 3 ? {min: -3, max: 3, cityMax: {"광주": 0.5}} : {}));
  assert.equal(r3.landAlert.level, "alert");
  assert.equal(r3.landAlert.days, 3);
  assert.equal(r3.landAlert.hasSnow, true);

  // 경부하기(4월) 평일 3일 연속(화·수·목) → 유의(warn) + 경부하기·계획정비기 참고
  const springNorm = {min: {mean: 7, lower: 5, upper: 9, p10: 2, p90: 12}, max: {mean: 17, lower: 15, upper: 19, p10: 12, p90: 22}};
  const rSpring3 = evaluateLowRen(mkLowRenRows("2026-04-14", 10, k => k <= 2 ? {land: OVC, min: 8, max: 16, norm: springNorm} : {min: 8, max: 16, norm: springNorm}));
  assert.equal(rSpring3.landAlert.level, "warn");
  assert.equal(rSpring3.landAlert.lightLoadNote, true);

  // 경부하기 3월 꽃샘추위 이상저온(<P10 & ≤3℃) 2일 → 유의(warn), 3일 → 경고(alert)
  const marNorm = {min: {mean: 2, lower: 0, upper: 4, p10: -2, p90: 6}, max: {mean: 12, lower: 10, upper: 14, p10: 7, p90: 17}};
  const rMar2 = evaluateLowRen(mkLowRenRows("2026-03-10", 10, k => k <= 1 ? {land: OVC, min: -3, max: 6, norm: marNorm} : {min: 2, max: 12, norm: marNorm}));
  assert.equal(rMar2.landAlert.level, "warn");
  assert.deepEqual(rMar2.landAlert.demandTags, ["이상저온"]);
  const rMar3 = evaluateLowRen(mkLowRenRows("2026-03-10", 10, k => k <= 2 ? {land: OVC, min: -3, max: 6, norm: marNorm} : {min: 2, max: 12, norm: marNorm}));
  assert.equal(rMar3.landAlert.level, "alert");

  // NWP 투과율 ≤30% + 2모델 동의는 wx 맑음보다 우선
  const rn = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k => (k === 1 || k === 2) ? {min: COLD} : {}),
    {solarByDate: {"2026-12-16": {trans_pct: 24, models_agree: 3}, "2026-12-17": {transPct: 28, modelsAgree: 2}}});
  assert.equal(rn.landAlert.level, "warn");
  assert.deepEqual(rn.landAlert.transPcts, [24, 28]);

  // 하계 이상고온(≥33℃ / >P90) 2일 및 야간 고온(≥25℃) 2일
  const summerNorm = {min: {mean: 22, lower: 21, upper: 23, p10: 19, p90: 25}, max: {mean: 30, lower: 29, upper: 31, p10: 27, p90: 33}};
  const rs = evaluateLowRen(mkLowRenRows("2026-07-14", 10, k => (k === 0 || k === 1) ? {land: OVC, min: 24, max: 34, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}));
  assert.equal(rs.landAlert.level, "warn");
  assert.deepEqual(rs.landAlert.demandTags, ["이상고온"]);
  const rt = evaluateLowRen(mkLowRenRows("2026-07-14", 10, k => (k === 0 || k === 1) ? {land: OVC, min: 25.5, max: 29, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}));
  assert.equal(rt.landAlert.level, "warn");
  assert.deepEqual(rt.landAlert.demandTags, ["야간 고온(≥25℃)"]);
  // 23.5℃는 25℃ 미만 → 2일 단독 미표출
  const rt23 = evaluateLowRen(mkLowRenRows("2026-07-14", 10, k => (k === 0 || k === 1) ? {land: OVC, min: 23.5, max: 29, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}));
  assert.equal(rt23.landAlert, null);

  // 기상청 광역 특보(D+0~D+1) OR 보강: 31℃(자체 기준 미만)라도 폭염·열대야특보 발효 시 특보명으로 표출
  const rwHeat = evaluateLowRen(
    mkLowRenRows("2026-07-14", 10, k => (k === 0 || k === 1) ? {land: OVC, min: 24, max: 31, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}),
    {warnings: {active: true, items: [{cls: "hot", kind: "폭염주의보 발효", area: "서울·인천·경기 외 5곳", count: 8, detail: "서울특별시, 경기도"}, {cls: "hot", kind: "열대야주의보 발효", area: "서울·부산 외 4곳", count: 6, detail: "서울특별시"}]}}
  );
  assert.equal(rwHeat.landAlert.level, "warn");
  assert.deepEqual(rwHeat.landAlert.demandTags, ["폭염특보", "열대야특보"]);
  // 국지 특보(산지 1곳) 및 예비특보는 전국 알림 트리거 금지, D+2~D+3에는 특보 미적용
  const rwLocal = evaluateLowRen(
    mkLowRenRows("2026-07-14", 10, k => (k === 0 || k === 1) ? {land: OVC, min: 24, max: 31, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}),
    {warnings: {active: true, items: [{cls: "hot", kind: "폭염주의보 발효", area: "강원산지", count: 1, detail: "강원산지"}, {cls: "pre", kind: "폭염예비특보 발표", area: "서울·경기 외 8곳", count: 10, detail: "서울특별시"}]}}
  );
  assert.equal(rwLocal.landAlert, null);
  const rwLate = evaluateLowRen(
    mkLowRenRows("2026-07-14", 10, k => (k === 2 || k === 3) ? {land: OVC, min: 24, max: 31, norm: summerNorm} : {min: 22, max: 30, norm: summerNorm}),
    {warnings: {active: true, items: [{cls: "hot", kind: "폭염주의보 발효", area: "서울 외 5곳", count: 6, detail: "서울특별시"}]}}
  );
  assert.equal(rwLate.landAlert, null);

  // 제주 저일사 + 서부·동부 약풍 2일 유의 / 3일 동계 경고
  const rj = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k => (k === 2 || k === 3) ? {jeju: OVC, jejuWind: {avg: 2.5, max: 4.5}} : {}));
  assert.equal(rj.landAlert, null);
  assert.equal(rj.jejuAlert.level, "jeju");
  assert.equal(rj.jejuAlert.days, 2);
  assert.equal(rj.jejuAlert.avgWind, 2.5);
  const rj3 = evaluateLowRen(mkLowRenRows("2026-12-15", 10, k => k <= 2 ? {jeju: OVC, jejuWind: {avg: 2.5, max: 4.5}} : {}));
  assert.equal(rj3.jejuAlert.level, "jeju-alert");
});

test("조건부 1줄 알림 마운트: 평시 hidden=true(0px), 조건 충족 시 표출·타일 연결 표시·판정 기준 가드레일, 요약 복사 미혼입", async () => {
  const h = createHarness();
  await h.mount(makeSampleBundle(false));
  assert.equal(h.els.emLowRenStrip.hidden, true);
  assert.equal(h.els.emLowRenStrip.innerHTML, "");
  assert.ok(!/lr-(land|warn|jeju)/.test(h.els.emDayStrip.innerHTML));

  const b = makeSampleBundle(false);
  const rows = b.reports[b.today_ymd].rows;
  for (const k of [1, 2]) {
    rows[k].min = -8.0;
    for (const c of Object.keys(rows[k].cities)) rows[k].cities[c].wx = ["흐림", "흐리고 비"];
  }
  await h.mount(b);
  const strip = h.els.emLowRenStrip;
  assert.equal(strip.hidden, false);
  assert.match(strip.innerHTML, /광역 태양광 연속 부진 2일 \(12\/16\(수\)~12\/17\(목\)\)/);
  assert.match(strip.innerHTML, /이상저온 동반/);
  assert.match(h.els.emDayStrip.innerHTML, /data-daytile="2026-12-16" class="[^"]*lr-warn/);
  assert.match(h.els.emDayStrip.innerHTML, /data-daytile="2026-12-17" class="[^"]*lr-warn/);
  assert.ok(!/data-daytile="2026-12-18" class="[^"]*lr-warn/.test(h.els.emDayStrip.innerHTML));

  strip.querySelectorAll("[data-lrdetail]")[0].onclick();
  assert.match(strip.innerHTML, /재생e 출력 저하 유의/);
  assert.match(strip.innerHTML, /기상 기반 자체 등급\(전력거래소 공식 전력수급경보와 무관\)/);
  assert.match(strip.innerHTML, /경부하기/);
  assert.ok(!/비수기|Dunkelflaute/.test(strip.innerHTML));

  const txt = await h.copy();
  assert.ok(!/연속 부진|출력 저하|제주 일사|판정 기준/.test(txt));
});

test("10일 차트 14.5px 볼드 halo 기온 라벨 · 지도 3개 탭 동일 viewBox(-114 14 1020 988) · 날씨 탭 위치 직접 아이콘(기온 숫자 없음)", async () => {
  const h = createHarness();
  await h.mount(makeSampleBundle(false));
  h.btn(".em-leftview-btn", "leftview", "tenDay").onclick();
  const chart = h.els.emMainChart.innerHTML;
  const lbl = chart.match(/<text[^>]*font-size="14\.5" font-weight="800"[^>]*stroke="#ffffff" stroke-width="4" paint-order="stroke"[^>]*>-?\d+\.\d<\/text>/g) || [];
  assert.equal(lbl.length, 20); // 10일 × (최고·최저)

  for (const mode of ["sky", "temp", "wind"]) {
    h.btn(".em-mapmode-btn", "mapmode", mode).onclick();
    const map = h.els.emKoreaMapBox.innerHTML;
    assert.match(map, /viewBox="-114 14 1020 988" class="em-map-svg"/, mode);
    if (mode === "sky") {
      assert.ok(!/℃/.test(map.replace(/<title>[\s\S]*?<\/title>/g, "")));
      assert.equal((map.match(/r="42"/g) || []).length + (map.match(/width="140" height="70"/g) || []).length, 9);
    }
  }
});

test("교차 리뷰 회귀 방지: 달력 날짜 D+0~D+4 고정, 복수 연속구간 필터, 앙상블 날짜축·0건 대기, 동일도시 적설·혼합 근거", async () => {
  const lr = em._lowRenApi;
  const mkRow = (date, dow, isWeekend, opts = {}) => ({
    date, md: date.slice(5).replace("-", "/"), dow, isWeekend, month: Number(date.slice(5, 7)),
    cur: {
      min: opts.min ?? -8, max: opts.max ?? 0,
      cities: Object.fromEntries(["서울", "인천", "수원", "원주", "대전", "대구", "부산", "광주", "제주"].map(c => [
        c, {
          min: opts.min ?? -8,
          max: opts.cityMax?.[c] ?? (opts.max ?? 2),
          wx: opts.cityWx?.[c] ?? (opts.overcast ? ["흐림", "흐림"] : ["맑음", "맑음"])
        }
      ]))
    },
    norm: {min: {mean: -2, lower: -4, upper: 0, p10: -7, p90: 3}, max: {mean: 6, lower: 4, upper: 8, p10: 0, p90: 11}},
    windCur: {}
  });

  // 1) D+1 누락 시 D+0·D+2 비연속 합산 금지 및 D+5 혼입 차단
  const gapRows = [
    mkRow("2026-12-15", "화", false, {overcast: true}),
    mkRow("2026-12-17", "목", false, {overcast: true}),
    mkRow("2026-12-19", "토", true, {overcast: true}),
    mkRow("2026-12-20", "일", true, {overcast: true})
  ];
  assert.equal(lr.evaluateLowRen(gapRows, {today: "2026-12-15"}).landAlert, null);

  // 2) 주말 2일 저조 → 월 맑음 → 화·수 평일 2일 저조+한파: 뒤쪽 유효 평일 구간 정상 검출
  const multiRows = [
    mkRow("2026-12-19", "토", true, {overcast: true}),
    mkRow("2026-12-20", "일", true, {overcast: true}),
    mkRow("2026-12-21", "월", false, {overcast: false}),
    mkRow("2026-12-22", "화", false, {overcast: true}),
    mkRow("2026-12-23", "수", false, {overcast: true})
  ];
  const multiRes = lr.evaluateLowRen(multiRows, {today: "2026-12-19"});
  assert.ok(multiRes.landAlert);
  assert.deepEqual(multiRes.landAlert.dates, ["2026-12-22", "2026-12-23"]);

  // 3) 광주 강설 + 대전만 저온이면 적설 지속 오인 금지 · 광주 강설 + 광주 저온은 NWP 경로에서도 hasSnow=true
  const snowDiffCity = [
    mkRow("2026-12-15", "화", false, {cityWx: {"광주": ["흐리고 눈", "흐림"]}}),
    mkRow("2026-12-16", "수", false, {cityMax: {"광주": 5, "대전": 0}})
  ];
  assert.equal(lr.evaluateLowRen(snowDiffCity, {today: "2026-12-15"}).landAlert, null);
  const snowSameCity = [
    mkRow("2026-12-15", "화", false, {overcast: true, cityWx: {"광주": ["흐리고 눈", "흐림"]}}),
    mkRow("2026-12-16", "수", false, {overcast: true, cityMax: {"광주": 0}})
  ];
  const snowNwp = lr.evaluateLowRen(snowSameCity, {
    today: "2026-12-15",
    solarByDate: {"2026-12-15": {transPct: 24, modelsAgree: 2}, "2026-12-16": {transPct: 26, modelsAgree: 2}}
  });
  assert.equal(snowNwp.landAlert.hasSnow, true);

  // 4) 앙상블: 09시 등 비대상 시각만 있으면 수신 대기 표출 + 보고서 중간일 누락 시에도 6일 달력축 고정
  const h = createHarness();
  const staleEns = makeSampleBundle(false);
  staleEns.ens = {
    run: "2026121500", param: "2t", n_members: 50,
    national: {step: [24], valid_kst: ["2026121609"], mean: [1], sd: [0.5], p10: [0], p50: [1], p90: [2], min: [-1], max: [3]},
    cities: {}
  };
  await h.mount(staleEns);
  h.btn(".em-leftview-btn", "leftview", "ensemble").onclick();
  assert.match(h.els.emMainChart.innerHTML, /수신 대기 중입니다/);

  const gapEns = makeSampleBundle(false);
  gapEns.reports[gapEns.today_ymd].rows = gapEns.reports[gapEns.today_ymd].rows.filter(r => r.date !== "2026-12-17");
  gapEns.ens = {
    run: "2026121500", param: "2t", n_members: 50,
    national: {
      step: [21, 30, 69, 78],
      valid_kst: ["2026121606", "2026121615", "2026121806", "2026121815"],
      mean: [1, 5, -2, 3], sd: [0.5, 0.6, 0.9, 1.0],
      p10: [0, 4, -3, 2], p50: [1, 5, -2, 3], p90: [2, 6, -1, 4],
      min: [-1, 3, -4, 1], max: [3, 7, 0, 5]
    },
    cities: {}
  };
  await h.mount(gapEns);
  h.btn(".em-leftview-btn", "leftview", "ensemble").onclick();
  const ensHtml = h.els.emMainChart.innerHTML;
  assert.match(ensHtml, />12\/17</);
  assert.equal((ensHtml.match(/<polyline\b/g) || []).length, 0); // 12/17 결측을 가로질러 연결되지 않음
});

test("스테이징 전용 접이식 시나리오 점검 도구: 운영에서는 미표출, 스테이징에서 기본 닫힘·토글 시 재생e 출력 저하 및 앙상블 예시 작동", async () => {
  // 운영(.staging-pill 없음): 토글·패널 미렌더
  const prod = createHarness({staging: false});
  await prod.mount(makeSampleBundle(false));
  assert.ok(!/emToggleDev|emStagingBar/.test(prod.host.innerHTML));

  // 스테이징(.staging-pill 있음): 기본 닫힘 상태로 렌더 후 토글 시 열림
  const dev = createHarness({staging: true});
  await dev.mount(makeSampleBundle(false));
  assert.match(dev.host.innerHTML, /emToggleDev/);
  assert.match(dev.host.innerHTML, /emStagingBar/);
  assert.equal(dev.els.emStagingBar.hidden, true);
  assert.equal(dev.els.emLowRenStrip.hidden, true);

  dev.els.emToggleDev.onclick();
  assert.equal(dev.els.emStagingBar.hidden, false);

  dev.btn(".em-devlr-btn", "devlr", "both").onclick();
  assert.equal(dev.els.emLowRenStrip.hidden, false);
  assert.match(dev.els.emLowRenStrip.innerHTML, /점검 예시/);
  assert.match(dev.els.emLowRenStrip.innerHTML, /광역 태양광 연속 부진/);
  assert.match(dev.els.emLowRenStrip.innerHTML, /제주 일사·풍력 동시 저조/);
  assert.match(dev.els.emDayStrip.innerHTML, /lr-warn/);
  assert.match(dev.els.emDayStrip.innerHTML, /lr-jeju/);

  dev.btn(".em-devlr-btn", "devlr", "alert").onclick();
  assert.match(dev.els.emLowRenStrip.innerHTML, /한파특보 동반/);
  assert.match(dev.els.emLowRenStrip.innerHTML, /적설 지속 유의/);
  assert.match(dev.els.emDayStrip.innerHTML, /lr-land/);

  dev.btn(".em-devlr-btn", "devlr", "heat").onclick();
  assert.match(dev.els.emLowRenStrip.innerHTML, /폭염특보·열대야특보 동반/);
  assert.match(dev.els.emLowRenStrip.innerHTML, /재생e 출력 저하 경고/);

  dev.btn(".em-devlr-btn", "devlr", "light").onclick();
  assert.match(dev.els.emLowRenStrip.innerHTML, /경부하기·계획정비시 참고/);
  assert.match(dev.els.emLowRenStrip.innerHTML, /재생e 출력 저하 유의/);

  dev.els.emDevEnsBtn.onclick();
  assert.match(dev.els.emMainChart.innerHTML, /id="emEnsSvg"/);
  assert.match(dev.els.emLeftLegend.innerHTML, /점검 예시/);

  // 실제 복원 시 다시 숨김 + 앙상블 대기 복원
  dev.btn(".em-devlr-btn", "devlr", "real").onclick();
  assert.equal(dev.els.emLowRenStrip.hidden, true);
  dev.els.emDevEnsBtn.onclick();
  assert.match(dev.els.emMainChart.innerHTML, /수신 대기 중입니다/);

  const txt = await dev.copy();
  assert.ok(!/점검 예시|TEST 미리보기|태양광 연속|앙상블/.test(txt));
});

test("태양광 예측(MW) 뷰: 3시간 예측 그래프 + Walk-Forward 백테스트 벤치마크 + 미준비 안내", async () => {
  const h = createHarness();
  const b = makeSampleBundle(false);
  b.pv_forecast = {
    model_version: 5,
    horizon_days: 4,
    capacities_mw: {ppabtm: 26000, total: 36500, market: 10500},
    runs: {ECMWF: "12/20 00UTC", GFS: "12/20 00UTC", KIM: "12/20 00UTC"},
    kma_issue: "12/20 17KST",
    hourly: Array.from({length: 96}, (_, i) => {
      const d = Math.floor(i / 24), h = (i % 24) + 1;
      const iso = `2026-12-${String(16 + d).padStart(2, "0")}`;
      const cf = (h >= 9 && h <= 17) ? Math.round(60.0 * Math.sin((h - 8) / 10 * Math.PI) * 10) / 10 : 0;
      return {
        valid_kst: `${iso} ${String(h).padStart(2, "0")}:00`, date: iso, hour: h,
        proposed_mw: Math.round(cf / 100 * 26000), mean3_mw: Math.round(cf * 0.88 / 100 * 26000),
        band_lo_mw: Math.round(cf * 0.85 / 100 * 26000), band_hi_mw: Math.round(cf * 1.1 / 100 * 26000),
        cf_pct: cf,
        targets: {
          ppabtm: {cf_pct: cf, lo_cf_pct: Math.round(cf * 8.5) / 10, hi_cf_pct: Math.round(cf * 11) / 10, m3_cf_pct: Math.round(cf * 8.8) / 10, mw: Math.round(cf / 100 * 26000)},
          total:  {cf_pct: cf, lo_cf_pct: Math.round(cf * 8.5) / 10, hi_cf_pct: Math.round(cf * 11) / 10, m3_cf_pct: Math.round(cf * 8.8) / 10, mw: Math.round(cf / 100 * 36500)},
          market: {cf_pct: cf, lo_cf_pct: Math.round(cf * 8.5) / 10, hi_cf_pct: Math.round(cf * 11) / 10, m3_cf_pct: Math.round(cf * 8.8) / 10, mw: Math.round(cf / 100 * 10500)},
        },
        regions_wm2: cf ? {"전남·광주": 450} : {},
      };
    }),
    backtest: {
      eval_range: ["2026-10-01", "2026-12-28"],
      eval_slots: 893,
      benchmarks: {
        persistence: {n: 893, mae: 3188.1, rmse: 4817.0, bias: 81.9, nmae_pct: 12.26},
        mean3: {n: 893, mae: 1332.9, rmse: 1769.6, bias: -561.2, nmae_pct: 5.13},
        proposed: {n: 893, mae: 1014.0, rmse: 1320.1, bias: -186.1, nmae_pct: 3.90},
      },
      monthly: {
        "2026-10": {label: "10월", n: 336, mean3_nmae_pct: 6.01, proposed_nmae_pct: 4.81, improve_pct: -20.0},
        "2026-12": {label: "12월", n: 255, mean3_nmae_pct: 3.73, proposed_nmae_pct: 3.51, improve_pct: -5.9},
      },
      daily_eval_series: [
        {date: "2026-10-01", actual_mw: 14000, mean3_mw: 15500, proposed_mw: 14200},
        {date: "2026-12-27", actual_mw: 14179, mean3_mw: 11200, proposed_mw: 13900},
      ],
    },
  };
  await h.mount(b);
  h.btn(".em-leftview-btn", "leftview", "pvForecast").onclick();
  assert.equal(h.els.emTenDayControls.hidden, true);
  assert.equal(h.els.emHourlyControls.hidden, true);
  assert.match(h.els.emLeftLegend.innerHTML, /PPABTM \(한전PPA \+ 자가용 · 직접학습\)/);
  assert.match(h.els.emMainChart.innerHTML, /id="emPvSvg"/);
  assert.match(h.els.emMainChart.innerHTML, /id="emPvCapInput"/);
  assert.match(h.els.emMainChart.innerHTML, /<polygon points=/);
  assert.match(h.els.emMainChart.innerHTML, /15,600 MW/);
  assert.match(h.els.emMainChart.innerHTML, /3\.90%p/);
  assert.match(h.els.emMainChart.innerHTML, /12월/);
  assert.ok(!/em-krsi/.test(h.els.emMainChart.innerHTML)); // krsi 미포함 번들은 기존 화면 그대로

  // K-RSI 패널: 차트 바로 위, 예비력 미수신/수신 두 상태
  const day = (lead, date, score, tier, extra = {}) => ({
    date, lead, offday: false, output_gw: 6.1, expected_gw: 14.7, deficit_gw: 8.6, rel_drop_pct: 58.5, temp_anom: 2.1,
    streak: 1, s: 31.8, d: 11.9, p: 0, score, capped: false, tier, erosion_pct: null, ...extra
  });
  const renderKrsi = async sukub => {
    const hk = createHarness();
    const bundle = makeSampleBundle(false);
    bundle.pv_forecast = {...b.pv_forecast, krsi: {version: 1, scope: "total_pv_national", sukub, days: [
      day(0, "2026-12-15", 44, "태양광 관심", {erosion_pct: sukub ? 32.6 : null}),
      day(1, "2026-12-16", 65, "태양광 유의"),
      day(2, "2026-12-17", 82, "태양광 경고"),
      day(3, "2026-12-18", 0, "정상", {deficit_gw: 0, s: 0, d: 0})
    ]}};
    await hk.mount(bundle);
    hk.btn(".em-leftview-btn", "leftview", "pvForecast").onclick();
    return hk.els.emMainChart.innerHTML;
  };
  const waiting = await renderKrsi(null);
  assert.match(waiting, /한국형 재생e 수급압박지수 \(K-RSI, D\+0–D\+3\)/);
  assert.equal((waiting.match(/class="em-krsi-card /g) || []).length, 4);
  for (const t of ["태양광 관심", "태양광 유의", "태양광 경고", "정상"]) assert.ok(waiting.includes(`<i class="em-krsi-tier">${t}</i>`));
  assert.match(waiting, /D\+0 · 12\/15\(화\)/);
  assert.match(waiting, /−8\.6 GW/);
  assert.match(waiting, /결손 0\.0 GW/);
  assert.match(waiting, /공급 31\.8 · 수요·정비 11\.9 · 지속 0/);
  assert.match(waiting, /공급예비력\(Sukub5mToday\) 연동 대기/);
  assert.ok(waiting.indexOf("em-krsi") < waiting.indexOf('id="emPvSvg"'));
  assert.ok(!/undefined|NaN|~/.test(waiting.slice(waiting.indexOf('<section class="em-krsi"'), waiting.indexOf("</section>"))));
  const live = await renderKrsi({kst_iso: "2026-12-15 13:05", supp_reserve_gw: 17.8});
  assert.match(live, /실시간 공급예비력 17\.8 GW · 잠식률 33%/);
  assert.ok(!/연동 대기|낮 시간대 외/.test(live));
  assert.match(await renderKrsi({kst_iso: "2026-12-14 20:05", supp_reserve_gw: 17.8}), /12\/14 20:05 기준 · 낮 시간대 외 참고/);

  // pv_forecast 없을 때 안전한 안내
  const h2 = createHarness();
  await h2.mount(makeSampleBundle(false));
  h2.btn(".em-leftview-btn", "leftview", "pvForecast").onclick();
  assert.match(h2.els.emMainChart.innerHTML, /준비 중입니다/);
});

test("renderKrsiPage renders ten leads, six calendar years and linked daily scores with D+1 forecasts", async () => {
  const history = {
    version: 1, generated_utc: "2026-12-15T03:00:00Z", range: ["2021-01-01", "2026-12-14"],
    years: {"2026": {watch: 1, warn: 1, alert: 1, days: 4}},
    days: [
      {d: "2026-12-10", s: 67, t: 2, st: 6, def: 11.1, fc: 65},
      {d: "2026-12-11", s: 40, t: 1, st: 0, def: 5, fc: 0},
      {d: "2026-12-12", s: 0, t: 0, st: 0, def: 0, fc: null},
      {d: "2026-12-14", s: 81, t: 3, st: 2, def: 14, fc: 78},
      {d: "2024-02-29", s: 55, t: 1, st: 1, def: 10.2, fc: null}
    ]
  };
  const requests = [];
  const h = createHarness({historyFetch: async url => {
    requests.push(url);
    return {ok: true, json: async () => history};
  }});
  const bundle = makeSampleBundle(false);
  const rows = bundle.reports[bundle.today_ymd].rows;
  bundle.pv_forecast = {krsi: {
    days: rows.slice(0, 5).map(({date}, lead) => ({date, lead, score: 46, deficit_gw: 8.6, streak: lead + 1})),
    sukub: {supp_reserve_gw: 17.8, kst_iso: "2026-12-15 13:05"}
  }};
  for (const city of Object.values(rows[5].cities)) city.wx = ["비", "비"];
  await h.mount(bundle);
  assert.equal(requests.length, 1);
  assert.match(requests[0], /^energy_main\/krsi_history\.json\?v=.+/);
  const {krsiApp, emKrsiHistory, emKrsiMonth, emKrsiMonthly} = h.els;
  const page = krsiApp.innerHTML;
  assert.match(page, /향후 10일 K-RSI 전망/);
  assert.match(page, /17\.8 GW/);
  assert.match(page, /D\+0–D\+4 정량/);
  assert.match(page, /D\+5–D\+9 중기 예비/);
  assert.equal((page.match(/class="em-krsi-card em-krsi-detail-card/g) || []).length, 10);
  assert.equal((page.match(/class="em-krsi-column t\d"/g) || []).length, 5);
  assert.equal((page.match(/class="em-krsi-column t\d prelim"/g) || []).length, 5);
  assert.equal((page.match(/class="em-krsi-card em-krsi-detail-card t\d prelim"/g) || []).length, 5);
  assert.match(page, /D\+5 · 12\/20\(일\) · 중기 예비 · 59점/);
  assert.match(page, /6일 연속/);
  assert.match(page, /강수 100% · 감소율 추정 80%/);
  assert.match(page, /정오 결손 −8\.6 GW/);
  const mosaic = emKrsiHistory.innerHTML;
  assert.match(mosaic, /전체 \(6년\)/);
  assert.match(mosaic, /유의 1일 · 경고 1일/);
  assert.equal((mosaic.match(/class="em-krsi-year"/g) || []).length, 6);
  const buttons = emKrsiHistory.querySelectorAll(".em-krsi-row");
  assert.equal(buttons.length, 72);
  assert.equal(buttons[0].dataset.month, "2026-01");
  assert.equal(buttons.at(-1).dataset.month, "2021-12");
  assert.equal((mosaic.match(/class="em-krsi-cell [^"]+" title=/g) || []).length, 6 * 365 + 1);
  assert.doesNotMatch(mosaic, /2024-02-30|2025-02-29/);
  assert.match(mosaic, /2026-12-10\(목\) · K-RSI 67점 \(태양광 유의\) · 6일 연속 · 정오 결손 −11\.1 GW · D\+1 예보 65점/);
  assert.equal(emKrsiMonth.value, "2026-12");
  const chart = emKrsiMonthly.innerHTML;
  assert.equal((chart.match(/class="em-krsi-column/g) || []).length, 4);
  assert.equal((chart.match(/<polyline /g) || []).length, 1);
  assert.equal((chart.match(/<circle /g) || []).length, 3);
  assert.match(chart, /D\+1 예보 0점/);
  assert.match(chart, /fill="#b91c1c">12<\/text>/);
  assert.doesNotMatch(page + mosaic + chart, /NaN|undefined|\x7e/);
  buttons.find(b => b.dataset.month === "2024-02").onclick();
  assert.equal(emKrsiMonth.value, "2024-02");
  assert.match(emKrsiMonthly.innerHTML, /2024-02-29/);
  assert.doesNotMatch(emKrsiMonthly.innerHTML, /<circle|<polyline|>30<\/text>/);
  const filters = emKrsiHistory.querySelectorAll(".em-krsi-filter");
  filters.find(b => b.dataset.year === "2026").onclick();
  assert.equal(h.els.emKrsiYear2024.hidden, true);
  assert.equal(h.els.emKrsiYear2026.hidden, false);
  assert.equal(emKrsiMonthly.innerHTML, chart);
  emKrsiMonth.value = "2024-02";
  emKrsiMonth.onchange();
  assert.equal(h.els.emKrsiYear2024.hidden, false);
  assert.match(emKrsiMonthly.innerHTML, /2024-02-29/);
  filters[0].onclick();
  assert.equal(h.els.emKrsiYear2026.hidden, false);
  h.els.emNextDay.onclick();
  assert.equal(emKrsiMonth.value, "2024-02");
  assert.equal(requests.length, 1);
});

test("K-RSI history 404 keeps the outlook and missing weather stays unscored", async () => {
  const h = createHarness({historyFetch: async () => ({ok: false, status: 404})});
  const bundle = makeSampleBundle(false);
  bundle.pv_forecast = {krsi: {days: [{date: bundle.today, lead: 0, score: 0}]}};
  const rows = bundle.reports[bundle.today_ymd].rows;
  rows[1].cities = {광주: {wx: ["비", "비"]}, 대전: {wx: ["맑음", "맑음"]}};
  rows[2].cities = {};
  await h.mount(bundle);
  assert.match(h.els.krsiApp.innerHTML, /D\+1, D\+3–D\+9 중기 예비/);
  assert.match(h.els.krsiApp.innerHTML, /D\+1 · 12\/16\(수\) · 중기 예비 .*감소율 추정 53\.3%/);
  assert.match(h.els.krsiApp.innerHTML, /D\+2 · 12\/17\(목\)<\/b>자료 없음/);
  assert.match(h.els.emKrsiHistory.innerHTML, /과거 K-RSI 자료가 준비되면/);
  assert.doesNotMatch(h.host.innerHTML, /번들을 불러올 수 없습니다/);
});

test("K-RSI loads history for admin login and clears the view on logout", async () => {
  let requests = 0;
  const h = createHarness({role: "user", historyFetch: async () => {
    requests++;
    return {ok: true, json: async () => ({days: [{d: "2026-01-01", s: 12, t: 0, st: 0, def: 3, fc: null}]})};
  }});
  const bundle = makeSampleBundle(false);
  bundle.pv_forecast = {};
  await h.mount(bundle);
  assert.equal(requests, 0);
  assert.equal(h.els.krsiApp.innerHTML, "");
  await h.setRole("admin");
  assert.equal(requests, 1);
  assert.match(h.els.krsiApp.innerHTML, /D\+0–D\+9 중기 예비/);
  assert.equal(h.els.emKrsiMonth.value, "2026-01");
  await h.setRole("guest");
  assert.equal(h.els.krsiApp.innerHTML, "");
  assert.equal(requests, 1);
});

test("K-CRI experimental mainland badge renders for admin and supports +1 manual boost toggle", async () => {
  const h = createHarness({role: "admin", historyFetch: async () => ({ok: false, status: 404})});
  const bundle = makeSampleBundle(false);
  bundle.pv_forecast = {
    krsi: {days: [{date: bundle.today, lead: 0, score: 12}]},
    kcri: {
      version: 1,
      status: "experimental",
      scope: "mainland",
      jeju_enabled: false,
      days: [
        {date: "2026-12-15", lead: 0, offday: false, kc_honam: 0.96, kc_nat: 0.92, kc_eff: 0.94, temp_c: 18.2, mild: true, level: 1, tier: "관심", temp_capped: false},
        {date: "2026-12-16", lead: 1, offday: false, kc_honam: 0.70, kc_nat: 0.72, kc_eff: 0.71, temp_c: 14.0, mild: true, level: 0, tier: "보통", temp_capped: false},
        {date: "2026-12-19", lead: 4, offday: true, kc_honam: 1.05, kc_nat: 0.97, kc_eff: 1.01, temp_c: 8.5, mild: false, level: 2, tier: "주의", temp_capped: false},
      ],
    },
  };
  await h.mount(bundle);
  const initialHtml = h.els.krsiApp.innerHTML;
  assert.match(initialHtml, /K-CRI 육지 출력제어 잠재 위험도/);
  assert.match(initialHtml, /2026년 계통 환경 기준/);
  assert.match(initialHtml, /유효 청천지수 <b>1\.010<\/b>/);
  assert.match(initialHtml, /계통·정비 제약 수동 가산 \(\+1단계\)/);
  assert.doesNotMatch(initialHtml, /NaN|undefined|\x7e/);
  assert.ok(h.els.emKcriGridBoost, "boost checkbox should exist");
  assert.ok(!h.els.emKcriGridBoost.checked);
  // Toggle manual boost ON -> 보통(0)->관심(1), 관심(1)->주의(2), 주의(2)->주의(2)
  h.els.emKcriGridBoost.checked = true;
  h.els.emKcriGridBoost.onchange();
  const boostedHtml = h.els.emKcriWrap.innerHTML;
  assert.equal((boostedHtml.match(/\+1 반영/g) || []).length, 2);
  assert.match(boostedHtml, /가산 적용 중/);
  assert.match(boostedHtml, /em-kcri-badge l2">주의<\/i>/);
  assert.doesNotMatch(boostedHtml, /em-kcri-badge l0">보통<\/i>/);
  // Non-admin role sees nothing
  await h.setRole("user");
  assert.equal(h.els.krsiApp.innerHTML, "");
});
