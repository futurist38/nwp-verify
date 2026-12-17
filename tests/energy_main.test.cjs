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
  assert.match(html, /href="energy-main\.css\?v=2"/);
  assert.match(html, /src="energy-main\.js\?v=2"/);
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
