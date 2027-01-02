/* 3D 기상장 α — 기압면별 구름(볼륨) × 실측 DEM × 흐르는 바람 유선 × 등압면 등고선 × 동서/남북 연직 단면. 자료: column_grid.py 의 column/ 격자.
   - GFS: 모델이 준 층별 구름물·구름얼음을 그대로 그린다.
   - KIM 국지(1km → 약 2km 로 평균): 모델이 준 층별 구름물·구름얼음을 그대로 그린다. 남한 주변만, 48시간까지.
   - KIM국지+GFS 위성보정(BLEND): cloud_blend.py 가 만든 층별 소산계수(ext)를 그대로 그린다. 높이는 모델, 전체 두께는 GK2A 로 학습한 값.
   - WebGL2 볼륨 광선 적분 + 2D 유선·등고선 캔버스. 외부 라이브러리·CDN 없음. 탭을 떠나면 그리기를 멈춘다.
   - 자료가 없으면 예시로 채우지 않고 없다고 표시한다. */
(function (host) {
  'use strict';

  // ── 상수 ──
  const MODELS = ['BLEND', 'KIML', 'GFS'];
  const LABEL = {BLEND: 'KIM국지+GFS 위성보정', KIML: 'KIM 국지(중·하층)', GFS: 'GFS 원본'};
  const NZ = 40, TOP_KM = 12, DZ = TOP_KM / NZ;
  // 보는 범위. 화면 중심·거리·높이 과장·잘라내기가 모델이 아니라 범위로만 정해져, 모델을 바꿔도 같은 장면이다
  // tall: 1 km → 화면 단위 (위도 1° = 1, 약 111km). '높이' 단추 보통·크게·더 크게 순서. 0.1 이 약 11배 강조
  const REGIONS = {near: {name: '남한', tall: [0.1, 0.25, 0.4], box: {lon0: 124.5, lon1: 130.5, lat0: 39, lat1: 33}}, wide: {name: '한반도 전체', tall: [0.2, 0.35, 0.5], box: null}};
  const HEIGHTS = ['보통', '크게', '더 크게'];
  const MARKS = [850, 500, 300];                   // 높이를 표시하는 대표 기압면 (hPa)
  const CONTOUR_STEP = {925: 30, 850: 30, 700: 30, 500: 60, 300: 120}; // 기압면별 지위고도 등고선 간격(m)
  const COS_MID = Math.cos(37.5 * Math.PI / 180);
  const CITIES = [['서울', 126.978, 37.566], ['강릉', 128.876, 37.752], ['대전', 127.385, 36.351], ['대구', 128.601, 35.871],
    ['광주', 126.853, 35.160], ['부산', 129.075, 35.180], ['제주', 126.531, 33.500]];
  // 이름, 방위, 기울기, 화면 가운데에 둘 높이(km): 옆에서 볼 때는 높여야 아래쪽이 비지 않는다
  const VIEWS = {default: ['입체', -0.4, 0.62, 3], south: ['남쪽에서', 0, 0.1, 5.5], east: ['동쪽에서', Math.PI / 2, 0.1, 5.5], top: ['위에서', 0, 1.5, 0]};
  // 유선: 고도별 색 구간(m/s)과 화면 속도(°/(m/s·s))
  const WINDS = [
    {level: 0, name: '지상', lim: [5, 9, 14], k: 0.1}, {level: 925, name: '925', lim: [5, 9, 14], k: 0.1},
    {level: 850, name: '850', lim: [5, 9, 14], k: 0.09}, {level: 700, name: '700', lim: [10, 18, 28], k: 0.06},
    {level: 500, name: '500', lim: [15, 28, 42], k: 0.04}, {level: 300, name: '300', lim: [25, 40, 55], k: 0.03}
  ];
  const WIND_COLORS = ['226,242,255', '255,255,255', '255,236,150', '255,176,96'];
  const TRAIL = 64, STEP = 0.025;
  // 구름 색: 높이(km)별 색을 이어서 칠하고, 두께는 진하기로 나타낸다.
  // 층별: 하층 따뜻한 색, 중층 옅은 중간색, 상층 파란색. 하층과 상층이 겹쳐 비치면 중층 같은 옅은 색이 되어 딴 색이 생기지 않는다.
  // 층 경계는 기상청 층별 운량 정의(680·440hPa)의 표준대기 높이이고, 그 앞뒤 0.5km 에서 색이 넘어간다.
  const LAYER_EDGES = [3.2, 6.5];
  const PALETTES = {
    layer: {name: '층별', stops: [[0, [224, 98, 62]], [2.7, [255, 180, 112]], [3.7, [252, 216, 214]], [6, [216, 204, 242]], [7, [104, 168, 255]], [12, [178, 226, 255]]]},
    white: {name: '흰색', stops: null}
  };
  const TOP_OF = {KIML: LAYER_EDGES[1]};            // 국지는 중·하층만 그린다: GK2A 검증에서 상층운을 절반쯤 놓치고 너무 투명했다(README, 2026-12-22)
  const TINT_N = 25;                               // 셰이더에 넘기는 색 표: 0~12km 를 0.5km 간격으로
  const THICK = [Math.log(2), Math.log(40)];       // 층 광학두께 2 → 40 을 로그 눈금으로: 밝은 색 → 진한 색
  const THIN = 0.6;                                // 국지 상층(450hPa 위): 얼음이 매우 적어 그대로면 투명하므로 층별 운량 100% 인 곳은 적어도 이만큼(1/km) 보이게 한다
  const FOCUS_HALF = 1.2;                          // 고도 강조: 고른 높이 ±1.2km 만 또렷하게

  // ── 순수 계산 ──
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  function interp(x, xs, ys) {
    if (x <= xs[0]) return ys[0];
    for (let i = 1; i < xs.length; i++) if (x <= xs[i]) return ys[i - 1] + (ys[i] - ys[i - 1]) * (x - xs[i - 1]) / (xs[i] - xs[i - 1]);
    return ys[ys.length - 1];
  }
  /** 바이트 → 물리값 표 (column_grid.py encode 의 역) */
  function valueTable(p) {
    const t = new Float32Array(256);
    for (let b = 0; b < 255; b++) t[b] = p.enc === 'log' ? (b ? 10 ** (-4 + 5 * (b - 1) / 253) : 0) : p.offset + p.scale * b;
    t[255] = NaN;
    return t;
  }
  function decodeFrame(planes, bytes) {
    let at = 0; const out = new Map();
    for (const p of planes) {
      const n = p.nx * p.ny, table = valueTable(p), a = new Float32Array(n);
      if (at + n > bytes.length) throw new Error('층별 격자 크기 불일치');
      for (let i = 0; i < n; i++) a[i] = table[bytes[at + i]];
      a.nx = p.nx; a.ny = p.ny; at += n; out.set(p.name + p.level, a);
    }
    if (at !== bytes.length) throw new Error('층별 격자 크기 불일치');
    return out;
  }
  function sample(a, nx, ny, fx, fy) {
    const x = clamp(fx, 0, 1) * (nx - 1), y = clamp(fy, 0, 1) * (ny - 1), i = Math.min(nx - 2, x | 0), j = Math.min(ny - 2, y | 0), u = x - i, v = y - j, k = j * nx + i;
    return (a[k] * (1 - u) + a[k + 1] * u) * (1 - v) + (a[k + nx] * (1 - u) + a[k + nx + 1] * u) * v;
  }
  /** 운량·기온으로 어림한 소산계수(1/km). 얼음구름일수록 얇게 */
  const opacityOf = tC => interp(tC, [-55, -40, -20, 0], [0.25, 0.6, 3, 8]);
  /** 구름물·구름얼음(g/kg) → 소산계수(1/km). 유효반지름 물 10µm, 얼음 40µm, 눈 120µm 가정 */
  function extinctionOf(liquid, ice, hPa, tC, snow = 0) {
    const rho = hPa * 100 / (287.05 * (tC + 273.15));          // kg/m³, 혼합비 g/kg × rho = g/m³
    return (liquid * 150 + ice * 37.5 + snow * 12.5) * rho;
  }
  /** 지위고도 층(ghLv)에서 임의 기압면의 높이(km)와 기온(℃, 층후로 계산) */
  function heightsAt(levels, ghLv, gh, z, t) {
    const n = ghLv.length, lnp = ghLv.map(p => -Math.log(p)), mid = [], temp = [];
    for (let i = 1; i < n; i++) { mid.push((lnp[i] + lnp[i - 1]) / 2); temp.push(9.80665 * (gh[i] - gh[i - 1]) / (287.05 * (lnp[i] - lnp[i - 1])) - 273.15); }
    for (let k = 0; k < levels.length; k++) { const l = -Math.log(levels[k]); z[k] = interp(l, lnp, gh) / 1000; t[k] = interp(l, mid, temp); }
  }
  const levelsOf = (planes, name) => planes.filter(p => p.name === name).map(p => p.level);
  function meanHeights(levels, ghLv, gh) {
    const z = [], avg = gh.map(a => a.reduce((s, v) => s + v, 0) / a.length); heightsAt(levels, ghLv, avg, z, []); return z;
  }
  /** 지위고도 층후에서 0℃ 등온선(빙결고도 추정, km) 계산. 역전층(상공 영상층)이 있으면 최상단 0℃ 교차를 반환, 전층 영하면 0, 전층 영상이면 NaN */
  function freezingHeightKm(ghLv, ghFields, gx, gy) {
    const n = ghLv.length; if (n < 2) return NaN;
    const g = new Array(n);
    for (let k = 0; k < n; k++) { const a = ghFields[k]; g[k] = sample(a, a.nx, a.ny, gx, gy); if (!Number.isFinite(g[k])) return NaN; }
    const lnp = ghLv.map(p => -Math.log(p)), zMid = [], tMid = [];
    for (let i = 1; i < n; i++) {
      zMid.push((g[i] + g[i - 1]) / 2000);
      tMid.push(9.80665 * (g[i] - g[i - 1]) / (287.05 * (lnp[i] - lnp[i - 1])) - 273.15);
    }
    let crossing = NaN;
    for (let i = 1; i < tMid.length; i++) {
      if (tMid[i - 1] > 0 && tMid[i] <= 0) {
        crossing = clamp(zMid[i - 1] + (zMid[i] - zMid[i - 1]) * (0 - tMid[i - 1]) / (tMid[i] - tMid[i - 1]), 0, TOP_KM);
      }
    }
    if (Number.isFinite(crossing)) return crossing;
    return tMid.every(t => t <= 0) ? 0 : NaN;
  }
  /** Marching Squares 로 등압면 지위고도 등고선 추출 (정규화 격자 좌표 0~1) */
  function extractContours(grid, nx, ny, step) {
    if (!grid || nx < 2 || ny < 2 || !(step > 0)) return [];
    let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < grid.length; i++) { const v = grid[i]; if (Number.isFinite(v)) { if (v < lo) lo = v; if (v > hi) hi = v; } }
    if (!Number.isFinite(lo) || !Number.isFinite(hi)) return [];
    const start = Math.ceil(lo / step) * step, end = Math.floor(hi / step) * step, out = [];
    const frac = (a, b, v) => Math.abs(b - a) < 1e-9 ? 0.5 : clamp((v - a) / (b - a), 0, 1);
    for (let val = start; val <= end && out.length < 25; val += step) {
      const segs = [];
      for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
        const v0 = grid[j * nx + i], v1 = grid[j * nx + i + 1], v2 = grid[(j + 1) * nx + i + 1], v3 = grid[(j + 1) * nx + i];
        if (!Number.isFinite(v0 + v1 + v2 + v3)) continue;
        const pts = [];
        if ((v0 < val) !== (v1 < val)) pts.push([(i + frac(v0, v1, val)) / (nx - 1), j / (ny - 1)]);
        if ((v1 < val) !== (v2 < val)) pts.push([(i + 1) / (nx - 1), (j + frac(v1, v2, val)) / (ny - 1)]);
        if ((v3 < val) !== (v2 < val)) pts.push([(i + frac(v3, v2, val)) / (nx - 1), (j + 1) / (ny - 1)]);
        if ((v0 < val) !== (v3 < val)) pts.push([i / (nx - 1), (j + frac(v0, v3, val)) / (ny - 1)]);
        if (pts.length === 2) segs.push([pts[0][0], pts[0][1], pts[1][0], pts[1][1]]);
        else if (pts.length === 4) { segs.push([pts[0][0], pts[0][1], pts[1][0], pts[1][1]], [pts[2][0], pts[2][1], pts[3][0], pts[3][1]]); }
      }
      if (segs.length) out.push({val, segs});
    }
    return out;
  }
  /** 프레임 → 볼륨(소산계수의 제곱근 부호화, 아래→위·북→남) + 기둥 광학두께 + 평균 층 높이 */
  function buildVolume(planes, fields, elevKm, top = Infinity) {
    const kind = ['ext', 'clw', 'cc'].find(n => planes.some(p => p.name === n)), levels = levelsOf(planes, kind), nl = levels.length, ghLv = levelsOf(planes, 'gh');
    const ref = fields.get(kind + levels[0]), nx = ref.nx, ny = ref.ny, n = nx * ny, vol = new Uint8Array(n * NZ), tau = new Float32Array(n), bands = new Float32Array(n * 3);
    const src = kind === 'clw' ? null : levels.map(l => fields.get(kind + l)), liq = src ? null : levels.map(l => fields.get('clw' + l)), ice = src ? null : levels.map(l => fields.get('ice' + l));
    const snow = fields.has('snow' + levels[0]) ? levels.map(l => fields.get('snow' + l)) : null;
    const cf = levels.some(l => fields.has('cf' + l)) ? levels.map(l => fields.get('cf' + l) || null) : null;
    const gh = ghLv.map(l => fields.get('gh' + l)), g = new Array(ghLv.length), z = new Array(nl), t = new Array(nl), e = new Array(nl);
    let missing = 0;
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const c = j * nx + i, fx = i / (nx - 1), fy = j / (ny - 1);
      let any = false; for (let k = 0; k < nl && !any; k++) any = src ? src[k][c] !== 0 : liq[k][c] !== 0 || ice[k][c] !== 0 || (snow !== null && snow[k][c] !== 0) || (cf !== null && cf[k] !== null && cf[k][c] !== 0);
      if (!any) continue;                                      // 구름이 전혀 없는 기둥 (결측 NaN 은 여기 걸리지 않는다)
      for (let k = 0; k < g.length; k++) g[k] = sample(gh[k], gh[k].nx, gh[k].ny, fx, fy);
      heightsAt(levels, ghLv, g, z, t);
      if (src) for (let k = 0; k < nl; k++) e[k] = kind === 'ext' ? src[k][c] * 10 : src[k][c] / 100 * opacityOf(t[k]);
      else for (let k = 0; k < nl; k++) e[k] = extinctionOf(liq[k][c], ice[k][c], levels[k], t[k], snow ? snow[k][c] : 0);
      if (cf) for (let k = 0; k < nl; k++) if (cf[k]) e[k] = Math.max(e[k], cf[k][c] / 100 * THIN);
      if (e.some(v => !Number.isFinite(v)) || !Number.isFinite(z[0])) { missing++; continue; }
      const ground = elevKm(fx, fy); let s = 0, q = 0;
      for (let k = 0; k < NZ; k++) {
        const h = (k + 0.5) * DZ; if (h < ground) continue; if (h > top) break;
        while (q < nl - 2 && h > z[q + 1]) q++;
        const v = h > z[nl - 1] + 0.6 ? 0 : e[q] + (e[q + 1] - e[q]) * clamp((h - z[q]) / (z[q + 1] - z[q]), 0, 1);
        if (v > 0) { vol[k * n + c] = Math.round(Math.sqrt(Math.min(v, 80) / 80) * 255); s += v * DZ; bands[c * 3 + (h < LAYER_EDGES[0] ? 0 : h < LAYER_EDGES[1] ? 1 : 2)] += v * DZ; }
      }
      tau[c] = s;
    }
    return {vol, tau, bands, nx, ny, levels, heights: meanHeights(levels, ghLv, gh), missing: missing / n};
  }
  const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
  /** 높이(km) → 구름 색 [r,g,b] (셰이더의 tint 와 같은 식) */
  function cloudColor(km, palette) {
    const st = PALETTES[palette].stops; if (!st) return [255, 255, 255];
    const xs = st.map(q => q[0]); return [0, 1, 2].map(k => interp(km, xs, st.map(q => q[1][k])));
  }
  /** 가장 두꺼운 구름의 밝기. 흰색은 진한 회색까지, 층별 색은 탁해지지 않을 만큼만 어둡게 */
  const thickShade = () => PALETTES[S.palette].stops ? 0.82 : 0.3;
  /** 그 높이가 속한 층(하·중·상)의 광학두께 → 0(얇음)~1(두꺼움). bands: 층마다 한 값 (셰이더의 thickness 와 같은 식) */
  function thickness(bands, km) {
    const m = smooth(LAYER_EDGES[0] - 0.5, LAYER_EDGES[0] + 0.5, km), h = smooth(LAYER_EDGES[1] - 0.5, LAYER_EDGES[1] + 0.5, km);
    return smooth(...THICK, Math.log(Math.max(0.1, (bands[0] + (bands[1] - bands[0]) * m) * (1 - h) + bands[2] * h)));
  }
  /** 고도 강조 가중치: 고른 높이에서 1, 벗어나면 0.12 까지 흐려진다 */
  const focusWeight = (km, focus) => focus < 0 ? 1 : 1 - 0.88 * clamp((Math.abs(km - focus) - FOCUS_HALF) / 0.6, 0, 1);
  /** 입자 이류. 약한 바람도 보이게 속도 차를 줄인다(색은 실제 풍속) */
  function advect(lon, lat, u, v, dt, wind) {
    const sp = Math.hypot(u, v), k = wind.k * dt * Math.min(2.2, (wind.lim[1] / Math.max(1, sp)) ** 0.45);
    return [lon + u * k / COS_MID, lat + v * k, sp];
  }
  const speedClass = (sp, lim) => sp < lim[0] ? 0 : sp < lim[1] ? 1 : sp < lim[2] ? 2 : 3;
  function speedLegend(lim) { return [`${lim[0]} 미만`, `${lim[0]}~${lim[1]}`, `${lim[1]}~${lim[2]}`, `${lim[2]} 이상 m/s`]; }
  const runEpoch = r => Date.UTC(+r.slice(0, 4), +r.slice(4, 6) - 1, +r.slice(6, 8), +r.slice(8, 10));
  function kst(ms) {
    const d = new Date(ms + 9 * 3600e3), p = n => String(n).padStart(2, '0');
    return `${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}(${'일월화수목금토'[d.getUTCDay()]}) ${p(d.getUTCHours())}시`;
  }
  const stepsOf = meta => Object.keys(meta.steps).map(Number).sort((a, b) => a - b);
  function nearestStep(meta, validMs) {
    const base = runEpoch(meta.run);
    return stepsOf(meta).reduce((best, s) => Math.abs(base + s * 3600e3 - validMs) < Math.abs(base + best * 3600e3 - validMs) ? s : best);
  }
  /** 목록·런 정보는 형식이 맞을 때만 쓴다 (경로에 그대로 들어가므로) */
  function checkIndex(ix) {
    const out = {};
    for (const m of MODELS) out[m] = ((ix && ix.version === 2 && ix.models && ix.models[m]) || []).filter(r => /^\d{10}$/.test(r));
    return out;
  }
  function checkMeta(meta, model, run) {
    if (!meta || meta.version !== 2 || meta.model !== model || meta.run !== run || !Array.isArray(meta.planes)) throw new Error('층별 자료 형식 오류');
    for (const [s, f] of Object.entries(meta.steps)) if (!/^\d+$/.test(s) || !/^f\d{3}_[0-9a-f]{12}\.u8\.gz$/.test(f.file)) throw new Error('층별 자료 경로 오류');
    return meta;
  }

  // ── 상태 ──
  const S = {mounted: false, active: false, el: {}, runs: null, metas: new Map(), cache: new Map(), model: 'BLEND', run: null, meta: null, step: 0,
    frame: null, wind: 0, contour: false, showAdv: false, palette: 'layer', region: 'near', height: 1, midKm: VIEWS.default[3], focus: -1,
    secAxis: 'lat', lat: 37.5, lon: 127.5, yaw: VIEWS.default[1], pitch: VIEWS.default[2], dist: 14.2, dirty: true, raf: 0, last: 0, acc: 0, particles: [],
    pointers: new Map(), pinch: 0, token: 0, play: 0, latTimer: 0, gl: null, u: {}, dem: null, coast: null, geo: null};
  const $ = id => host.document.getElementById(id);
  const tall = () => REGIONS[S.region].tall[S.height], regionBox = () => REGIONS[S.region].box || S.geo;
  const clipBox = (a, b) => ({lon0: Math.max(a.lon0, b.lon0), lon1: Math.min(a.lon1, b.lon1), lat0: Math.min(a.lat0, b.lat0), lat1: Math.max(a.lat1, b.lat1)});
  const viewBox = () => S.frame ? clipBox(S.frame.geo, regionBox()) : regionBox();       // 실제로 그리는 영역: 자료 영역 ∩ 보는 범위
  const geoOf = m => ({lon0: m.lon0, lon1: m.lon1, lat0: m.lat0, lat1: m.lat1});
  const within = (g, lo, la) => [(lo - g.lon0) / (g.lon1 - g.lon0), (g.lat0 - la) / (g.lat0 - g.lat1)];       // 자료 영역 안의 위치 0~1
  const lon = fx => S.geo.lon0 + fx * (S.geo.lon1 - S.geo.lon0), lat = fy => S.geo.lat0 - fy * (S.geo.lat0 - S.geo.lat1);
  const fx = lo => (lo - S.geo.lon0) / (S.geo.lon1 - S.geo.lon0), fy = la => (S.geo.lat0 - la) / (S.geo.lat0 - S.geo.lat1);
  const elev = (lo, la) => Math.max(0, sample(S.dem.elev, S.dem.nx, S.dem.ny, fx(lo), fy(la))) / 1000;     // km

  // ── 자료 ──
  async function getJSON(url) { const r = await host.fetch(url); if (!r.ok) throw Object.assign(new Error(`자료 수신 실패 (${r.status})`), {status: r.status}); return r.json(); }
  async function getMeta(model, run) {
    const key = model + run;
    if (!S.metas.has(key)) S.metas.set(key, checkMeta(await getJSON(`column/${model.toLowerCase()}_${run}/index.json`), model, run));
    return S.metas.get(key);
  }
  async function readBytes(url) {
    const r = await host.fetch(url); if (!r.ok) throw new Error(`자료 수신 실패 (${r.status})`);
    const raw = new Uint8Array(await r.arrayBuffer());
    if (raw[0] !== 31 || raw[1] !== 139) return raw;
    if (typeof host.DecompressionStream === 'undefined') throw new Error('최신 브라우저에서 열어주세요');
    return new Uint8Array(await new Response(new Blob([raw]).stream().pipeThrough(new host.DecompressionStream('gzip'))).arrayBuffer());
  }
  function getFrame(model, meta, step) {
    const key = `${model}${meta.run}/${step}`;
    if (S.cache.has(key)) { const v = S.cache.get(key); S.cache.delete(key); S.cache.set(key, v); return v; }
    const task = readBytes(`column/${model.toLowerCase()}_${meta.run}/${meta.steps[step].file}`).then(bytes => {
      const g = geoOf(meta), fields = decodeFrame(meta.planes, bytes), winds = {};
      const v = buildVolume(meta.planes, fields, (x, y) => elev(g.lon0 + x * (g.lon1 - g.lon0), g.lat0 - y * (g.lat0 - g.lat1)), TOP_OF[meta.model]);
      for (const w of WINDS) { const u = fields.get('u' + w.level), q = fields.get('v' + w.level); if (u && q && !u.every(Number.isNaN)) winds[w.level] = [u, q]; }
      const ghLv = levelsOf(meta.planes, 'gh'), ghFields = ghLv.map(l => fields.get('gh' + l));
      const avg = a => { let s = 0, c = 0; for (let i = 0; i < a.length; i++) if (Number.isFinite(a[i])) { s += a[i]; c++; } return c ? s / c / 1000 : NaN; };
      const gh = Object.fromEntries(ghLv.map((l, i) => [l, ghFields[i]]));
      return Object.assign(v, {model, geo: g, run: meta.run, step, valid: runEpoch(meta.run) + step * 3600e3, winds, sfcWind: meta.sfc_wind, blend: meta.blend || null,
        ghLv, ghFields, gh, contours: new Map(),
        windKm: Object.fromEntries(ghLv.map((l, i) => [l, avg(ghFields[i])]))});
    });
    task.catch(() => S.cache.delete(key));
    S.cache.set(key, task);
    while (S.cache.size > 10) S.cache.delete(S.cache.keys().next().value);
    return task;
  }

  // ── 화면 뼈대 ──
  function buildUI() {
    const seg = (id, label, items) => `<div class="w3d-grp"><span class="w3d-lab">${label}</span><div class="w3d-seg" id="${id}" role="group" aria-label="${label}">${items}</div></div>`;
    S.root.innerHTML = `<div class="w3d-head"><h2>3D 기상장 <span class="w3d-beta">α</span></h2>
        <p class="w3d-sub">기압면별 자료로 구름의 높이와 두께를 그립니다. 한 손가락으로 돌리고 두 손가락(또는 휠)으로 확대하세요.</p></div>
      <div class="w3d-controls">${seg('w3bModels', '모델', MODELS.map(m => `<button type="button" data-model="${m}">${LABEL[m]}</button>`).join(''))}
        <div class="w3d-grp"><label class="w3d-lab" for="w3bRun">발표</label><select id="w3bRun"></select></div>
        <div class="w3d-grp w3d-time w3b-time"><button type="button" id="w3bPrev" aria-label="이전 시각">◀</button><input type="range" id="w3bStep" min="0" max="0" value="0" aria-label="예보 시각"><button type="button" id="w3bNext" aria-label="다음 시각">▶</button>
          <button type="button" id="w3bPlay" class="w3d-play" aria-pressed="false">재생</button><output class="w3d-timelab" id="w3bTime"></output></div></div>
      <div class="w3d-stage" id="w3bStage" tabindex="0" aria-label="3D 구름과 바람. 방향키로 돌리고 더하기, 빼기 키로 확대합니다.">
        <canvas class="w3d-gl" id="w3bGL"></canvas><canvas class="w3d-hud" id="w3bWindCanvas" aria-hidden="true"></canvas><div class="w3b-cities" id="w3bCities" aria-hidden="true"></div>
        <div class="w3b-tag" id="w3bTag"></div><div class="w3d-status" id="w3bStatus" role="status"></div></div>
      <div class="w3d-controls">${seg('w3bWinds', '유선(hPa)', WINDS.map((w, i) => `<button type="button" data-wind="${i}">${w.name}</button>`).join('') + '<button type="button" data-wind="-1">끔</button>')}
        <button type="button" id="w3bContour" class="w3b-toggle" aria-pressed="false" title="선택한 기압면의 지위고도 등고선을 3D에 표시">등고선</button>
        ${seg('w3bViews', '시점', Object.entries(VIEWS).map(([k, v]) => `<button type="button" data-view="${k}">${v[0]}</button>`).join(''))}
        <button type="button" id="w3bAdvBtn" class="w3b-toggle" aria-expanded="false" aria-controls="w3bAdv">세부 설정 ▾</button></div>
      <div class="w3d-controls w3b-adv" id="w3bAdv" hidden>${seg('w3bRegions', '범위', Object.entries(REGIONS).map(([k, v]) => `<button type="button" data-region="${k}">${v.name}</button>`).join(''))}
        ${seg('w3bHeights', '높이', HEIGHTS.map((n, i) => `<button type="button" data-height="${i}">${n}</button>`).join(''))}
        ${seg('w3bPalettes', '구름 색', Object.entries(PALETTES).map(([k, v]) => `<button type="button" data-palette="${k}">${v.name}</button>`).join(''))}
        <div class="w3d-grp w3b-focus"><label class="w3d-lab" for="w3bFocus">고도 강조</label><input type="range" id="w3bFocus" min="0" max="12" step="0.5" value="0"><output id="w3bFocusOut">끔</output></div></div>
      <div class="w3b-legends"><div class="w3b-scale" id="w3bScale"></div><div class="w3b-key" id="w3bKey"></div></div>
      <p class="w3b-note" id="w3bNote"></p>
      <div class="w3b-sechead"><h3 class="w3b-h3" id="w3bSecTitle"></h3>
        <div class="w3d-seg" id="w3bSecAxis" role="group" aria-label="단면 방향"><button type="button" data-secaxis="lat" class="on" aria-pressed="true">동서(위도)</button><button type="button" data-secaxis="lon" aria-pressed="false">남북(경도)</button></div>
        <span class="w3b-zero-key"><i aria-hidden="true"></i>0℃ 등온선(눈·비 경계)</span></div>
      <input type="range" class="w3b-lat" id="w3bLat" min="32" max="43" step="0.25" value="${S.lat}" aria-label="단면 위치">
      <div class="w3b-secs">${MODELS.map(m => `<figure><figcaption>${LABEL[m]} <span id="w3bSecT${m}"></span></figcaption><canvas id="w3bSec${m}" role="img" aria-label="${m} 연직 단면"></canvas></figure>`).join('')}</div>
      <p class="w3b-note">점선은 자료가 있는 기압면, 하늘색 점선은 0℃ 등온선(눈·비 경계)입니다. 3D 화면의 높이는 수평보다 약 <span id="w3bTimes"></span>배 과장했습니다. 세 모델은 같은 범위와 배율로 그립니다. 출처: 기상청(API허브 KIM 국지), 국가기상위성센터(천리안 2A호, 보정 학습), NOAA/NCEP(GFS 0.25°).</p>`;
    const on = (sel, fn) => S.root.querySelectorAll(sel).forEach(b => { b.onclick = () => fn(b); });
    on('[data-model]', b => selectModel(b.dataset.model));
    on('[data-wind]', b => { S.wind = +b.dataset.wind; resetWind(); syncUI(); request(); });
    $('w3bContour').onclick = () => { S.contour = !S.contour; syncUI(); request(); };
    $('w3bAdvBtn').onclick = () => { S.showAdv = !S.showAdv; syncUI(); };
    $('w3bFocus').oninput = e => { const v = +e.target.value; S.focus = v || -1; $('w3bFocusOut').textContent = v ? `${v.toFixed(1)}km` : '끔'; drawSections(); request(); };
    on('[data-palette]', b => { S.palette = b.dataset.palette; syncUI(); if (S.frame) drawSections(); request(); });
    on('[data-region]', b => { if (S.region === b.dataset.region) return; S.region = b.dataset.region; aim(); resetWind(); syncUI(); if (S.frame) drawSections(); request(); });
    on('[data-view]', b => { [, S.yaw, S.pitch, S.midKm] = VIEWS[b.dataset.view]; if (S.target) S.target[1] = S.midKm * tall(); request(); });
    on('[data-height]', b => { S.height = +b.dataset.height; if (S.target) S.target[1] = S.midKm * tall(); resetWind(); syncUI(); request(); });
    on('[data-secaxis]', b => { if (S.secAxis === b.dataset.secaxis) return; S.secAxis = b.dataset.secaxis; syncSectionSlider(); syncUI(); if (S.dem) paintGround(); if (S.frame) drawSections(); request(); });
    $('w3bRun').onchange = e => selectModel(S.model, e.target.value);
    $('w3bStep').oninput = e => goStep(+e.target.value);
    $('w3bPrev').onclick = () => goStep(stepIndex() - 1); $('w3bNext').onclick = () => goStep(stepIndex() + 1);
    $('w3bPlay').onclick = () => S.play ? stopPlay() : startPlay();
    $('w3bLat').oninput = e => {
      if (S.secAxis === 'lat') S.lat = +e.target.value; else S.lon = +e.target.value;
      host.clearTimeout(S.latTimer); S.latTimer = host.setTimeout(() => { S.latTimer = 0; paintGround(); request(); }, 2000); paintGround(); drawSections(); request();
    };
    $('w3bCities').innerHTML = CITIES.map(c => `<span>${c[0]}</span>`).join('');
    bindPointer();
  }
  function setStatus(text, err) { const e = $('w3bStatus'); e.textContent = text; e.hidden = !text; e.classList.toggle('err', !!err); }
  /** 위성보정은 국지 예보가 끝난 뒤로 GFS 만 쓴다 */
  const withLocal = f => !!f.blend && Array.isArray(f.blend.both) && f.blend.both.includes(f.step);
  const nameOf = f => f.model === 'BLEND' && !withLocal(f) ? 'GFS 위성보정(국지 예보 없음)' : LABEL[f.model];
  function noteOf(f) {
    if (f.model === 'BLEND') {
      const h = new Date(f.valid + 9 * 3600e3).getUTCHours();
      return (withLocal(f) ? '구름의 높이와 모양은 KIM 국지(중·하층)와 GFS에서 가져오고, 전체 두께는 천리안 2A호 위성에 맞춰 보정했습니다.'
        : 'KIM 국지 예보는 48시간까지라, 이 시각은 GFS만 위성에 맞춰 보정했습니다.')
        + ' 두 모델에 모두 없는 구름은 나타나지 않습니다.' + (h < 9 || h > 16 ? ' 밤에는 낮 자료로 배운 보정을 그대로 써서, 두께를 위성으로 확인하지 못했습니다.' : '')
        + (f.step > 75 ? ' 75시간 이후 예보는 보정 효과를 확인하지 않았습니다.' : '');
    }
    return f.model === 'KIML' ? 'KIM 국지가 계산한 층별 구름물과 구름얼음, 눈을 그대로 그렸습니다. 상층운(약 6.5km 위)은 위성과 비교해 절반쯤 빠져 있어 표시하지 않습니다. 비어 보여도 상층운이 있을 수 있습니다. 남한 주변만 약 2km 간격으로 평균한 자료입니다.'
      : 'GFS가 계산한 층별 구름물과 구름얼음을 그대로 그렸습니다. 진할수록 물이 많은 두꺼운 구름입니다.';
  }
  function syncUI() {
    const f = S.frame, w = WINDS[S.wind];
    S.root.querySelectorAll('[data-model]').forEach(b => { b.classList.toggle('on', b.dataset.model === S.model); b.setAttribute('aria-pressed', b.dataset.model === S.model); b.disabled = !S.runs || !S.runs[b.dataset.model].length; });
    S.root.querySelectorAll('[data-wind]').forEach(b => {
      const i = +b.dataset.wind; b.classList.toggle('on', i === S.wind); b.setAttribute('aria-pressed', i === S.wind);
      b.disabled = i >= 0 && !!f && !f.winds[WINDS[i].level];
    });
    const canContour = !!(w && w.level && f && f.gh && f.gh[w.level]);
    const cb = $('w3bContour');
    if (cb) { cb.disabled = !canContour; cb.classList.toggle('on', S.contour && canContour); cb.setAttribute('aria-pressed', String(S.contour && canContour)); }
    const ab = $('w3bAdvBtn'), ap = $('w3bAdv');
    if (ab && ap) { ab.classList.toggle('on', S.showAdv); ab.setAttribute('aria-expanded', String(S.showAdv)); ab.textContent = S.showAdv ? '세부 설정 ▴' : '세부 설정 ▾'; ap.hidden = !S.showAdv; }
    S.root.querySelectorAll('[data-secaxis]').forEach(b => { const on = b.dataset.secaxis === S.secAxis; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); });
    S.root.querySelectorAll('[data-region]').forEach(b => { const on = b.dataset.region === S.region; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });
    S.root.querySelectorAll('[data-height]').forEach(b => { const on = +b.dataset.height === S.height; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });
    $('w3bTimes').textContent = Math.round(tall() * 111);
    S.root.querySelectorAll('[data-palette]').forEach(b => { const on = b.dataset.palette === S.palette; b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); });
    const pct = km => (km / TOP_KM * 100).toFixed(1), stops = PALETTES[S.palette].stops, [e1, e2] = LAYER_EDGES;
    $('w3bScale').innerHTML = stops ? `<span>0km</span><i style="background:linear-gradient(90deg,${stops.map(([km, c]) => `rgb(${c}) ${pct(km)}%`)})">${
      [['하층', 0, e1], ['중층', e1, e2], ['상층', e2, TOP_KM]].map(([n, a, b]) => `<b style="left:${pct(a)}%;width:${pct(b - a)}%">${n}</b>`).join('')}</i><span>12km</span>`
      : `<span>얇음</span><i style="background:linear-gradient(90deg,#fff,rgb(${[1, 1, 1].map(() => Math.round(255 * thickShade()))}))"></i><span>두꺼움</span>`;
    if (!f) return;
    const hasWind = w && f.winds[w.level], alt = !w || !hasWind ? '' : w.level ? ` · ${w.level}hPa 바람(약 ${f.windKm[w.level].toFixed(1)}km)${S.contour && canContour ? ' + 등고선' : ''}` : ` · 지상 ${f.sfcWind} 바람`;
    $('w3bTag').textContent = `${nameOf(f)}${alt}`;
    $('w3bKey').innerHTML = hasWind ? '<b>바람</b>' + speedLegend(w.lim).map((t, i) => `<span><i style="background:rgb(${WIND_COLORS[i]})"></i>${t}</span>`).join('') : '';
    $('w3bNote').textContent = noteOf(f) + (f.missing > 0.001 ? ` 결측 ${(f.missing * 100).toFixed(1)}%는 비워 두었습니다.` : '');
  }

  // ── 선택과 시각 이동 ──
  const steps = () => S.meta ? stepsOf(S.meta) : [], stepIndex = () => steps().indexOf(S.step);
  async function selectModel(model, run) {
    const list = S.runs[model]; if (!list.length) return;
    const keep = S.frame ? S.frame.valid : Date.now(); stopPlay();
    try {
      S.meta = await getMeta(model, run && list.includes(run) ? run : list[0]);
    } catch (e) { setStatus(e.message, true); return; }
    S.model = model; S.run = S.meta.run;
    $('w3bRun').innerHTML = list.map(r => `<option value="${r}"${r === S.run ? ' selected' : ''}>${r.slice(4, 6)}-${r.slice(6, 8)} ${r.slice(8)}UTC</option>`).join('');
    $('w3bStep').max = steps().length - 1;
    await showStep(nearestStep(S.meta, keep));
  }
  function syncSectionSlider() {
    const g = regionBox(), el = $('w3bLat'); if (!el || !g) return;
    if (S.secAxis === 'lat') {
      el.min = Math.max(32, g.lat1); el.max = Math.min(43, g.lat0);
      S.lat = clamp(S.lat, +el.min, +el.max); el.value = S.lat;
    } else {
      el.min = Math.max(122, g.lon0); el.max = Math.min(133, g.lon1);
      S.lon = clamp(S.lon, +el.min, +el.max); el.value = S.lon;
    }
  }
  /** 보는 범위에 맞춰 화면 중심과 거리를 정한다. 모델을 바꿀 때는 부르지 않아 돌리고 확대한 시점이 그대로 남는다 */
  function aim() {
    const g = regionBox(), [a, b] = [fx(g.lon0) * S.W, fx(g.lon1) * S.W], [c, d] = [fy(g.lat0) * S.H, fy(g.lat1) * S.H];
    S.target = [(a + b) / 2, S.midKm * tall(), (c + d) / 2]; S.dist = 14.2 * Math.max(0.52, (b - a) / S.W, (d - c) / S.H);
    syncSectionSlider(); paintGround();
  }
  function goStep(i) { const list = steps(); if (list.length) return showStep(list[clamp(i, 0, list.length - 1)]); }
  async function showStep(step) {
    const token = ++S.token, meta = S.meta; S.step = step;
    $('w3bStep').value = stepIndex(); $('w3bTime').textContent = `${kst(runEpoch(meta.run) + step * 3600e3)} (+${step}h)`;
    if (!S.frame) setStatus('층별 자료를 불러오는 중…');
    try {
      const f = await getFrame(S.model, meta, step); if (token !== S.token) return;
      const moved = !S.frame || S.frame.geo.lon0 !== f.geo.lon0; S.frame = f; if (moved) paintGround(); setStatus(''); upload(); resetWind(); syncUI(); drawSections(); request();
      const next = steps()[stepIndex() + 1]; if (next !== undefined) getFrame(S.model, meta, next).catch(() => {});
    } catch (e) { if (token === S.token) { stopPlay(); setStatus(e.message, true); } }
  }
  function startPlay() {
    const tick = async () => { const list = steps(), i = stepIndex(); await goStep(i + 1 >= list.length ? 0 : i + 1); if (S.play) S.play = host.setTimeout(tick, 900); };
    S.play = host.setTimeout(tick, 50); $('w3bPlay').textContent = '정지'; $('w3bPlay').setAttribute('aria-pressed', 'true');
  }
  function stopPlay() { host.clearTimeout(S.play); S.play = 0; const b = $('w3bPlay'); if (b) { b.textContent = '재생'; b.setAttribute('aria-pressed', 'false'); } }

  // ── 지면 그림 (지형 음영 + 해안선 + 단면 위치) ──
  function paintGround() {
    const w = 720, h = 624, c = S.ground || (S.ground = Object.assign(host.document.createElement('canvas'), {width: w, height: h})), x = c.getContext('2d');
    if (!S.groundBase) {
      const im = x.createImageData(w, h);
      for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) {
        const lo = lon(i / w), la = lat(j / h), m = elev(lo, la) * 1000, k = (j * w + i) * 4;
        const shade = m > 1 ? clamp(1 + (elev(lo - 0.06, la + 0.06) - elev(lo + 0.06, la - 0.06)) * 1.8, 0.55, 1.5) : 1, col = m > 1 ? [92 + m * 0.035, 112 + m * 0.012, 78 + m * 0.03] : [24, 58, 78];
        for (let q = 0; q < 3; q++) im.data[k + q] = col[q] * shade;
        im.data[k + 3] = 255;
      }
      S.groundBase = im;
    }
    x.putImageData(S.groundBase, 0, 0); x.strokeStyle = '#0b1216'; x.lineWidth = 2;
    for (const f of S.coast.features) for (const line of f.geometry.type === 'LineString' ? [f.geometry.coordinates] : f.geometry.coordinates) {
      x.beginPath(); line.forEach(([lo, la], i) => x[i ? 'lineTo' : 'moveTo'](fx(lo) * w, fy(la) * h)); x.stroke();
    }
    const g = viewBox(); if (g.lon0 > S.geo.lon0) {             // 구름을 그리는 범위
      x.strokeStyle = 'rgba(255,255,255,.75)'; x.lineWidth = 1.6; x.setLineDash([3, 5]);
      x.strokeRect(fx(g.lon0) * w, fy(g.lat0) * h, (fx(g.lon1) - fx(g.lon0)) * w, (fy(g.lat1) - fy(g.lat0)) * h); x.lineWidth = 2;
    }
    // 단면을 자르는 위도/경도선. 늘 보이면 경계선으로 읽혀서 옮기는 동안만 보인다
    if (S.latTimer) {
      x.strokeStyle = '#fff'; x.setLineDash([10, 7]); x.beginPath();
      if (S.secAxis === 'lat') { x.moveTo(0, fy(S.lat) * h); x.lineTo(w, fy(S.lat) * h); }
      else { x.moveTo(fx(S.lon) * w, 0); x.lineTo(fx(S.lon) * w, h); }
      x.stroke();
    }
    x.setLineDash([]);
    if (S.gl) { const gl = S.gl; gl.activeTexture(gl.TEXTURE1); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, c); }
  }

  // ── WebGL2 볼륨 ──
  const VS = '#version 300 es\nvoid main(){vec2 p=vec2((gl_VertexID<<1)&2,gl_VertexID&2);gl_Position=vec4(p*2.-1.,0,1);}';
  const fragment = (w, h) => `#version 300 es
precision highp float; precision highp sampler3D;
uniform sampler3D V; uniform sampler2D G, E, T; uniform vec2 R; uniform vec3 O, X, Y, Z; uniform float M, F, D, L; uniform vec4 Q, N; uniform vec3 P[${TINT_N}]; out vec4 o;
#define B vec3(${w.toFixed(4)}, ${TOP_KM.toFixed(1)} * L, ${h.toFixed(4)})
float ground(vec2 p) { return texture(E, p / B.xz).r * L; }
vec2 area(vec2 p) { return (p - Q.xy) * Q.zw; }           // 자료 영역 안의 위치
float ext(vec3 p) {
  vec2 a = area(p.xz); if (min(a.x, a.y) < 0. || max(a.x, a.y) > 1. || p.x < N.x || p.z < N.y || p.x > N.z || p.z > N.w) return 0.;   // N: 그리는 범위
  float v = texture(V, vec3(a, p.y / B.y)).r; return v * v * 80.;
}
vec3 tint(float km) { float x = clamp(km / ${TOP_KM.toFixed(1)}, 0., 1.) * ${(TINT_N - 1).toFixed(1)}; int i = min(${TINT_N - 2}, int(x)); return mix(P[i], P[i + 1], x - float(i)); }
float thickness(vec3 t, float km) {
  float v = mix(mix(t.r, t.g, smoothstep(${LAYER_EDGES.map(e => `${(e - 0.5).toFixed(1)}, ${(e + 0.5).toFixed(1)}`)[0]}, km)), t.b, smoothstep(${LAYER_EDGES.map(e => `${(e - 0.5).toFixed(1)}, ${(e + 0.5).toFixed(1)}`)[1]}, km));
  return smoothstep(${THICK.map(v => v.toFixed(4)).join(', ')}, log(max(.1, v)));
}
float focus(float km) { return F < 0. ? 1. : 1. - .88 * clamp((abs(km - F) - ${FOCUS_HALF.toFixed(1)}) / .6, 0., 1.); }
void main() {
  vec2 q = (gl_FragCoord.xy * 2. - R) / R.y; vec3 r = normalize(X * q.x * .42 + Y * q.y * .42 + Z);
  vec3 a = (vec3(0) - O) / r, b = (B - O) / r, n = min(a, b), f = max(a, b);
  float t0 = max(max(n.x, n.y), max(n.z, 0.)), t1 = min(f.x, min(f.y, f.z));
  if (t0 >= t1) { o = vec4(0); return; }
  float s = (t1 - t0) / 120., t = t0 + s * fract(sin(dot(gl_FragCoord.xy, vec2(12.9898, 78.233))) * 43758.5453), A = 0.; vec3 C = vec3(0); bool hit = false;
  for (int i = 0; i < 120; i++) {
    vec3 p = O + r * t;
    if (p.y <= ground(p.xz)) {                       // 지면과 만난 곳을 좁힌다
      float l = t - s, h = t; for (int k = 0; k < 5; k++) { float c = (l + h) * .5; vec3 e = O + r * c; if (e.y <= ground(e.xz)) h = c; else l = c; }
      t = h; hit = true; break;
    }
    float km = p.y / L, v = ext(p) * focus(km);
    if (v > .03) {
      float al = 1. - exp(-v * .16 * s / L);
      float thick = thickness(texture(T, area(p.xz)).rgb * 60., km);
      vec3 c = tint(km) * mix(1., D, thick);
      c *= mix(1.12, .72, 1. - exp(-ext(p + vec3(-.06, .55 * L, -.05)) * .16)) * M;
      C += (1. - A) * al * c; A += (1. - A) * al; if (A > .985) break;
    }
    t += s; if (t > t1) break;
  }
  vec3 p = O + r * min(t, t1);
  if (!hit && A < .985 && r.y < 0. && (O + r * t1).y < .002) { hit = true; p = O + r * t1; }
  if (hit) { C += (1. - A) * texture(G, p.xz / B.xz).rgb; A = 1.; }
  o = vec4(C, A);
}`;
  function initGL() {
    const gl = $('w3bGL').getContext('webgl2', {alpha: true, premultipliedAlpha: true, antialias: false}); if (!gl) return false;
    const p = gl.createProgram();
    for (const [type, src] of [[gl.VERTEX_SHADER, VS], [gl.FRAGMENT_SHADER, fragment(S.W, S.H)]]) {
      const sh = gl.createShader(type); gl.shaderSource(sh, src); gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(sh) || 'shader');
      gl.attachShader(p, sh);
    }
    gl.linkProgram(p); if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p) || 'link');
    gl.useProgram(p); S.u = Object.fromEntries([...'VGETROXYZMFDPQLN'].map(k => [k, gl.getUniformLocation(p, k)]));
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    [gl.TEXTURE_3D, gl.TEXTURE_2D, gl.TEXTURE_2D, gl.TEXTURE_2D].forEach((t, i) => {
      gl.activeTexture(gl.TEXTURE0 + i); gl.bindTexture(t, gl.createTexture());
      for (const w of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T, gl.TEXTURE_WRAP_R]) if (t === gl.TEXTURE_3D || w !== gl.TEXTURE_WRAP_R) gl.texParameteri(t, w, gl.CLAMP_TO_EDGE);
      gl.texParameteri(t, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(t, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    });
    [...'VGET'].forEach((k, i) => gl.uniform1i(S.u[k], i));
    gl.activeTexture(gl.TEXTURE2); gl.texImage2D(gl.TEXTURE_2D, 0, gl.R16F, S.dem.nx, S.dem.ny, 0, gl.RED, gl.FLOAT, Float32Array.from(S.dem.elev, v => Math.max(0, v || 0) / 1000));
    S.gl = gl; return true;
  }
  function upload() {
    const gl = S.gl, f = S.frame; if (!gl || !f) return;
    gl.activeTexture(gl.TEXTURE0); gl.texImage3D(gl.TEXTURE_3D, 0, gl.R8, f.nx, f.ny, NZ, 0, gl.RED, gl.UNSIGNED_BYTE, f.vol);
    gl.activeTexture(gl.TEXTURE3); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGB8, f.nx, f.ny, 0, gl.RGB, gl.UNSIGNED_BYTE, Uint8Array.from(f.bands, v => Math.min(255, v / 60 * 255)));
  }
  function camera() {
    const st = $('w3bStage'), w = st.clientWidth, h = st.clientHeight, c = S.target || [S.W / 2, 0.5, S.H / 2], d = S.dist * (w < 600 ? 1.16 : 1);
    const O = [c[0] + d * Math.cos(S.pitch) * Math.sin(S.yaw), c[1] + d * Math.sin(S.pitch), c[2] + d * Math.cos(S.pitch) * Math.cos(S.yaw)];
    const norm = v => { const l = Math.hypot(...v); return v.map(q => q / l); }, cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
    const Z = norm(c.map((v, i) => v - O[i])), X = norm(cross(Z, [0, 1, 0]));
    S.cam = {w, h, O, X, Y: cross(X, Z), Z};
  }
  function project(px, py, pz) {
    const {w, h, O, X, Y, Z} = S.cam, a = px - O[0], b = py - O[1], c = pz - O[2], z = a * Z[0] + b * Z[1] + c * Z[2];
    if (z < 0.05) return null;
    const f = h / 0.84 / z; return [w / 2 + (a * X[0] + b * X[1] + c * X[2]) * f, h / 2 - (a * Y[0] + b * Y[1] + c * Y[2]) * f];
  }
  function drawScene() {
    camera(); const {w, h, O, X, Y, Z} = S.cam, gl = S.gl, c = $('w3bGL'), k = Math.min(host.devicePixelRatio || 1, 1.5) * (S.pointers.size ? 0.5 : 0.85);
    if (gl) {
      c.width = Math.max(1, w * k | 0); c.height = Math.max(1, h * k | 0); gl.viewport(0, 0, c.width, c.height); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT);
      gl.uniform2f(S.u.R, c.width, c.height); gl.uniform3fv(S.u.O, O); gl.uniform3fv(S.u.X, X); gl.uniform3fv(S.u.Y, Y); gl.uniform3fv(S.u.Z, Z); gl.uniform1f(S.u.M, S.particles.length ? 0.88 : 1); if (S.frame) { const g = S.frame.geo, x0 = fx(g.lon0) * S.W, z0 = fy(g.lat0) * S.H; gl.uniform4f(S.u.Q, x0, z0, 1 / (fx(g.lon1) * S.W - x0), 1 / (fy(g.lat1) * S.H - z0)); }
      { const g = viewBox(); gl.uniform4f(S.u.N, fx(g.lon0) * S.W, fy(g.lat0) * S.H, fx(g.lon1) * S.W, fy(g.lat1) * S.H); }
      gl.uniform1f(S.u.L, tall()); gl.uniform1f(S.u.F, S.focus); gl.uniform1f(S.u.D, thickShade());
      gl.uniform3fv(S.u.P, Array.from({length: TINT_N}, (_, i) => cloudColor(i * TOP_KM / (TINT_N - 1), S.palette)).flat().map(v => v / 255));
      if (S.frame) gl.drawArrays(gl.TRIANGLES, 0, 3);
    }
    const put = [];
    [...$('w3bCities').children].forEach((el, i) => {
      const [, lo, la] = CITIES[i], p = project(fx(lo) * S.W, elev(lo, la) * tall(), fy(la) * S.H), hide = !p || put.some(q => Math.abs(q[0] - p[0]) < 34 && Math.abs(q[1] - p[1]) < 19);
      el.style.visibility = hide ? 'hidden' : 'visible'; if (hide) return; put.push(p); el.style.left = p[0] + 'px'; el.style.top = p[1] + 'px';
    });
  }

  // ── 바람 유선 ──
  const windField = () => S.wind >= 0 && S.frame ? S.frame.winds[WINDS[S.wind].level] : null;
  function spawn(p) {
    const g = viewBox(); p.lo = g.lon0 + 0.1 + Math.random() * (g.lon1 - g.lon0 - 0.2); p.la = g.lat1 + 0.1 + Math.random() * (g.lat0 - g.lat1 - 0.2);
    p.age = 0; p.life = 3.5 + Math.random() * 3.5; p.trail = []; p.speed = 0;
  }
  function resetWind() {
    S.particles = []; if (!windField()) { request(); return; }
    const g = viewBox(), q = regionBox(), part = (g.lon1 - g.lon0) * (g.lat0 - g.lat1) / ((q.lon1 - q.lon0) * (q.lat0 - q.lat1));   // 자료가 일부뿐이면 유선도 그만큼만
    for (let i = ($('w3bStage').clientWidth < 700 ? 760 : 1500) * part | 0; i--;) { const p = {}; spawn(p); p.age = Math.random() * p.life; S.particles.push(p); }
    for (let i = 0; i < 70; i++) stepWind();
    request();
  }
  function stepWind() {
    const f = windField(), w = WINDS[S.wind]; if (!f) return;
    const km = w.level ? S.frame.windKm[w.level] : 0, g = viewBox(), slow = S.region === 'near' ? 0.6 : 1;   // 가까이 볼 때 화면 속도를 맞춘다
    for (const p of S.particles) {
      p.age += STEP;
      const at = within(S.frame.geo, p.lo, p.la), ground = elev(p.lo, p.la), u = sample(f[0], f[0].nx, f[0].ny, ...at), v = sample(f[1], f[1].nx, f[1].ny, ...at);
      if (p.age > p.life || p.lo < g.lon0 || p.lo > g.lon1 || p.la < g.lat1 || p.la > g.lat0 || (w.level && ground > km) || !Number.isFinite(u + v)) { spawn(p); continue; }
      [p.lo, p.la, p.speed] = advect(p.lo, p.la, u, v, STEP * slow, w);
      p.trail.push(fx(p.lo) * S.W, (w.level ? km : elev(p.lo, p.la) + 0.12) * tall(), fy(p.la) * S.H);
      if (p.trail.length > TRAIL * 3) p.trail.splice(0, 3);
    }
  }
  /** 850·500·300hPa 높이: 자료 영역의 뒤쪽 테두리를 그 높이에 가는 선으로 긋고, 왼쪽 모서리 기둥에 이름을 단다 */
  function drawMarks(x) {
    if (!S.frame || S.pitch > 1.2) return;          // 위에서 볼 때는 높이가 보이지 않는다
    const g = viewBox(), {w, O, Z} = S.cam, high = S.frame.windKm[MARKS[2]], box = [[g.lon0, g.lat0], [g.lon1, g.lat0], [g.lon1, g.lat1], [g.lon0, g.lat1]].map(([lo, la]) => [fx(lo) * S.W, fy(la) * S.H]);
    const depth = (a, b) => (a - O[0]) * Z[0] + (b - O[2]) * Z[2], mid = depth((box[0][0] + box[2][0]) / 2, (box[0][1] + box[2][1]) / 2);
    const far = [0, 1, 2, 3].filter(i => { const a = box[i], b = box[(i + 1) % 4]; return depth((a[0] + b[0]) / 2, (a[1] + b[1]) / 2) > mid + 0.05; });
    const at = (c, km) => project(c[0], km * tall(), c[1]), foot = i => at(box[i], 0), fits = q => q && q[0] > 6 && q[0] < w - 70;
    const ends = [...new Set(far.flatMap(i => [i, (i + 1) % 4]))].filter(i => fits(foot(i)) && fits(at(box[i], high))).sort((a, b) => foot(a)[0] - foot(b)[0]);
    const top = ends.length && at(box[ends[0]], high + 1); if (!top || foot(ends[0])[1] - top[1] < 28) return;
    const line = (a, b) => { if (a && b) { x.beginPath(); x.moveTo(...a); x.lineTo(...b); x.stroke(); } }, pole = box[ends[0]];
    x.lineWidth = 1; x.strokeStyle = 'rgba(255,255,255,.8)'; line(foot(ends[0]), top);
    x.font = '700 12px system-ui, sans-serif'; x.textBaseline = 'middle'; x.textAlign = 'left'; x.lineJoin = 'round';
    for (const l of MARKS) {
      const km = S.frame.windKm[l], q = at(pole, km); if (!q || q[1] < 34) continue;           // 위쪽 제목과 겹치면 뺀다
      x.strokeStyle = 'rgba(255,255,255,.4)'; x.lineWidth = 1; x.setLineDash([2, 4]); for (const i of far) line(at(box[i], km), at(box[(i + 1) % 4], km)); x.setLineDash([]);
      x.strokeStyle = '#fff'; x.lineWidth = 2; line([q[0] - 4, q[1]], [q[0] + 4, q[1]]);
      const text = w < 600 ? `${l}hPa` : `${l}hPa ${km.toFixed(1)}km`; x.strokeStyle = 'rgba(8,20,32,.75)'; x.lineWidth = 3; x.strokeText(text, q[0] + 8, q[1]); x.fillStyle = '#fff'; x.fillText(text, q[0] + 8, q[1]);
    }
  }
  /** 선택한 기압면의 지위고도 등고선을 3D 공간 해당 높이에 투영해 그린다 */
  function drawContours(x) {
    if (!S.contour || !S.frame || S.wind < 0) return;
    const w = WINDS[S.wind], lv = w && w.level, f = S.frame;
    if (!lv || !f.gh || !f.gh[lv]) return;
    const km = f.windKm[lv]; if (!Number.isFinite(km)) return;
    let list = f.contours.get(lv);
    if (!list) {
      const g = f.gh[lv];
      list = extractContours(g, g.nx, g.ny, CONTOUR_STEP[lv] || 60);
      f.contours.set(lv, list);
    }
    const fg = f.geo, vb = viewBox(), y3 = km * tall(), placed = [];
    const toLon = u => fg.lon0 + u * (fg.lon1 - fg.lon0), toLat = v => fg.lat0 - v * (fg.lat0 - fg.lat1);
    const inView = (lo, la) => lo >= vb.lon0 && lo <= vb.lon1 && la >= vb.lat1 && la <= vb.lat0;
    x.save(); x.lineCap = x.lineJoin = 'round';
    x.strokeStyle = 'rgba(255,224,130,.85)'; x.lineWidth = 1.5;
    x.beginPath();
    const labels = [];
    for (const item of list) {
      let midPt = null;
      for (const [u0, v0, u1, v1] of item.segs) {
        const lo0 = toLon(u0), la0 = toLat(v0), lo1 = toLon(u1), la1 = toLat(v1);
        if (!inView(lo0, la0) || !inView(lo1, la1)) continue;
        const p0 = project(fx(lo0) * S.W, y3, fy(la0) * S.H), p1 = project(fx(lo1) * S.W, y3, fy(la1) * S.H);
        if (!p0 || !p1) continue;
        x.moveTo(p0[0], p0[1]); x.lineTo(p1[0], p1[1]);
        if (!midPt && inView((lo0 + lo1) / 2, (la0 + la1) / 2)) midPt = [(p0[0] + p1[0]) / 2, (p0[1] + p1[1]) / 2];
      }
      if (midPt) labels.push([item.val, midPt[0], midPt[1]]);
    }
    x.stroke();
    x.font = '700 11px system-ui, sans-serif'; x.textAlign = 'center'; x.textBaseline = 'middle';
    for (const [val, px, py] of labels) {
      if (placed.some(q => Math.abs(q[0] - px) < 42 && Math.abs(q[1] - py) < 18)) continue;
      placed.push([px, py]);
      x.strokeStyle = 'rgba(8,20,32,.8)'; x.lineWidth = 3; x.strokeText(String(val), px, py);
      x.fillStyle = '#fde68a'; x.fillText(String(val), px, py);
    }
    x.restore();
  }
  function drawWind() {
    const c = $('w3bWindCanvas'), r = Math.min(host.devicePixelRatio || 1, 2), {w, h} = S.cam;
    if (c.width !== (w * r | 0) || c.height !== (h * r | 0)) { c.width = w * r | 0; c.height = h * r | 0; }
    const x = c.getContext('2d'); x.setTransform(r, 0, 0, r, 0, 0); x.clearRect(0, 0, w, h); if (!S.particles.length) { drawContours(x); drawMarks(x); return; }
    x.lineCap = x.lineJoin = 'round'; const groups = [[], [], [], []], lim = WINDS[S.wind].lim;
    for (const p of S.particles) {
      const n = p.trail.length / 3; if (n < 7) continue; const q = [];
      for (let i = 0; i < n; i = i < n - 1 && i + 3 > n - 1 ? n - 1 : i + 3) { const s = project(p.trail[i * 3], p.trail[i * 3 + 1], p.trail[i * 3 + 2]); if (s) q.push(s); }
      if (q.length < 3) continue; q.fade = Math.min(1, (p.life - p.age) * 2.5); groups[speedClass(p.speed, lim)].push(q);
    }
    const stroke = (list, part, style, width) => {
      x.strokeStyle = style; x.lineWidth = width; x.beginPath();
      for (const q of list) {
        if (q.fade < (5 - part) / 5) continue; const n = q.length - 1, a = part * n / 5 | 0, z = (part + 1) * n / 5 | 0; if (z <= a) continue;
        x.moveTo(...q[a]); for (let i = a + 1; i <= z; i++) x.lineTo(...q[i]);
      }
      x.stroke();
    };
    groups.forEach(list => { for (let s = 1; s < 5; s++) stroke(list, s, `rgba(12,28,44,${s * 0.07})`, 1.9 + s * 0.25); });
    groups.forEach((list, b) => { for (let s = 0; s < 5; s++) stroke(list, s, `rgba(${WIND_COLORS[b]},${0.1 + s * 0.21})`, 0.7 + s * 0.17 + b * 0.12); });
    drawContours(x);
    drawMarks(x);                                   // 유선에 가리지 않게 맨 위에
  }

  // ── 그리기 루프: 유선이 켜져 있을 때만 계속 돈다 ──
  // 기기의 '애니메이션 줄이기' 설정은 따르지 않는다(회사 PC 는 꺼져 있는 경우가 많아 유선이 멈춰 보였다, 2026-12-23). 멈추려면 유선 '끔'
  function request() { S.dirty = true; if (!S.raf && S.active && !host.document.hidden) { S.last = 0; S.raf = host.requestAnimationFrame(loop); } }
  function stopLoop() { if (S.raf) host.cancelAnimationFrame(S.raf); S.raf = 0; }
  function loop(now) {
    S.raf = 0; if (!S.active || host.document.hidden) return;
    const moving = S.particles.length > 0;
    if (moving && S.last) { S.acc = Math.min(0.1, S.acc + (now - S.last) / 1000); while (S.acc >= STEP) { stepWind(); S.acc -= STEP; } }
    S.last = now;
    if (S.dirty) { S.dirty = false; drawScene(); }
    drawWind();
    if (moving || S.dirty) S.raf = host.requestAnimationFrame(loop);
  }

  // ── 단면 ──
  async function drawSections() {
    const token = S.token, valid = S.frame.valid;
    $('w3bSecTitle').textContent = S.secAxis === 'lat'
      ? `북위 ${S.lat.toFixed(2).replace(/0$/, '')}도 동서 연직 단면`
      : `동경 ${S.lon.toFixed(2).replace(/0$/, '')}도 남북 연직 단면`;
    for (const m of MODELS) {
      let f = null, text = '이 모델의 층별 자료가 없습니다';
      if (S.frame.model === m) f = S.frame;
      else if (S.runs[m].length) {
        try {
          const meta = await getMeta(m, S.runs[m][0]), step = nearestStep(meta, valid);
          if (runEpoch(meta.run) + step * 3600e3 === valid) f = await getFrame(m, meta, step); else text = '같은 시각의 예보가 없습니다';
        } catch (e) { text = e.message; }
      }
      if (token !== S.token) return;
      $('w3bSecT' + m).textContent = f ? `${f.run.slice(4, 6)}-${f.run.slice(6, 8)} ${f.run.slice(8)}UTC 발표${m === 'BLEND' && !withLocal(f) ? ' · 이 시각은 GFS만' : ''}` : '';
      drawSection($('w3bSec' + m), f, text);
    }
  }
  function drawSection(c, f, text) {
    const w = c.clientWidth, h = 176, r = host.devicePixelRatio || 1; if (!w) return;
    c.width = w * r; c.height = h * r; const x = c.getContext('2d'); x.scale(r, r);
    const L = 40, T = 10, B = 150, pw = w - L - 4, y = z => B - (B - T) * z / TOP_KM, gr = x.createLinearGradient(0, T, 0, B);
    gr.addColorStop(0, '#1b3d57'); gr.addColorStop(1, '#5d8ba3'); x.fillStyle = gr; x.fillRect(L, T, pw, B - T); x.font = '13px system-ui, sans-serif';
    const box = regionBox(), isLat = S.secAxis === 'lat';
    const sx = val => isLat ? (val - box.lon0) / (box.lon1 - box.lon0) : (val - box.lat1) / (box.lat0 - box.lat1);
    const slicePos = f ? (isLat ? within(f.geo, f.geo.lon0, S.lat)[1] : within(f.geo, S.lon, f.geo.lat0)[0]) : 0;
    const x0 = f ? L + sx(isLat ? f.geo.lon0 : f.geo.lat1) * pw : L;
    const x1 = f ? L + sx(isLat ? f.geo.lon1 : f.geo.lat0) * pw : L + pw;
    if (f && (slicePos < 0 || slicePos > 1)) { x.fillStyle = '#fff'; x.fillText(isLat ? '이 위도에는 자료가 없습니다' : '이 경도에는 자료가 없습니다', L + 10, T + 24); }
    else if (f) {
      const o = host.document.createElement('canvas'); o.width = (isLat ? f.nx : f.ny) * 2; o.height = NZ;
      const ox = o.getContext('2d'), im = ox.createImageData(o.width, NZ), n = f.nx * f.ny, tints = Array.from({length: NZ}, (_, k) => cloudColor((k + 0.5) * DZ, S.palette));
      for (let i = 0; i < o.width; i++) {
        const u = i / (o.width - 1), fxS = isLat ? u : slicePos, fyS = isLat ? slicePos : (1 - u);
        const near = (Math.round(fyS * (f.ny - 1)) * f.nx + Math.round(fxS * (f.nx - 1))) * 3, bands = f.bands.subarray(near, near + 3);
        for (let k = 0; k < NZ; k++) {
          const v = sample(f.vol.subarray(k * n, (k + 1) * n), f.nx, f.ny, fxS, fyS) / 255, q = ((NZ - 1 - k) * o.width + i) * 4;
          const c3 = tints[k], d = thickness(bands, (k + 0.5) * DZ), dim = 1 - thickShade();
          for (let n3 = 0; n3 < 3; n3++) im.data[q + n3] = c3[n3] * (1 - dim * d);
          im.data[q + 3] = 255 * (1 - Math.exp(-v * v * 80 * 0.8 * focusWeight((k + 0.5) * DZ, S.focus)));
        }
      }
      x.save(); x.beginPath(); x.rect(L, T, pw, B - T); x.clip(); ox.putImageData(im, 0, 0); x.imageSmoothingQuality = 'high'; x.drawImage(o, x0, T, x1 - x0, B - T);
      x.strokeStyle = 'rgba(255,255,255,.35)'; x.setLineDash([2, 5]); for (const z of f.heights) if (z < TOP_KM) { x.beginPath(); x.moveTo(x0, y(z)); x.lineTo(x1, y(z)); x.stroke(); } x.setLineDash([]);
      // 0℃ 등온선(눈·비 경계)
      if (f.ghLv && f.ghFields && f.ghLv.length >= 2) {
        x.strokeStyle = '#38bdf8'; x.lineWidth = 2; x.setLineDash([6, 4]); x.beginPath();
        let started = false, labelPt = null;
        for (let i = 0; i <= 40; i++) {
          const u = i / 40, gx = isLat ? u : slicePos, gy = isLat ? slicePos : (1 - u);
          const z0 = freezingHeightKm(f.ghLv, f.ghFields, gx, gy);
          if (!Number.isFinite(z0)) { started = false; continue; }
          const px = x0 + u * (x1 - x0), py = y(z0);
          if (!started) { x.moveTo(px, py); started = true; } else x.lineTo(px, py);
          if (px > L + 16 && px < L + pw - 36 && (i === 6 || !labelPt)) labelPt = [px, py];
        }
        x.stroke(); x.setLineDash([]); x.lineWidth = 1;
        if (labelPt) {
          x.font = '700 11px system-ui, sans-serif'; x.textAlign = 'left';
          x.strokeStyle = 'rgba(8,20,32,.85)'; x.lineWidth = 3; x.strokeText('0℃', labelPt[0] + 3, Math.max(T + 12, labelPt[1] - 5));
          x.fillStyle = '#7dd3fc'; x.fillText('0℃', labelPt[0] + 3, Math.max(T + 12, labelPt[1] - 5));
        }
      }
      x.font = '700 12px system-ui, sans-serif'; x.textAlign = 'right'; x.fillStyle = 'rgba(255,255,255,.9)'; for (const l of MARKS) x.fillText(`${l}hPa`, L + pw - 4, y(f.windKm[l]) - 3); x.font = '13px system-ui, sans-serif'; x.textAlign = 'left';
      if (x1 - x0 < pw - 2) { x.fillStyle = 'rgba(15,27,45,.55)'; x.fillRect(L, T, x0 - L, B - T); x.fillRect(x1, T, L + pw - x1, B - T); }
      x.restore();
    } else { x.fillStyle = '#fff'; x.fillText(text, L + 10, T + 24); }
    x.fillStyle = '#2f3a2c';
    for (let i = 0; i < pw; i += 2) {
      const e = isLat ? elev(box.lon0 + i / pw * (box.lon1 - box.lon0), S.lat) : elev(S.lon, box.lat1 + i / pw * (box.lat0 - box.lat1));
      if (e > 0.002) x.fillRect(L + i, y(e) - 1.5, 2.4, B - y(e) + 1.5);
    }
    x.fillStyle = '#334155'; x.textAlign = 'right'; for (const z of [0, 4, 8, 12]) x.fillText(z + 'km', L - 5, y(z) + (z === 12 ? 9 : 4));
    x.textAlign = 'center'; let last = -99;
    for (const [name, lo, la] of CITIES) {
      const match = isLat ? Math.abs(la - S.lat) < 0.4 : Math.abs(lo - S.lon) < 0.5;
      const pos = sx(isLat ? lo : la);
      if (match && pos >= 0 && pos <= 1) {
        const q = L + pos * pw; x.fillStyle = 'rgba(255,255,255,.65)'; x.fillRect(q, T, 1, B - T);
        if (q - last > 32) { x.fillStyle = '#334155'; x.fillText(name, q, B + 18); last = q; }
      }
    }
  }

  // ── 조작 ──
  function bindPointer() {
    const el = $('w3bStage'), P = S.pointers, gap = () => { const [a, b] = [...P.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); };
    const turn = (a, b) => { S.yaw += a; S.pitch = clamp(S.pitch + b, 0.02, 1.54); request(); }, zoom = f => { S.dist = clamp(S.dist * f, 2.5, 26); request(); };
    el.onpointerdown = e => { P.set(e.pointerId, [e.clientX, e.clientY]); el.setPointerCapture(e.pointerId); if (P.size === 2) S.pinch = gap(); };
    el.onpointermove = e => {
      const p = P.get(e.pointerId); if (!p) return;
      if (P.size === 1) turn((p[0] - e.clientX) * 0.008, (e.clientY - p[1]) * 0.007);
      P.set(e.pointerId, [e.clientX, e.clientY]); if (P.size === 2) { const d = gap(); if (S.pinch) zoom(S.pinch / d); S.pinch = d; }
    };
    el.onpointerup = el.onpointercancel = e => { P.delete(e.pointerId); S.pinch = 0; request(); };
    el.addEventListener('wheel', e => { e.preventDefault(); zoom(Math.exp(e.deltaY * 0.001)); }, {passive: false});
    el.addEventListener('keydown', e => {
      const k = {ArrowLeft: [0.1, 0], ArrowRight: [-0.1, 0], ArrowUp: [0, -0.08], ArrowDown: [0, 0.08]}[e.key];
      if (k) turn(...k); else if (e.key === '+' || e.key === '=') zoom(0.9); else if (e.key === '-') zoom(1.1); else return;
      e.preventDefault(); e.stopPropagation();                 // 방향키가 시각 이동으로 새지 않게
    });
  }

  // ── 수명 ──
  async function mount() {
    S.mounted = true; S.root = $('w3bApp'); buildUI(); setStatus('자료 목록을 불러오는 중…'); syncUI();
    try {
      const [dem, coast, index] = await Promise.all([getJSON('korea-dem.json?v=1'), getJSON('surface-coast.json'),
        getJSON('column/index.json').catch(e => { if (e.status === 404) return null; throw e; })]);
      dem.elev = Float32Array.from(dem.elev); S.dem = dem; S.coast = coast; S.geo = {lon0: dem.lon0, lon1: dem.lon1, lat0: dem.lat0, lat1: dem.lat1};
      S.H = dem.lat0 - dem.lat1; S.W = (dem.lon1 - dem.lon0) * COS_MID; S.runs = checkIndex(index);
    } catch (e) { S.mounted = false; setStatus(`자료를 불러오지 못했습니다. 탭을 다시 눌러 주세요. (${e.message})`, true); return; }
    syncUI();
    const first = MODELS.find(m => S.runs[m].length);
    if (!first) { setStatus('층별 자료가 아직 없습니다. 자료 수신이 끝나면 표시됩니다.'); return; }
    let ok = false; try { ok = initGL(); } catch (e) { console.warn('[weather-3d-beta]', e.message); }
    const c = $('w3bGL');
    c.addEventListener('webglcontextlost', e => { e.preventDefault(); S.gl = null; stopLoop(); setStatus('그래픽 자원을 다시 준비하는 중…'); });
    c.addEventListener('webglcontextrestored', () => { try { initGL(); paintGround(); upload(); setStatus(''); request(); } catch (e) { setStatus('3D 장면을 다시 그리지 못했습니다.', true); } });
    aim();
    host.document.addEventListener('visibilitychange', () => { if (host.document.hidden) { stopLoop(); stopPlay(); } else request(); });
    if (host.ResizeObserver) new host.ResizeObserver(() => { if (S.active && S.frame) { drawSections(); request(); } }).observe($('w3bStage'));
    await selectModel(first);
    if (!ok && S.frame) { S.wind = -1; S.particles = []; setStatus('이 브라우저에서는 3D(WebGL2)를 쓸 수 없습니다. 아래 단면은 볼 수 있습니다.', true); }
  }
  function activate() { S.active = true; if (!S.mounted) return mount(); request(); }
  function deactivate() { if (!S.active) return; S.active = false; stopLoop(); stopPlay(); S.pointers.clear(); }

  const api = {activate, deactivate, valueTable, decodeFrame, sample, extinctionOf, opacityOf, heightsAt, freezingHeightKm, extractContours, buildVolume, advect, cloudColor, thickness, focusWeight, speedClass, speedLegend,
    kst, runEpoch, nearestStep, checkIndex, checkMeta, clipBox, withLocal, nameOf, noteOf, constants: {REGIONS, HEIGHTS, MARKS, CONTOUR_STEP, NZ, TOP_KM, WINDS, PALETTES, LAYER_EDGES, MODELS, CITIES, VIEWS}, _state: S};
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else host.Weather3DBeta = api;
})(typeof window === 'undefined' ? globalThis : window);
