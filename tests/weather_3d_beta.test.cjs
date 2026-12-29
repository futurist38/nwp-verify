const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const B = require('../site/weather-3d-beta.js');
const ROOT = path.join(__dirname, '..');
const GH = [1000, 925, 850, 700, 500, 400, 300, 200], STD = {1000: 111, 925: 762, 850: 1457, 700: 3012, 500: 5574, 400: 7185, 300: 9164, 200: 11784};
const near = (a, b, e) => assert.ok(Math.abs(a - b) <= e, `${a} ≉ ${b}`);

test('부호화 표: linear·log·결측이 column_grid.py 규칙과 같다', () => {
  const lin = B.valueTable({offset: -63.5, scale: 0.5}), log = B.valueTable({enc: 'log'});
  assert.equal(lin[127], 0); assert.ok(Number.isNaN(lin[255]));
  assert.equal(log[0], 0); near(log[1], 1e-4, 1e-9); near(log[254], 10, 1e-4);
});

test('프레임 해석: 크기가 맞지 않으면 그리지 않고 오류', () => {
  const planes = [{name: 'cc', level: 850, nx: 2, ny: 1, offset: 0, scale: 0.4}];
  near(B.decodeFrame(planes, Uint8Array.of(0, 250)).get('cc850')[1], 100, 1e-4);
  assert.throws(() => B.decodeFrame(planes, Uint8Array.of(0)), /크기 불일치/);
  assert.throws(() => B.decodeFrame(planes, Uint8Array.of(0, 1, 2)), /크기 불일치/);
});

test('높이·기온: 표준대기 지위고도에서 표준 기온이 나온다', () => {
  const z = [], t = []; B.heightsAt([850, 600, 500], GH, GH.map(p => STD[p]), z, t);
  near(z[0], 1.457, 1e-6); near(z[2], 5.574, 1e-6); near(z[1], 4.206, 0.12); near(t[0], 5.5, 1.5); near(t[2], -21.2, 2);
});

function frame(model, set) {
  const levels = [1000, 950, 925, 850, 700, 600, 500, 400, 300, 200], fields = new Map(), planes = [], put = (name, level, v) => { const a = new Float32Array(9).fill(v); a.nx = a.ny = 3; fields.set(name + level, a); planes.push({name, level, nx: 3, ny: 3}); };
  for (const l of levels) for (const n of model === 'KIM' ? ['cc'] : ['cc', 'clw', 'ice']) put(n, l, set(n, l));
  for (const l of GH) put('gh', l, STD[l]);
  return [planes, fields];
}
const at = (v, km) => v.vol[Math.floor(km / B.constants.TOP_KM * B.constants.NZ) * 9 + 4];

test('GFS 볼륨: 구름물이 있는 높이에만 구름이 생긴다', () => {
  const v = B.buildVolume(...frame('GFS', (n, l) => n === 'clw' && l === 850 ? 0.2 : 0), () => 0);
  assert.ok(at(v, 1.5) > 100); assert.equal(at(v, 5), 0); assert.equal(at(v, 9), 0); assert.ok(v.tau[4] > 5 && Math.abs(v.bands[12] - v.tau[4]) < 1e-3, '하층 두께로만 센다'); assert.equal(v.missing, 0);
});

test('KIM 볼륨: 구름 있는 층끼리는 이어지고, 맑은 층은 비고, 지형 아래는 그리지 않는다', () => {
  const make = dry => B.buildVolume(...frame('KIM', (n, l) => l === dry || l < 440 ? 0 : 100), () => 1);
  const wet = make(0), gap = make(700);
  assert.ok(at(wet, 3) > 50, '하층과 중층 사이가 이어진다'); assert.ok(at(gap, 3) < at(wet, 3) * 0.6, '맑은 층에서는 끊긴다'); assert.equal(at(wet, 0.5), 0); assert.equal(at(wet, 10), 0);
});

test('결측은 0 구름이 아니라 결측 비율로 남는다', () => {
  const [planes, fields] = frame('GFS', () => 0.1); fields.get('clw850')[4] = NaN;
  near(B.buildVolume(planes, fields, () => 0).missing, 1 / 9, 1e-9);
});

test('국지: 구름물이 있으면 운량 면이 없어도 구름물로 그리고, 구름 없는 기둥은 비운다', () => {
  const [planes, fields] = frame('GFS', (n, l) => n === 'clw' && l === 850 ? 0.3 : 0), only = planes.filter(p => p.name !== 'cc');
  fields.get('clw850')[0] = 0; const v = B.buildVolume(only, fields, () => 0);
  assert.ok(at(v, 1.5) > 100); assert.equal(v.tau[0], 0); assert.equal(v.heights.length, 10); near(v.heights[3], 1.457, 1e-6);
});

test('국지: 눈으로 분류된 상층 얼음도 구름으로 그린다', () => {
  const [planes, fields] = frame('GFS', () => 0); for (const p of planes.filter(q => q.name === 'ice')) { const v = new Float32Array(9).fill(p.level === 400 ? 0.2 : 0); v.nx = v.ny = 3; fields.set('snow' + p.level, v); }
  assert.ok(at(B.buildVolume(planes, fields, () => 0), 7.2) > 25); for (let i = 0; i < 9; i++) fields.get('snow400')[i] = 0; assert.equal(at(B.buildVolume(planes, fields, () => 0), 7.2), 0); const cf = new Float32Array(9).fill(100); cf.nx = cf.ny = 3; fields.set('cf400', cf); const faint = at(B.buildVolume(planes, fields, () => 0), 7.2); const low = B.buildVolume(planes, fields, () => 0, 6.5); assert.equal(at(low, 7.2), 0, '국지는 상층을 그리지 않는다'); assert.equal(low.bands[2], 0); assert.ok(faint > 10 && faint < 30, '물·얼음이 거의 없어도 층별 운량이 있으면 옅게 보인다'); assert.equal(at(B.buildVolume(planes, fields, () => 0), 3), 0);
  assert.ok(B.extinctionOf(0, 0, 400, -30, 0.1) < B.extinctionOf(0, 0.1, 400, -30));
});

test('유선: 바람 방향으로 움직이고 실제 풍속으로 색을 정한다', () => {
  const w = B.constants.WINDS[0], [lo, la, sp] = B.advect(127, 37, 10, -10, 0.1, w);
  assert.ok(lo > 127 && la < 37); near(sp, 14.142, 1e-3); assert.equal(B.speedClass(sp, w.lim), 3); assert.equal(B.speedClass(3, w.lim), 0);
});

test('구름 색: 높이에 따라 끊김 없이 이어지고, 고도 강조는 고른 높이만 남긴다', () => {
  for (const [key, {stops}] of Object.entries(B.constants.PALETTES)) {
    if (!stops) { assert.deepEqual(B.cloudColor(5, key), [255, 255, 255]); continue; }
    assert.equal(stops[0][0], 0); assert.equal(stops.at(-1)[0], 12); assert.deepEqual(B.cloudColor(0, key), stops[0][1]); assert.deepEqual(B.cloudColor(12, key), stops.at(-1)[1]);
    for (let km = 0; km < 12; km += 0.1) assert.ok(Math.hypot(...B.cloudColor(km + 0.1, key).map((v, i) => v - B.cloudColor(km, key)[i])) < 13, `${key} ${km}`);
  }
  const warm = km => { const [r, , b] = B.cloudColor(km, 'layer'); return r - b; };
  assert.ok(warm(1) > 100 && warm(9) < -80 && Math.abs(warm(5)) < 40, '층별: 하층 따뜻하게, 상층 파랗게, 중층은 중간');
  assert.deepEqual(Object.keys(B.constants.PALETTES), ['layer', 'white']);
  assert.equal(B.thickness([40, 0, 0.5], 1.5), 1, '두꺼운 하층은 진하게'); assert.equal(B.thickness([40, 0, 0.5], 9), 0, '그 위의 얇은 상층은 하얗게');
  assert.equal(B.focusWeight(9, -1), 1); assert.equal(B.focusWeight(3, 3), 1); near(B.focusWeight(9, 3), 0.12, 1e-9);
});

test('목록·경로 검증과 같은 유효시각 찾기', () => {
  assert.deepEqual(B.checkIndex({version: 2, models: {GFS: ['2026122200', '../x'], KIM: null}}), {BLEND: [], KIML: [], GFS: ['2026122200']});
  assert.deepEqual(B.checkIndex(null), {BLEND: [], KIML: [], GFS: []});
  const meta = {version: 2, model: 'GFS', run: '2026122200', planes: [], steps: {3: {file: 'f003_0123456789ab.u8.gz'}, 6: {file: 'f006_0123456789ab.u8.gz'}}};
  assert.equal(B.checkMeta(meta, 'GFS', '2026122200'), meta); assert.equal(B.nearestStep(meta, Date.UTC(2026, 11, 22, 7)), 6);
  assert.throws(() => B.checkMeta({...meta, steps: {3: {file: '../../evil'}}}, 'GFS', '2026122200'), /경로 오류/);
  assert.equal(B.kst(Date.UTC(2026, 11, 22, 15)), '12-23(수) 00시');
});

test('배선: 단일 3D 기상장 α 탭, 구 α 제거, 외부 주소 없음, 예시 자료 없음, 떠나면 정지', () => {
  const html = fs.readFileSync(path.join(ROOT, 'site/index.html'), 'utf8'), app = fs.readFileSync(path.join(ROOT, 'site/app.js'), 'utf8');
  const src = fs.readFileSync(path.join(ROOT, 'site/weather-3d-beta.js'), 'utf8'), css = fs.readFileSync(path.join(ROOT, 'site/weather-3d-beta.css'), 'utf8');
  assert.match(html, /data-tab="3d">3D 기상장 α<\/button>/);
  assert.doesNotMatch(html, /data-tab="3db"/);
  assert.doesNotMatch(html, /weather-3d\.js/);
  assert.match(html, /<section id="tab-3d" class="tab card">\s*<div id="w3bApp"/);
  assert.ok(html.indexOf('weather-3d-beta.js') < html.indexOf('app.js')); assert.match(app, /Weather3DBeta\.activate\(\)/); assert.match(app, /Weather3DBeta\.deactivate\(\)/);
  assert.match(app, /"tab-3d": \["w3bPrev", "w3bNext"\]/); for (const line of src.slice(src.indexOf('#version 300 es\nprecision'), src.indexOf('function initGL')).split('\n')) assert.doesNotMatch(line, /uniform[^\n]*\/\//, '셰이더 선언 줄에 주석 금지'); assert.doesNotMatch(src + css, /https?:\/\//); assert.match(src, /층별 자료가 아직 없습니다/); assert.match(src, /cancelAnimationFrame/); assert.match(css, /touch-action: none/);
});

test('보는 범위는 모델이 아니라 범위 단추로만 정해진다', () => {
  const {REGIONS} = B.constants, src = require('node:fs').readFileSync(require('node:path').join(__dirname, '../site/weather-3d-beta.js'), 'utf8');
  assert.deepEqual(Object.keys(REGIONS), ['near', 'wide']); assert.equal(B._state.region, 'near');
  assert.deepEqual(B.clipBox({lon0: 120, lon1: 135, lat0: 44, lat1: 31}, REGIONS.near.box), REGIONS.near.box);
  assert.deepEqual(B.clipBox(REGIONS.near.box, {lon0: 120, lon1: 135, lat0: 44, lat1: 31}), REGIONS.near.box);
  const body = src.slice(src.indexOf('  function aim('), src.indexOf('  function goStep('));
  assert.ok(!/S\.frame|S\.model/.test(body), '시점이 모델에 따라 달라지면 안 된다');
  assert.equal(src.match(/\baim\(\)/g).length, 3, '처음 열 때와 범위를 바꿀 때만 시점을 옮긴다');   // 정의 + 두 곳
});

test('유선은 기기의 애니메이션 줄이기 설정과 상관없이 움직인다', () => {
  const src = require('node:fs').readFileSync(require('node:path').join(__dirname, '../site/weather-3d-beta.js'), 'utf8');
  assert.ok(!src.includes('prefers-reduced-motion'));
});

test('위성보정: 저장한 소산계수를 그대로 쓰고, 48시간 뒤와 밤에는 안내가 바뀐다', () => {
  const planes = [], fields = new Map(), put = (name, level, v) => { const a = new Float32Array(9).fill(v); a.nx = a.ny = 3; planes.push({name, level, nx: 3, ny: 3}); fields.set(name + level, a); };
  for (const l of [1000, 925, 850, 700, 500, 400, 300, 200]) put('ext', l, l === 850 ? 0.4 : 0);
  GH.forEach(l => put('gh', l, STD[l]));
  const v = B.buildVolume(planes, fields, () => 0), k = Math.floor(1.457 / 0.3), e = (v.vol[k * 9] / 255) ** 2 * 80;
  assert.ok(e > 3 && e < 4.2, `0.4 × 10 = 4/km 근처: ${e}`); assert.equal(v.bands[2], 0);
  const f = {model: 'BLEND', step: 27, valid: Date.UTC(2026, 11, 23, 3), blend: {both: [24, 27]}};
  assert.equal(B.nameOf(f), 'KIM국지+GFS 위성보정'); assert.ok(!B.noteOf(f).includes('밤에는'));
  assert.ok(B.nameOf({...f, step: 51}).startsWith('GFS 위성보정')); assert.ok(B.noteOf({...f, step: 51}).includes('48시간'));
  assert.ok(B.noteOf({...f, valid: Date.UTC(2026, 11, 23, 15)}).includes('밤에는'));
});

test('높이 단추: 범위마다 세 단계이고 갈수록 높다', () => {
  const {REGIONS, HEIGHTS} = B.constants; assert.equal(B._state.height, 1);
  for (const r of Object.values(REGIONS)) { assert.equal(r.tall.length, HEIGHTS.length); assert.ok(r.tall[0] < r.tall[1] && r.tall[1] < r.tall[2]); }
});

test('단면 위도/경도선은 옮기는 동안만, 높이 표시는 850·500·300hPa', () => {
  const src = require('node:fs').readFileSync(require('node:path').join(__dirname, '../site/weather-3d-beta.js'), 'utf8');
  assert.deepEqual(B.constants.MARKS, [850, 500, 300]); assert.equal(B._state.latTimer, 0);
  assert.match(src, /if \(S\.latTimer\) \{\s*x\.strokeStyle = '#fff'; x\.setLineDash\(\[10, 7\]\)/);
});

test('0℃ 등온선(빙결고도) 계산과 등압면 등고선 추출(Marching Squares)', () => {
  // 표준대기: 850hPa(+5.5℃) ~ 700hPa(-4.5℃) 사이 약 2.3km 부근에서 0℃ 교차
  const ghFields = GH.map(p => Object.assign(new Float32Array(9).fill(STD[p]), {nx: 3, ny: 3}));
  const z0 = B.freezingHeightKm(GH, ghFields, 0.5, 0.5);
  assert.ok(z0 > 1.8 && z0 < 2.8, `표준대기 0℃ 고도 예상 ~2.3km, 실제 ${z0}`);
  // 전층 영하(지표부터 차가움): 0 반환
  const cold = GH.map((p, i) => Object.assign(new Float32Array(9).fill(STD[p] * (0.88 + i * 0.002)), {nx: 3, ny: 3}));
  assert.equal(B.freezingHeightKm(GH, cold, 0.5, 0.5), 0);
  // 결측 NaN 포함 시 NaN
  const bad = ghFields.map(a => Object.assign(Float32Array.from(a), {nx: 3, ny: 3}));
  bad[2].fill(NaN);
  assert.ok(Number.isNaN(B.freezingHeightKm(GH, bad, 0.5, 0.5)));

  // 등고선 추출: 5400~5640 선형 경사에서 60m 간격 등고선(5460, 5520, 5580) 추출, NaN 셀은 건너뜀
  const nx = 5, ny = 5, g = new Float32Array(nx * ny);
  for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) g[j * nx + i] = 5400 + i * 60;
  const c = B.extractContours(g, nx, ny, 60);
  assert.deepEqual(c.map(x => x.val), [5460, 5520, 5580, 5640]);
  assert.ok(c.every(x => x.segs.length === 4));
  g[0] = NaN;
  const cNan = B.extractContours(g, nx, ny, 60);
  assert.ok(cNan.length > 0 && cNan.every(x => x.segs.every(s => s.every(Number.isFinite))));
});

test('2단 접이식 세부 설정 및 기본값(등고선 OFF · 세부설정 닫힘 · 동서 단면)', () => {
  assert.equal(B._state.contour, false);
  assert.equal(B._state.showAdv, false);
  assert.equal(B._state.secAxis, 'lat');
});
