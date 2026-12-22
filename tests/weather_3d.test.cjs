const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const W = require('../site/weather-3d.js');

const ROOT = path.join(__dirname, '..');
const dem = JSON.parse(fs.readFileSync(path.join(ROOT, 'site/korea-dem.json'), 'utf8'));
dem.elev = Float32Array.from(dem.elev);
const near = (a, b, eps = 1e-6) => Math.abs(a - b) <= eps;

test('행렬·투영: lookAt 중심점은 화면 중앙, 역행렬 왕복, 광선은 원래 점을 지난다', () => {
  const {M4} = W;
  const mvp = W.M4.multiply(M4.perspective(Math.PI / 4, 1.5, 0.1, 100), M4.lookAt([0, 5, 10], [0, 0, 0], [0, 1, 0]));
  const s = W.project(mvp, [0, 0, 0], 600, 400);
  assert.ok(s.visible && near(s.x, 300, 1e-3) && near(s.y, 200, 1e-3));
  const above = W.project(mvp, [0, 1, 0], 600, 400);
  assert.ok(above.y < 200, '위쪽 점은 화면에서 위');
  const right = W.project(mvp, [1, 0, 0], 600, 400);
  assert.ok(right.x > 300, '+x(동쪽)는 화면 오른쪽 (남쪽 시점)');
  assert.equal(W.project(mvp, [0, 5, 20], 600, 400).visible, false, '카메라 뒤는 비표시');
  const inv = M4.invert(mvp), id = M4.multiply(mvp, inv);
  for (let i = 0; i < 16; i++) assert.ok(near(id[i], i % 5 === 0 ? 1 : 0, 1e-4));
  const ray = W.screenRay(inv, 300, 200, 600, 400);
  // 광선이 원점 방향을 향한다
  const toOrigin = [-ray.o[0], -ray.o[1], -ray.o[2]], l = Math.hypot(...toOrigin);
  assert.ok(near(toOrigin[0] / l, ray.d[0], 1e-4) && near(toOrigin[1] / l, ray.d[1], 1e-4) && near(toOrigin[2] / l, ray.d[2], 1e-4));
});

test('높이장 광선 교차: 평지/언덕에서 정확한 지점을 찾는다', () => {
  const ray = {o: [0, 10, 0], d: [0, -1, 0]};
  const hit = W.intersectHeightfield(ray, () => 0, 50);
  assert.ok(near(hit[1], 0, 1e-4));
  const hill = W.intersectHeightfield({o: [-5, 1, 0], d: [1, 0, 0]}, x => (x > 0 ? 2 : 0), 20);
  assert.ok(near(hill[0], 0, 0.03));
  assert.equal(W.intersectHeightfield({o: [0, 10, 0], d: [0, 1, 0]}, () => 0, 20), null);
});

test('좌표 변환 왕복과 고도 과장', () => {
  for (const [lon, lat] of [[120, 44], [127.5, 37.5], [135, 31]]) {
    assert.ok(near(W.xToLon(W.lonToX(lon)), lon) && near(W.zToLat(W.latToZ(lat)), lat));
  }
  assert.ok(W.latToZ(33) > W.latToZ(38), '남쪽이 +z (기본 시점은 남쪽에서 북쪽을 봄)');
  assert.ok(near(W.heightY(9000, 2), 9 * W.constants.V_KM * 2));
  assert.ok(near(W.heightY(1000, 4) / W.heightY(1000, 1), 4));
});

test('실제 DEM: 격자 크기·이중선형 보간·한라산/바다/결측', () => {
  assert.equal(dem.nx, 121); assert.equal(dem.ny, 105); assert.equal(dem.elev.length, 121 * 105);
  // 격자점에서는 원자료 그대로
  const i = 50, j = 40, lon = dem.lon0 + i * 0.125, lat = dem.lat0 - j * 0.125;
  assert.ok(near(W.sampleDem(dem, lon, lat), dem.elev[j * 121 + i], 1e-3));
  // 격자 사이는 네 점 가중 평균
  const mid = W.sampleDem(dem, lon + 0.0625, lat - 0.0625);
  const avg = (dem.elev[j * 121 + i] + dem.elev[j * 121 + i + 1] + dem.elev[(j + 1) * 121 + i] + dem.elev[(j + 1) * 121 + i + 1]) / 4;
  assert.ok(near(mid, avg, 1e-3));
  assert.ok(W.sampleDem(dem, 126.53, 33.36) > 900, '한라산 부근 고지대');
  assert.equal(W.sampleDem(dem, 124.0, 35.0), 0, '서해 바다 = 0');
  assert.ok(Number.isNaN(W.bilinear(new Float32Array([0, 1, NaN, 3]), 2, 2, 0.5, 0.5)), '결측은 이어 붙이지 않음');
});

test('NWP 격자 → DEM 재표본: 0.25° 격자점은 DEM 짝수 정점과 정확히 일치', () => {
  const meta = Object.assign({channels: 1}, W.constants.GRID_META), n = meta.nx * meta.ny;
  const v = new Float32Array(n).map((_, k) => k % meta.nx + 100 * Math.floor(k / meta.nx));
  const r = W.resampleToDem(v, meta, dem);
  assert.equal(r.length, dem.nx * dem.ny);
  assert.equal(r[(2 * 10) * dem.nx + 2 * 7], v[10 * meta.nx + 7]);
  assert.ok(near(r[(2 * 10) * dem.nx + 2 * 7 + 1], (v[10 * meta.nx + 7] + v[10 * meta.nx + 8]) / 2, 1e-4));
  assert.ok(Number.isNaN(W.sampleGrid(v, meta, 119, 37)), '영역 밖은 NaN');
  assert.ok(Number.isNaN(W.sampleGrid(null, meta, 127, 37)));
});

function manifest() {
  const g = (steps, fields) => Object.fromEntries(fields.map(f => [f, Object.fromEntries(steps.map(s => [String(s), {path: `grids/x/${f}_${s}`, nx: 61, ny: 53, channels: f === 'cloud3' ? 3 : 1}]))]));
  return {dates: {
    '20261220': {models: {
      KIM: {latest: '2026121912', runs: {'2026121912': {grids: g([0, 3], ['t2m', 'cloud3'])}}},
      ECMWF: {latest: '2026121918', runs: {'2026121918': {grids: g([0, 3, 6], ['t2m', 'dswrf'])}}}}},
    '20261221': {models: {
      ECMWF: {latest: '2026122018', runs: {'2026122012': {grids: g([0, 3], ['t2m', 'tp'])}, '2026122018': {grids: {}}}},
      GFS: {latest: '2026122018', runs: {'2026122012': {grids: {}}, '2026122018': {grids: g([0, 3, 6], ['t2m', 'cloud3', 'dswrf', 'tp'])}}},
      KIM: {latest: '2026122012', runs: {'2026122012': {grids: g([0, 3, 6, 9], ['t2m', 'cloud3', 'dswrf', 'tp'])}}}}}
  }};
}

test('빈 grids 런은 건너뛰고 실제 격자가 있는 최신 런을 고른다', () => {
  const mf = manifest();
  assert.equal(W.hasGrids({grids: {}}), false);
  assert.equal(W.hasGrids({grids: {t2m: {}}}), false);
  assert.equal(W.hasGrids({}), false);
  const ec = W.listRuns(mf, 'ECMWF');
  assert.deepEqual(ec.map(r => r.run), ['2026122012', '2026121918'], 'ECMWF 18Z(grids={})는 제외');
  assert.equal(W.pickDefaultRun(mf, 'ECMWF').run, '2026122012');
  const best = W.pickDefaultRun(mf);
  assert.equal(best.model, 'GFS'); assert.equal(best.run, '2026122018');
  // 같은 런 시각이면 cloud3 보유 모델 우선
  delete mf.dates['20261221'].models.GFS;
  const tie = W.pickDefaultRun(mf);
  assert.equal(tie.run, '2026122012'); assert.equal(tie.model, 'KIM');
  assert.equal(W.pickDefaultRun({dates: {d: {models: {GFS: {runs: {'2026010100': {grids: {}}}}}}}}), null);
  assert.deepEqual(W.stepsOf(W.listRuns(manifest(), 'KIM')[0].entry), [0, 3, 6, 9]);
  assert.equal(W.nearestStepIndex('2026122012', [0, 3, 6, 9], Date.UTC(2026, 11, 20, 17, 40)), 2);
  assert.equal(W.validKST('2026122012', 3), '12-21(월) 00시 KST');
});

function realManifest() {
  const local = path.join(ROOT, 'site/manifest.json');
  if (fs.existsSync(local)) return JSON.parse(fs.readFileSync(local, 'utf8'));
  try {
    const out = require('node:child_process').execFileSync('git', ['show', 'origin/site-data:manifest.json'],
      {cwd: ROOT, encoding: 'utf8', maxBuffer: 64 * 1024 * 1024, stdio: ['ignore', 'pipe', 'ignore']});
    return JSON.parse(out);
  } catch (e) { return null; }
}
const REAL_MF = realManifest();

test('실제 manifest(site-data): 모델별 선택 런은 항상 grids 보유, 빈 런 제외', {skip: !REAL_MF && 'site-data manifest 없음'}, () => {
  for (const m of W.constants.MODELS) {
    for (const r of W.listRuns(REAL_MF, m)) assert.ok(W.hasGrids(r.entry), `${m} ${r.run}`);
    const all = Object.values(REAL_MF.dates).flatMap(d => Object.entries((d.models && d.models[m] && d.models[m].runs) || {}));
    const empty = all.filter(([, e]) => !W.hasGrids(e)).map(([run]) => run);
    for (const run of empty) assert.ok(!W.listRuns(REAL_MF, m).some(r => r.run === run && !W.hasGrids(r.entry)));
  }
  const r = W.pickDefaultRun(REAL_MF);
  assert.ok(r && W.hasGrids(r.entry));
  assert.ok(W.stepsOf(r.entry).length > 0);
});

test('바람 유선: 이류 방향·경계, 지형 추종 높이', () => {
  const [lon1, lat1] = W.advect(127, 37, 10, 0, 1, 0.05);
  assert.ok(lon1 > 127 && near(lat1, 37), '서풍이면 동쪽으로');
  assert.ok(lon1 - 127 > 0.05, '고위도 경도 보정(cos lat)');
  const [, lat2] = W.advect(127, 37, 0, -5, 2, 0.05);
  assert.ok(near(lat2, 36.5));
  const sea = W.streamlineY(dem, 124, 35, 2, true), mountain = W.streamlineY(dem, 126.53, 33.36, 2, true);
  assert.ok(mountain > sea + W.heightY(800, 2), '산 위 유선은 지형을 따라 높아짐');
  assert.ok(near(W.streamlineY(dem, 126.53, 33.36, 2, false), sea), '지형 기복 OFF면 해수면 기준');
  assert.ok(near(W.streamlineY(dem, 126.53, 33.36, 4, true) / mountain, 2, 1e-6), '고도 과장 비례');
});

test('Dev 북서계절풍: 바다에서 북서→남동, 고지대 감속·지형 편향', () => {
  const [u, v] = W.monsoonWind(dem, 124, 35.5);
  assert.ok(u > 0 && v < 0, '북서풍(남동쪽으로 흐름)');
  const seaSpeed = Math.hypot(u, v), [mu, mv] = W.monsoonWind(dem, 128.6, 37.6);
  assert.ok(Math.hypot(mu, mv) < seaSpeed, '태백산맥 위 감속');
  const sc = W.snowScenario(dem, 3);   // 12시 KST
  const n = 61 * 53;
  assert.equal(sc.cloud3.length, 3 * n); assert.equal(sc.wind10.length, 2 * n);
  const val = (arr, lon, lat, ch = 0) => W.sampleGrid(arr, sc.meta, lon, lat, ch);
  assert.ok(val(sc.cloud3, 126.4, 36.0) >= 65, '서해안 하층운');
  assert.ok(val(sc.tp, 126.4, 36.0) >= 0.5, '서해안 강수/강설');
  assert.ok(val(sc.cloud3, 129.2, 36.4) < 20, '동해안 풍하측 맑음');
  assert.ok(val(sc.dswrf, 126.4, 36.0) < val(sc.dswrf, 129.2, 36.4), '서해안 저일사');
  assert.ok(val(sc.t2m, 126.4, 36.0) < 2);
  const rain = W.buildRain(sc.tp, sc.meta, dem, sc.t2m);
  assert.ok(rain.cells > 10 && rain.count === rain.cells * 12, '격자점당 교차 사각형 2장 = 12정점');
  assert.ok([...Array(rain.count).keys()].some(k => rain.verts[k * 7 + 6] === 1), '영하는 강설 커튼');
});

test('강수 커튼은 tp >= 0.5mm 에서만, 결측은 무시', () => {
  const meta = Object.assign({channels: 1}, W.constants.GRID_META), tp = new Float32Array(61 * 53);
  tp[100] = 0.49; tp[200] = 0.5; tp[300] = NaN; tp[400] = 30;
  const r = W.buildRain(tp, meta, dem, null);
  assert.equal(r.cells, 2);
  assert.equal(W.buildRain(null, meta, dem).count, 0);
});

test('정적 기하: 지형 메시·해안선(실파일)·측면·고도 상자', () => {
  const t = W.buildTerrain(dem);
  assert.equal(t.verts.length, 121 * 105 * 6); assert.equal(t.idx.length, 120 * 104 * 6);
  assert.ok(Math.max(...t.idx) < 65536);
  const seaFlags = [...Array(121 * 105).keys()].filter(k => t.verts[k * 6 + 5] === 1).length;
  assert.ok(seaFlags > 3000 && seaFlags < 121 * 105 - 1000, '바다/육지 구분');
  const geo = JSON.parse(fs.readFileSync(path.join(ROOT, 'site/surface-coast.json'), 'utf8'));
  assert.equal(geo.type, 'FeatureCollection');
  const coast = W.buildCoast(geo, dem);
  assert.ok(coast.length > 1000 && coast.length % 10 === 0, '선분 쌍(5 float × 2)');
  for (let k = 0; k < coast.length; k += 5) {
    const lon = W.xToLon(coast[k]), lat = W.zToLat(coast[k + 1]);
    assert.ok(lon >= 120 - 1e-6 && lon <= 135 + 1e-6 && lat >= 31 - 1e-6 && lat <= 44 + 1e-6);
  }
  assert.equal(W.buildSkirt(dem).length % 30, 0);
  const fr = W.buildFrame(dem);
  assert.deepEqual(Object.keys(fr.ranges).sort(), ['high', 'low', 'mid', 'posts']);
  assert.deepEqual(W.constants.LAYERS.map(l => [l.key, l.km]), [['low', 1.5], ['mid', 4.5], ['high', 9]]);
  const lut = W.buildLut({min: 0, max: 1, stops: ['#000000', '#ffffff']});
  assert.deepEqual([...lut.slice(0, 4)], [0, 0, 0, 255]); assert.deepEqual([...lut.slice(1020, 1024)], [255, 255, 255, 255]);
});

test('지점값: 표고·일사·기온·3층운·강수, 자료 없으면 결측(NaN)', () => {
  const sc = W.snowScenario(dem, 6);
  const frame = {metas: {cloud3: sc.meta, dswrf: sc.meta, t2m: sc.meta, tp: sc.meta}, cloud3: sc.cloud3, dswrf: sc.dswrf, t2m: sc.t2m, tp: sc.tp};
  const v = W.pointValues(frame, dem, 126.53, 33.36);
  assert.ok(v.elev > 900 && Number.isFinite(v.low) && Number.isFinite(v.mid) && Number.isFinite(v.high) && Number.isFinite(v.tp));
  const empty = W.pointValues({metas: {}}, dem, 127, 37);
  assert.ok(Number.isNaN(empty.dswrf) && Number.isNaN(empty.low) && Number.isFinite(empty.elev));
});

test('Dev/운영 격리: .staging-pill 없으면 툴바·예시 시나리오 0건', () => {
  const prod = {querySelector: () => null}, dev = {querySelector: s => (s === '.staging-pill' ? {} : null)};
  assert.equal(W.isStaging(prod), false); assert.equal(W.isStaging(dev), true); assert.equal(W.isStaging(null), false);
  assert.equal(W.stagingBarHTML(false), '');
  const bar = W.stagingBarHTML(true);
  assert.match(bar, /id="w3dStagingBar"/);
  assert.match(bar, /TEST · Dev 미리보기/);
  for (const label of ['실제 NWP', '유선 미리보기(북서계절풍)', '폭설·저일사 복합 예시']) assert.ok(bar.includes(label));
  assert.match(bar, /data-scn="real" class="w3d-scn on"/);
  assert.equal(W.resolveScenario(false, 'snow'), 'real');
  assert.equal(W.resolveScenario(false, 'wind'), 'real');
  assert.equal(W.resolveScenario(true, 'snow'), 'snow');
  assert.equal(W.resolveScenario(true, 'evil'), 'real');
  // 예시 자료 생성 경로는 resolveScenario 를 통과해야만 열린다
  const src = fs.readFileSync(path.join(ROOT, 'site/weather-3d.js'), 'utf8');
  assert.match(src, /S\.scenario = resolveScenario\(isStaging\(host\.document\), name\)/);
  assert.equal((src.match(/snowScenario\(S\.dem/g) || []).length, 1);
  assert.match(src, /if \(S\.scenario === 'snow'\) \{\n\s+const step/);
});

test('운영 wind10 미발행: 가짜 바람 없이 비활성 안내', () => {
  const src = fs.readFileSync(path.join(ROOT, 'site/weather-3d.js'), 'utf8');
  assert.match(src, /id="w3dL_wind" disabled/);
  assert.match(src, /바람 유선 \(10m 바람 격자 추가 예정\)/);
  assert.match(src, /if \(S\.scenario !== 'real'\) return true;\n\s+return !!\(S\.run && hasField\(S\.run\.entry, 'wind10'\)\);/);
});

test('외부 CDN 0개, 금지 표현 없음, 배터리 보호 훅', () => {
  const src = fs.readFileSync(path.join(ROOT, 'site/weather-3d.js'), 'utf8');
  const css = fs.readFileSync(path.join(ROOT, 'site/weather-3d.css'), 'utf8');
  assert.doesNotMatch(src + css, /https?:\/\//);
  assert.doesNotMatch(src + css, /(거점|순부하|리스크|완화|상방|하방)/);
  assert.match(src, /visibilitychange/);
  assert.match(src, /cancelAnimationFrame/);
  assert.match(src, /getContext\('webgl2', opts\) \|\| c\.getContext\('webgl', opts\)/);
  assert.match(src, /WebGL을 사용할 수 없어/);
  assert.match(css, /touch-action: none/);
  for (const v of ['입체 기본', '남쪽 저각(구름층 분리)', '위에서(2D)', '동쪽 측면']) assert.ok(Object.values(W.constants.VIEWS).some(x => x.label === v));
  assert.equal(W.constants.CITIES.length, 9);
});

test('surface-grid.js: readFrame export 및 wind10 경로 허용', () => {
  const sg = require('../site/surface-grid.js');
  assert.equal(typeof sg.readFrame, 'function');
  return Promise.all([
    assert.rejects(sg.readFrame({path: 'https://evil.example/x.f32.gz'}), /격자 경로 오류/),
    assert.rejects(sg.readFrame({path: 'grids/20261221/kim_2026122012/f003_evil_0123456789ab.f32.gz'}), /격자 경로 오류/)
  ]);
});

test('index.html 탭 배선: NWP 바로 옆 3D 탭, 섹션, 자산 순서', () => {
  const html = fs.readFileSync(path.join(ROOT, 'site/index.html'), 'utf8');
  assert.match(html, /<button data-tab="charts">NWP<\/button>\n\s*<button data-tab="3d">3D 기상장 α<\/button>\n\s*<button data-tab="3db">3D 기상장 β<\/button>/);
  assert.match(html, /<section id="tab-3d" class="tab card">/);
  assert.match(html, /href="weather-3d\.css\?v=1"/);
  assert.match(html, /src="weather-3d\.js\?v=2"/);
  assert.ok(html.indexOf('surface-grid.js') < html.indexOf('weather-3d.js'));
  assert.ok(html.indexOf('weather-3d.js') < html.indexOf('app.js'), '?tab=3d 즉시 활성화를 위해 app.js 보다 먼저');
  assert.match(html, /<button data-tab="energy" class="on">에너지기상<\/button>/, '기본 탭 유지');
});

test('app.js 배선: 탭 전환 activate/deactivate, 방향키, manifest 전달', () => {
  const src = fs.readFileSync(path.join(ROOT, 'site/app.js'), 'utf8');
  assert.match(src, /"tab-3d": \["w3dPrev", "w3dNext"\]/);
  assert.match(src, /window\.Weather3D\.activate\(MF\)/);
  assert.match(src, /window\.Weather3D\.deactivate\(\)/);
  assert.match(src, /window\.Weather3D\.setManifest\(MF\)/);
  // 탭 핸들러를 모의 DOM 에서 실행해 호출 순서 확인
  const part = src.slice(src.indexOf('// ── 탭 전환 ──'), src.indexOf('// ── 방향키 탐색'));
  const calls = [], buttons = [];
  const mk = tab => ({dataset: {tab}, hidden: false, classList: {add() {}, remove() {}}, click() { this.onclick(); }});
  buttons.push(mk('energy'), mk('3d'), mk('charts'));
  const sections = {};
  const context = vm.createContext({
    MF: {dates: {}}, location: {search: '?tab=3d'}, URLSearchParams,
    $: id => (sections[id] = sections[id] || {style: {}, classList: {add() {}, remove() {}}}),
    document: {querySelectorAll: () => buttons, querySelector: sel => buttons.find(b => sel.includes(`"${b.dataset.tab}"`)) || null},
    window: {Weather3D: {activate: mf => calls.push(['activate', !!mf]), deactivate: () => calls.push(['deactivate'])}}
  });
  vm.runInContext(part, context);
  assert.deepEqual(calls, [['activate', true]], '?tab=3d 진입 시 바로 활성화');
  buttons[2].click();
  assert.deepEqual(calls.at(-1), ['deactivate']);
});

test('교차 리뷰 회귀 방지: 지하진입 광선 차단·삼각형 DEM·정수근접 NaN 방지·런 XSS 차단·GLSL smoothstep·주간 스텝 우선', () => {
  const src = fs.readFileSync(path.join(ROOT, 'site/weather-3d.js'), 'utf8');
  // P1-1: 영역 진입 시 이미 지하인 광선(남쪽 빈 배경)은 교차하지 않아야 함
  const underRay = {o: [0, -1, 5], d: [0, -0.2, -1]};
  const hitUnder = W.intersectHeightfield(underRay, (x, z) => (Math.abs(x) <= 2 && Math.abs(z) <= 2 ? 0 : null), 20, 0.02);
  assert.equal(hitUnder, null);
  // P2-3: buildCoast 는 sampleDemTri 와 일치해 삼각형 메시 아래로 파묻히는 정점이 0개
  const triDem = {lon0: 126, lon1: 127, lat0: 38, lat1: 37, nx: 2, ny: 2, elev: new Float32Array([0, 1000, 1000, 0])};
  // 대각선(b-c: u+v=1) 정중앙(u=0.5, v=0.5)은 삼각형 메시에서는 1000m (이중선형은 500m)
  assert.ok(near(W.sampleDemTri(triDem, 126.5, 37.5), 1000, 1e-4));
  // P2-2: 부동소수점 오차(31.000000000000004)에서도 정확 격자점이 인접 NaN에 오염되지 않음
  const arr = new Float32Array(64).fill(NaN);
  arr[31] = 100;
  assert.equal(W.bilinear(arr, 64, 1, 31.000000000000004, 0), 100);
  // P1-3: 10자리 숫자 외 런 키 거부 & option innerHTML 미사용
  const badMf = {dates: {'20261221': {models: {KIM: {runs: {
    '2026122012" onclick="x': {grids: {t2m: {'0': {path: 'grids/20261221/kim_2026122012/f000_t2m_0123456789ab.f32.gz'}}}},
    '2026122012': {grids: {t2m: {'0': {path: 'grids/20261221/kim_2026122012/f000_t2m_0123456789ab.f32.gz'}}}}
  }}}}}};
  assert.deepEqual(W.listRuns(badMf, 'KIM').map(r => r.run), ['2026122012']);
  assert.doesNotMatch(src, /E\.Run\.innerHTML/);
  // P2-1: GLSL ES 역순 smoothstep 금지
  assert.doesNotMatch(src, /smoothstep\(\s*1\.0\s*,\s*0\./);
  // P1-2 & P2-4 & P2-5: contextLost · lostpointercapture · 강수 누적시간(window_h)
  assert.match(src, /S\.contextLost/);
  assert.match(src, /lostpointercapture/);
  assert.match(src, /window_h/);
  // UX: dswrf 기본 뷰는 자정(00 KST) 대신 주간(12·15 KST) 스텝 우선
  const steps = [0, 3, 6, 9, 12, 15, 18, 21]; // run 2026122012 UTC -> +3h=00KST, +15h=12KST, +18h=15KST
  const idxDay = W.pickInitialStepIndex('2026122012', {grids: {dswrf: {'3': {}, '15': {}, '18': {}}}}, steps, 'dswrf', Date.UTC(2026, 11, 20, 15, 0));
  assert.equal(steps[idxDay], 15);
});
