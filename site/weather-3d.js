/* 3D 기상장 α — 한반도 실측 DEM × 3층 구름(cloud3) × 지표(dswrf/t2m/DEM) × 강수 커튼(tp) × 바람 유선(wind10).
   순수 WebGL(WebGL2 우선, WebGL1 폴백, GLSL ES 1.00) + 2D HUD 캔버스. 외부 라이브러리·CDN 없음.
   - 탭을 처음 열 때만 초기화(레이지 마운트). 탭 이탈·document.hidden 이면 rAF·자동재생 즉시 정지.
   - Dev(.staging-pill 존재)에서만 미리보기 툴바와 예시 자료를 만든다. 운영에서는 예시 자료 0건. */
(function (host) {
  'use strict';

  // ── 상수 ──
  const MODELS = ['KIM', 'ECMWF', 'GFS'];
  const FIELDS = ['cloud3', 'dswrf', 't2m', 'tp', 'wind10'];
  const FIELD_CHANNELS = {cloud3: 3, dswrf: 1, t2m: 1, tp: 1, wind10: 2};
  const RAIN_MIN_MM = 0.5;      // 강수 커튼 기준 (mm/3h)
  const CLOUD_MIN_PCT = 15;     // 이보다 옅은 운량은 투명 처리
  const LON_C = 127.5, LAT_C = 37.5, COSL = Math.cos(LAT_C * Math.PI / 180);
  const V_KM = 0.075;           // 1× 기준 연직 배율: 1 km → 0.075 unit (수평 위도 1° = 1 unit, 약 8배 강조)
  const GRID_META = {nx: 61, ny: 53, lon0: 120, lon1: 135, lat0: 44, lat1: 31};
  const LAYERS = [   // 그리기 순서와 무관한 정의. ch: cloud3 채널
    {key: 'low', ch: 0, km: 1.5, name: '하층운', color: [0.38, 0.45, 0.55], slices: [[-0.35, 0.42], [0, 0.62], [0.35, 0.42]]},
    {key: 'mid', ch: 1, km: 4.5, name: '중층운', color: [0.56, 0.52, 0.74], slices: [[-0.4, 0.38], [0, 0.56], [0.4, 0.38]]},
    {key: 'high', ch: 2, km: 9.0, name: '상층운', color: [0.92, 0.97, 1.0], slices: [[-0.3, 0.32], [0, 0.5], [0.3, 0.32]]}
  ];
  const CITIES = [
    ['서울', 126.978, 37.566], ['인천', 126.705, 37.456, -16], ['원주', 127.920, 37.342, 14], ['강릉', 128.876, 37.752],
    ['대전', 127.385, 36.351], ['대구', 128.601, 35.871], ['광주', 126.853, 35.160], ['부산', 129.075, 35.180],
    ['제주', 126.531, 33.500]
  ];
  // target[1]은 km 단위(고도 과장에 맞춰 변환)
  const VIEWS = {
    default: {label: '입체 기본', yaw: -0.38, pitch: 0.62, dist: 15.5, target: [0.3, 2.0, 1.0]},
    south: {label: '남쪽 저각(구름층 분리)', yaw: 0, pitch: 0.11, dist: 14.5, target: [0.3, 4.6, 1.4]},
    top: {label: '위에서(2D)', yaw: 0, pitch: 1.553, dist: 17.5, target: [0.2, 0, 0.6]},
    east: {label: '동쪽 측면', yaw: Math.PI / 2, pitch: 0.15, dist: 12.5, target: [0.4, 4.6, 1.0]}
  };
  const SOLAR_STOPS = ['#f1f4f6', '#b7dce0', '#5db8c0', '#e9df88', '#f8b74e', '#ee7736', '#c5352d'];
  const T2M_STOPS = ['#313695', '#4575b4', '#74add1', '#abd9e9', '#e0f3f8', '#ffffbf', '#fee090', '#fdae61', '#f46d43', '#d73027', '#a50026'];
  const DEM_STOPS = [[0, '#4f8f55'], [150, '#7db068'], [400, '#c4c779'], [800, '#c49c62'], [1300, '#9a7150'], [1800, '#8c7f78'], [2300, '#f4f2ef']];
  const SURF = {
    dswrf: {label: '일사량', unit: 'W/m²', min: 0, max: 1000, stops: SOLAR_STOPS, ticks: [0, 250, 500, 750, 1000]},
    t2m: {label: '2m 기온', unit: '℃', min: -20, max: 35, stops: T2M_STOPS, ticks: [-20, -10, 0, 10, 20, 35]},
    dem: {label: '지형 DEM', unit: 'm', min: 0, max: 2300, stops: DEM_STOPS, ticks: [0, 500, 1000, 1500, 2300]}
  };

  // ── 공통 수학 (열 우선 4×4) ──
  const M4 = {
    identity() { const m = new Float32Array(16); m[0] = m[5] = m[10] = m[15] = 1; return m; },
    multiply(a, b) {
      const o = new Float32Array(16);
      for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) {
        let s = 0; for (let k = 0; k < 4; k++) s += a[k * 4 + r] * b[c * 4 + k]; o[c * 4 + r] = s;
      }
      return o;
    },
    perspective(fovy, aspect, near, far) {
      const f = 1 / Math.tan(fovy / 2), nf = 1 / (near - far), o = new Float32Array(16);
      o[0] = f / aspect; o[5] = f; o[10] = (far + near) * nf; o[11] = -1; o[14] = 2 * far * near * nf; return o;
    },
    lookAt(eye, at, up) {
      let z = [eye[0] - at[0], eye[1] - at[1], eye[2] - at[2]];
      const zl = Math.hypot(...z) || 1; z = z.map(v => v / zl);
      let x = [up[1] * z[2] - up[2] * z[1], up[2] * z[0] - up[0] * z[2], up[0] * z[1] - up[1] * z[0]];
      const xl = Math.hypot(...x) || 1; x = x.map(v => v / xl);
      const y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
      const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
      return new Float32Array([x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0,
        -dot(x, eye), -dot(y, eye), -dot(z, eye), 1]);
    },
    invert(a) {
      const [a00, a01, a02, a03, a10, a11, a12, a13, a20, a21, a22, a23, a30, a31, a32, a33] = a;
      const b00 = a00 * a11 - a01 * a10, b01 = a00 * a12 - a02 * a10, b02 = a00 * a13 - a03 * a10,
        b03 = a01 * a12 - a02 * a11, b04 = a01 * a13 - a03 * a11, b05 = a02 * a13 - a03 * a12,
        b06 = a20 * a31 - a21 * a30, b07 = a20 * a32 - a22 * a30, b08 = a20 * a33 - a23 * a30,
        b09 = a21 * a32 - a22 * a31, b10 = a21 * a33 - a23 * a31, b11 = a22 * a33 - a23 * a32;
      let det = b00 * b11 - b01 * b10 + b02 * b09 + b03 * b08 - b04 * b07 + b05 * b06;
      if (!det) return null; det = 1 / det;
      return new Float32Array([
        (a11 * b11 - a12 * b10 + a13 * b09) * det, (a02 * b10 - a01 * b11 - a03 * b09) * det,
        (a31 * b05 - a32 * b04 + a33 * b03) * det, (a22 * b04 - a21 * b05 - a23 * b03) * det,
        (a12 * b08 - a10 * b11 - a13 * b07) * det, (a00 * b11 - a02 * b08 + a03 * b07) * det,
        (a32 * b02 - a30 * b05 - a33 * b01) * det, (a20 * b05 - a22 * b02 + a23 * b01) * det,
        (a10 * b10 - a11 * b08 + a13 * b06) * det, (a01 * b08 - a00 * b10 - a03 * b06) * det,
        (a30 * b04 - a31 * b02 + a33 * b00) * det, (a21 * b02 - a20 * b04 - a23 * b00) * det,
        (a11 * b07 - a10 * b09 - a12 * b06) * det, (a00 * b09 - a01 * b07 + a02 * b06) * det,
        (a31 * b01 - a30 * b03 - a32 * b00) * det, (a20 * b03 - a21 * b01 + a22 * b00) * det]);
    },
    transform(m, v) {
      const [x, y, z, w = 1] = v;
      return [m[0] * x + m[4] * y + m[8] * z + m[12] * w, m[1] * x + m[5] * y + m[9] * z + m[13] * w,
        m[2] * x + m[6] * y + m[10] * z + m[14] * w, m[3] * x + m[7] * y + m[11] * z + m[15] * w];
    }
  };

  /** 월드좌표 → 화면 픽셀. visible=false: 카메라 뒤 또는 절두체 밖(깊이) */
  function project(mvp, p, width, height) {
    const c = M4.transform(mvp, [p[0], p[1], p[2], 1]);
    if (c[3] <= 1e-6) return {x: NaN, y: NaN, z: NaN, visible: false};
    const nx = c[0] / c[3], ny = c[1] / c[3], nz = c[2] / c[3];
    return {x: (nx * 0.5 + 0.5) * width, y: (1 - (ny * 0.5 + 0.5)) * height, z: nz, visible: nz >= -1 && nz <= 1};
  }
  /** 화면 픽셀 → 월드 광선 */
  function screenRay(invMvp, sx, sy, width, height) {
    const nx = sx / width * 2 - 1, ny = 1 - sy / height * 2;
    const a = M4.transform(invMvp, [nx, ny, -1, 1]), b = M4.transform(invMvp, [nx, ny, 1, 1]);
    const o = [a[0] / a[3], a[1] / a[3], a[2] / a[3]], f = [b[0] / b[3], b[1] / b[3], b[2] / b[3]];
    const d = [f[0] - o[0], f[1] - o[1], f[2] - o[2]], l = Math.hypot(...d) || 1;
    return {o, d: d.map(v => v / l), far: l};
  }
  /** 높이장 광선 교차. heightAt(x,z) → 월드 y 또는 null(영역 밖) */
  function intersectHeightfield(ray, heightAt, maxT, step = 0.02) {
    let prevT = 0;
    const above = t => {
      const x = ray.o[0] + ray.d[0] * t, y = ray.o[1] + ray.d[1] * t, z = ray.o[2] + ray.d[2] * t;
      const h = heightAt(x, z); return h === null ? null : y - h;
    };
    const pt = t => [ray.o[0] + ray.d[0] * t, ray.o[1] + ray.d[1] * t, ray.o[2] + ray.d[2] * t];
    let prev = above(0);
    for (let t = step; t <= maxT; t += step) {
      const cur = above(t);
      if (cur !== null && cur <= 0 && prev !== null && prev > 0) {
        let lo = prevT, hi = t;
        for (let k = 0; k < 24; k++) { const mid = (lo + hi) / 2, v = above(mid); if (v !== null && v > 0) lo = mid; else hi = mid; }
        return pt(hi);
      }
      if (cur !== null && cur <= 0 && prev === null) {
        // 영역 경계 진입 시점의 높이를 확인: 이미 지하로 진입한 광선(빈 배경)은 제외한다.
        let lo = prevT, hi = t;
        for (let k = 0; k < 18; k++) { const mid = (lo + hi) / 2; if (above(mid) === null) lo = mid; else hi = mid; }
        const vEntry = above(hi);
        if (vEntry !== null && vEntry > 0) {
          let bLo = hi, bHi = t;
          for (let k = 0; k < 20; k++) { const mid = (bLo + bHi) / 2, v = above(mid); if (v !== null && v > 0) bLo = mid; else bHi = mid; }
          return pt(bHi);
        }
      }
      prev = cur; prevT = t;
    }
    return null;
  }

  // ── 좌표 ──
  const lonToX = lon => (lon - LON_C) * COSL;
  const latToZ = lat => LAT_C - lat;
  const xToLon = x => LON_C + x / COSL;
  const zToLat = z => LAT_C - z;
  /** 고도(m) → 월드 y. ex: 고도 과장(1~4) */
  const heightY = (meters, ex) => meters / 1000 * V_KM * ex;

  // ── 격자 보간 (결측은 이어 붙이지 않음) ──
  const snapInt = v => (Math.abs(v - Math.round(v)) < 1e-9 ? Math.round(v) : v);
  function bilinear(values, nx, ny, x, y, offset = 0) {
    x = snapInt(Math.max(0, Math.min(nx - 1, x))); y = snapInt(Math.max(0, Math.min(ny - 1, y)));
    const i = Math.floor(x), j = Math.floor(y), u = x - i, v = y - j;
    const ii = Math.min(i + 1, nx - 1), jj = Math.min(j + 1, ny - 1);
    const pts = [[j * nx + i, (1 - u) * (1 - v)], [j * nx + ii, u * (1 - v)], [jj * nx + i, (1 - u) * v], [jj * nx + ii, u * v]];
    let r = 0;
    for (const [k, w] of pts) {
      if (w === 0) continue;
      const val = values[offset + k];
      if (!Number.isFinite(val)) return NaN;
      r += val * w;
    }
    return r;
  }
  const inBounds = (m, lon, lat) => lon >= Math.min(m.lon0, m.lon1) && lon <= Math.max(m.lon0, m.lon1) &&
    lat >= Math.min(m.lat0, m.lat1) && lat <= Math.max(m.lat0, m.lat1);
  function gridIndex(m, lon, lat) {
    return [(lon - m.lon0) / (m.lon1 - m.lon0) * (m.nx - 1), (m.lat0 - lat) / (m.lat0 - m.lat1) * (m.ny - 1)];
  }
  /** DEM 이중선형 보간(m). 영역 밖은 가장자리로 고정. */
  function sampleDem(dem, lon, lat) {
    const [x, y] = gridIndex(dem, lon, lat);
    return bilinear(dem.elev, dem.nx, dem.ny, x, y);
  }
  /** buildTerrain 과 동일한 삼각형 분할(a-c-b / b-c-d) 기반 지형 표고(m) */
  function sampleDemTri(dem, lon, lat) {
    const [rx, ry] = gridIndex(dem, lon, lat), {nx, ny, elev} = dem;
    const x = snapInt(Math.max(0, Math.min(nx - 1, rx))), y = snapInt(Math.max(0, Math.min(ny - 1, ry)));
    const i = Math.min(nx - 2, Math.floor(x)), j = Math.min(ny - 2, Math.floor(y));
    const u = Math.max(0, Math.min(1, x - i)), v = Math.max(0, Math.min(1, y - j));
    const E = k => Math.max(0, elev[k] || 0);
    const a = j * nx + i, b = a + 1, c = a + nx, d = c + 1;
    if (u + v <= 1) return (1 - u - v) * E(a) + u * E(b) + v * E(c);
    return (1 - v) * E(b) + (1 - u) * E(c) + (u + v - 1) * E(d);
  }
  /** NWP 격자 보간. 값 없음/영역 밖 → NaN */
  function sampleGrid(values, meta, lon, lat, channel = 0) {
    if (!values || !meta || !inBounds(meta, lon, lat)) return NaN;
    const [x, y] = gridIndex(meta, lon, lat);
    return bilinear(values, meta.nx, meta.ny, x, y, channel * meta.nx * meta.ny);
  }
  /** NWP 격자를 DEM 정점 격자로 재표본화 */
  function resampleToDem(values, meta, dem, channel = 0) {
    const out = new Float32Array(dem.nx * dem.ny);
    for (let j = 0; j < dem.ny; j++) for (let i = 0; i < dem.nx; i++) {
      const lon = dem.lon0 + i * (dem.lon1 - dem.lon0) / (dem.nx - 1), lat = dem.lat0 - j * (dem.lat0 - dem.lat1) / (dem.ny - 1);
      out[j * dem.nx + i] = sampleGrid(values, meta, lon, lat, channel);
    }
    return out;
  }

  // ── manifest 런 선택 ──
  /** 런에 실제 격자가 하나라도 있는가 (grids={} 런은 건너뛴다) */
  function hasGrids(entry) {
    const g = entry && entry.grids;
    return !!g && typeof g === 'object' && FIELDS.some(f => g[f] && typeof g[f] === 'object' && Object.keys(g[f]).length > 0);
  }
  /** 한 모델의 표출 가능 런 목록(최신순, 런 중복 제거) */
  function listRuns(mf, model) {
    const out = [], seen = new Set();
    if (!mf || !mf.dates) return out;
    for (const ymd of Object.keys(mf.dates).sort().reverse()) {
      const me = mf.dates[ymd] && mf.dates[ymd].models && mf.dates[ymd].models[model];
      if (!me || !me.runs) continue;
      for (const run of Object.keys(me.runs)) {
        if (!/^\d{10}$/.test(run) || seen.has(run) || !hasGrids(me.runs[run])) continue;
        seen.add(run); out.push({ymd, model, run, entry: me.runs[run]});
      }
    }
    return out.sort((a, b) => (a.run < b.run ? 1 : a.run > b.run ? -1 : 0));
  }
  /** 전 모델 중 실제 격자가 있는 최신 런. 같은 런 시각이면 cloud3 보유 → KIM·ECMWF·GFS 순 */
  function pickDefaultRun(mf, preferModel) {
    if (preferModel) { const r = listRuns(mf, preferModel)[0]; if (r) return r; }
    let best = null;
    for (const m of MODELS) {
      const r = listRuns(mf, m)[0]; if (!r) continue;
      const score = [r.run, hasField(r.entry, 'cloud3') ? 1 : 0, -MODELS.indexOf(m)];
      if (!best || score[0] > best.score[0] || (score[0] === best.score[0] &&
        (score[1] > best.score[1] || (score[1] === best.score[1] && score[2] > best.score[2])))) best = {r, score};
    }
    return best ? best.r : null;
  }
  function hasField(entry, f) { const g = entry && entry.grids && entry.grids[f]; return !!g && Object.keys(g).length > 0; }
  /** 표출 스텝: 사용 변수 스텝의 합집합(오름차순) */
  function stepsOf(entry) {
    const set = new Set();
    for (const f of FIELDS) if (hasField(entry, f)) for (const k of Object.keys(entry.grids[f])) if (Number.isFinite(+k)) set.add(+k);
    return [...set].sort((a, b) => a - b);
  }
  function runEpoch(run) { return Date.UTC(+run.slice(0, 4), +run.slice(4, 6) - 1, +run.slice(6, 8), +run.slice(8, 10)); }
  /** 현재 시각에 가장 가까운 스텝 위치 */
  function nearestStepIndex(run, steps, nowMs) {
    if (!steps.length) return 0;
    const base = runEpoch(run); let best = 0, bd = Infinity;
    steps.forEach((s, i) => { const d = Math.abs(base + s * 3600e3 - nowMs); if (d < bd) { bd = d; best = i; } });
    return best;
  }
  /** 초기 진입 스텝: 일사량 기본 뷰일 때는 야간(0 W/m²) 대신 가장 가까운 주간(12·15시 KST) 스텝 우선 */
  function pickInitialStepIndex(run, entry, steps, surf, nowMs) {
    if (!steps.length) return 0;
    if (surf === 'dswrf') {
      const base = runEpoch(run), dswrfMap = entry && entry.grids && entry.grids.dswrf;
      let best = -1, bd = Infinity;
      steps.forEach((s, i) => {
        if (dswrfMap && !dswrfMap[String(s)]) return;
        const kstH = new Date(base + (s + 9) * 3600e3).getUTCHours();
        if (kstH !== 12 && kstH !== 15) return;
        const d = Math.abs(base + s * 3600e3 - nowMs);
        if (d < bd) { bd = d; best = i; }
      });
      if (best >= 0) return best;
    }
    return nearestStepIndex(run, steps, nowMs);
  }
  function validKST(run, step) {
    const d = new Date(runEpoch(run) + (step + 9) * 3600e3), p = n => String(n).padStart(2, '0');
    return `${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}(${'일월화수목금토'[d.getUTCDay()]}) ${p(d.getUTCHours())}시 KST`;
  }
  const fmtRun = run => `${run.slice(4, 6)}-${run.slice(6, 8)} ${run.slice(8)}Z`;

  // ── 바람 유선 ──
  /** 경위도 이류. u,v: m/s, dt: s, k: 시각화 속도 계수(°/(m/s·s)) */
  function advect(lon, lat, u, v, dt, k) {
    return [lon + u * k * dt / Math.max(0.2, Math.cos(lat * Math.PI / 180)), lat + v * k * dt];
  }
  /** 유선 입자 높이: 지형 추종(지형 기복 OFF면 해수면) + 약 120 m 띄움 */
  function streamlineY(dem, lon, lat, ex, relief) {
    const e = relief ? Math.max(0, sampleDem(dem, lon, lat) || 0) : 0;
    return heightY(e + 120, ex);
  }
  /** Dev 미리보기 전용: 지형 편향을 반영한 북서계절풍 (운영 경로에서는 호출되지 않음) */
  function monsoonWind(dem, lon, lat) {
    const e = sampleDem(dem, lon, lat);
    if (!Number.isFinite(e)) return [NaN, NaN];
    const d = 0.125, mLon = 111320 * Math.cos(lat * Math.PI / 180), mLat = 110570;
    const gx = (sampleDem(dem, lon + d, lat) - sampleDem(dem, lon - d, lat)) / (2 * d * mLon);
    const gy = (sampleDem(dem, lon, lat + d) - sampleDem(dem, lon, lat - d)) / (2 * d * mLat);
    const sea = e <= 1, base = sea ? 1.15 : 0.8;
    let u = 8.5 * base, v = -6.5 * base;                          // 북서 → 남동
    const gm = Math.hypot(gx, gy);
    if (gm > 1e-5) {                                             // 오르막 성분을 덜어 산을 돌아 흐르게
      const nx = gx / gm, ny = gy / gm, up = u * nx + v * ny;
      if (up > 0) { const k = Math.min(0.9, gm * 60); u -= nx * up * k; v -= ny * up * k; }
    }
    const f = 1 / (1 + Math.max(0, e) / 1100);                   // 고지대 감속
    return [u * f, v * f];
  }

  // ── Dev 예시 자료 (운영에서는 생성하지 않음) ──
  function hash2(i, j) {
    let h = Math.imul(i | 0, 374761393) ^ Math.imul(j | 0, 668265263);
    h = Math.imul(h ^ (h >>> 13), 1274126177); h ^= h >>> 16;
    return (h >>> 0) / 4294967295;
  }
  function vnoise(x, y) {
    const i = Math.floor(x), j = Math.floor(y), u = x - i, v = y - j, su = u * u * (3 - 2 * u), sv = v * v * (3 - 2 * v);
    const a = hash2(i, j), b = hash2(i + 1, j), c = hash2(i, j + 1), d = hash2(i + 1, j + 1);
    return (a * (1 - su) + b * su) * (1 - sv) + (c * (1 - su) + d * su) * sv;
  }
  function windGrid(dem, meta) {
    const n = meta.nx * meta.ny, out = new Float32Array(2 * n);
    for (let j = 0; j < meta.ny; j++) for (let i = 0; i < meta.nx; i++) {
      const lon = meta.lon0 + i * (meta.lon1 - meta.lon0) / (meta.nx - 1), lat = meta.lat0 - j * (meta.lat0 - meta.lat1) / (meta.ny - 1);
      const [u, v] = monsoonWind(dem, lon, lat); out[j * meta.nx + i] = u; out[n + j * meta.nx + i] = v;
    }
    return out;
  }
  const SNOW_STEPS = [0, 3, 6, 9, 12, 15, 18, 21, 24];
  /** 폭설·저일사 복합 예시: 서해상 해기차 눈구름대 + 서해안 강설 + 저일사 + 북서풍 */
  function snowScenario(dem, step) {
    const meta = Object.assign({channels: 1}, GRID_META), n = meta.nx * meta.ny;
    const cloud3 = new Float32Array(3 * n), dswrf = new Float32Array(n), t2m = new Float32Array(n), tp = new Float32Array(n);
    const hourKST = (step + 9) % 24, sun = Math.max(0, Math.sin(Math.PI * (hourKST - 7.5) / 10));
    const shift = step * 0.22;
    for (let j = 0; j < meta.ny; j++) for (let i = 0; i < meta.nx; i++) {
      const k = j * meta.nx + i, lon = meta.lon0 + i * 0.25, lat = meta.lat0 - j * 0.25;
      const e = sampleDem(dem, lon, lat), land = e > 1;
      const band = 0.5 + 0.5 * Math.sin((lon + lat) * 4.2 - shift * 3);        // 북서-남동 방향 눈구름 띠
      const nz = vnoise(lon * 1.3 + shift, lat * 1.3);
      const fetch = Math.max(0, Math.min(1, (lon - 121.3) / 3.2));
      const yellowSea = !land && lon >= 121 && lon <= 126.7 && lat >= 33.2 && lat <= 38.4;
      const westLand = land && lon < 127.4 && lat > 34.4 && lat < 37.3;
      const jeju = lon > 126.1 && lon < 127.0 && lat > 33.1 && lat < 33.65;
      const leeEast = land && lon > 128.5 && lat > 35.4;
      let low = yellowSea ? 30 + 62 * fetch * (0.45 + 0.55 * band) : westLand ? 68 + 27 * band : jeju ? 93
        : leeEast ? 6 + 8 * nz : (!land && lon > 129.6 && lat > 35) ? 25 + 35 * nz : 22 + 25 * nz;
      low = Math.min(100, Math.max(0, low));
      const mid = Math.min(100, 6 + 55 * Math.pow(vnoise(lon * 0.7, lat * 0.7 + shift * 0.5), 1.8) + (lat < 35.5 && lon < 127.5 ? 18 : 0));
      const high = Math.min(100, 4 + 70 * Math.pow(vnoise(lon * 0.45 + 9 + shift * 0.4, lat * 0.45 + 3), 2.4));
      cloud3[k] = low; cloud3[n + k] = mid; cloud3[2 * n + k] = high;
      tp[k] = low >= 65 && (yellowSea || westLand || jeju) ? 0.5 + 3.5 * band * (low - 65) / 35 + (jeju && e > 300 ? 2 : 0) : 0;
      t2m[k] = -1.5 - (lat - 34) * 1.15 - Math.max(0, e) / 1000 * 6.5 + (land ? -1.5 : 1.5) + 2.5 * sun;
      dswrf[k] = 520 * sun * (1 - 0.72 * low / 100) * (1 - 0.3 * mid / 100) * (1 - 0.12 * high / 100);
    }
    return {meta, cloud3, dswrf, t2m, tp, wind10: windGrid(dem, meta), hourKST};
  }

  // ── Dev/운영 격리 ──
  function isStaging(doc) { return Boolean(doc && doc.querySelector && doc.querySelector('.staging-pill')); }
  function stagingBarHTML(staging, scenario = 'real') {
    if (!staging) return '';
    const b = (k, label) => `<button type="button" data-scn="${k}" class="w3d-scn${scenario === k ? ' on' : ''}" aria-pressed="${scenario === k}">${label}</button>`;
    return `<div id="w3dStagingBar" class="w3d-staging" role="group" aria-label="Dev 미리보기">` +
      `<span class="w3d-staging-badge">TEST · Dev 미리보기</span>` +
      b('real', '실제 NWP') + b('wind', '유선 미리보기(북서계절풍)') + b('snow', '폭설·저일사 복합 예시') +
      `<span class="w3d-staging-note">스테이징 전용 · 운영 화면에는 표시되지 않음</span></div>`;
  }
  /** 시나리오 허용 판정: 운영에서는 항상 실제 NWP */
  function resolveScenario(staging, requested) {
    return staging && (requested === 'wind' || requested === 'snow') ? requested : 'real';
  }

  // ── 색표 ──
  function hexRgb(h) { const n = parseInt(h.slice(1), 16); return [n >> 16 & 255, n >> 8 & 255, n & 255]; }
  function buildLut(conf) {
    const stops = conf.stops.map((s, i, a) => Array.isArray(s) ? [(s[0] - conf.min) / (conf.max - conf.min), hexRgb(s[1])] : [i / (a.length - 1), hexRgb(s)]);
    const lut = new Uint8Array(256 * 4);
    for (let i = 0; i < 256; i++) {
      const t = i / 255; let k = 0;
      while (k < stops.length - 2 && t > stops[k + 1][0]) k++;
      const [t0, c0] = stops[k], [t1, c1] = stops[k + 1], w = Math.max(0, Math.min(1, (t - t0) / ((t1 - t0) || 1)));
      for (let c = 0; c < 3; c++) lut[i * 4 + c] = Math.round(c0[c] + (c1[c] - c0[c]) * w);
      lut[i * 4 + 3] = 255;
    }
    return lut;
  }
  function cssGradient(conf) {
    return 'linear-gradient(to right,' + conf.stops.map((s, i, a) => Array.isArray(s)
      ? `${s[1]} ${((s[0] - conf.min) / (conf.max - conf.min) * 100).toFixed(1)}%` : `${s} ${(i / (a.length - 1) * 100).toFixed(1)}%`).join(',') + ')';
  }

  // ── 셰이더 (GLSL ES 1.00: WebGL1/2 공용) ──
  const PREC = '#ifdef GL_FRAGMENT_PRECISION_HIGH\nprecision highp float;\n#else\nprecision mediump float;\n#endif\n';
  const SH = {
    terrainVS: `attribute vec2 aXZ; attribute float aElev; attribute vec2 aGrad; attribute float aVal; attribute float aMiss; attribute float aSea;
      uniform mat4 uMVP; uniform float uVS;
      varying float vVal; varying float vMiss; varying float vSea; varying float vElev; varying vec3 vN;
      void main(){ float y=aElev*uVS; vN=vec3(-aGrad.x*uVS,1.0,-aGrad.y*uVS); vVal=aVal; vMiss=aMiss; vSea=aSea; vElev=aElev;
        gl_Position=uMVP*vec4(aXZ.x,y,aXZ.y,1.0); }`,
    terrainFS: PREC + `uniform sampler2D uLut; uniform float uMode; uniform vec2 uRange; uniform vec3 uSun;
      varying float vVal; varying float vMiss; varying float vSea; varying float vElev; varying vec3 vN;
      void main(){ vec3 n=normalize(vN); float diff=max(dot(n,uSun),0.0); float shade=0.40+0.72*diff; vec3 col;
        if(uMode>0.5){ col=texture2D(uLut,vec2(clamp(vElev/2300.0,0.0,1.0),0.5)).rgb;
          col=mix(col,vec3(0.13,0.30,0.48),smoothstep(0.3,0.7,vSea)); }
        else { float t=clamp((vVal-uRange.x)/(uRange.y-uRange.x),0.0,1.0); col=texture2D(uLut,vec2(t,0.5)).rgb;
          col=mix(col,col*vec3(0.74,0.84,1.0),smoothstep(0.3,0.7,vSea)*0.6);
          col=mix(col,vec3(0.60,0.60,0.60),step(0.5,vMiss)); }
        gl_FragColor=vec4(col*shade,1.0); }`,
    cloudVS: `attribute vec2 aXZ; attribute float aA; uniform mat4 uMVP; uniform float uY; varying float vA; varying vec2 vXZ;
      void main(){ vA=aA; vXZ=aXZ; gl_Position=uMVP*vec4(aXZ.x,uY,aXZ.y,1.0); }`,
    cloudFS: PREC + `uniform vec3 uColor; uniform float uOpacity; uniform float uSeed; varying float vA; varying vec2 vXZ;
      float h(vec2 p){ return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453); }
      float nz(vec2 p){ vec2 i=floor(p); vec2 f=fract(p); vec2 u=f*f*(3.0-2.0*f);
        return mix(mix(h(i),h(i+vec2(1.0,0.0)),u.x),mix(h(i+vec2(0.0,1.0)),h(i+vec2(1.0,1.0)),u.x),u.y); }
      void main(){ float cc=vA; float a=smoothstep(${CLOUD_MIN_PCT}.0,${CLOUD_MIN_PCT + 30}.0,cc)*(0.28+0.62*cc/100.0);
        vec2 p=vXZ*2.4+vec2(uSeed*3.7,uSeed*1.9); float n=nz(p)*0.55+nz(p*2.3)*0.3+nz(p*5.3)*0.15;
        a*=mix(0.55,1.25,n); if(a<0.004) discard;
        gl_FragColor=vec4(uColor*(0.80+0.32*n),clamp(a*uOpacity,0.0,0.9)); }`,
    rainVS: `attribute vec2 aXZ; attribute float aElev; attribute float aTop; attribute float aI; attribute float aU; attribute float aSnow;
      uniform mat4 uMVP; uniform float uVS; uniform float uTopY;
      varying float vT; varying float vU; varying float vI; varying float vSnow; varying float vY;
      void main(){ float y=mix(aElev*uVS,uTopY,aTop); vT=aTop; vU=aU; vI=aI; vSnow=aSnow; vY=y; gl_Position=uMVP*vec4(aXZ.x,y,aXZ.y,1.0); }`,
    rainFS: PREC + `uniform float uTime; varying float vT; varying float vU; varying float vI; varying float vSnow; varying float vY;
      void main(){ float edge=smoothstep(0.0,0.3,vU)*(1.0-smoothstep(0.7,1.0,vU));
        float fade=mix(0.6,1.0,smoothstep(0.0,0.5,vT))*(1.0-smoothstep(0.82,1.0,vT));
        float sp=mix(10.0,3.0,vSnow); float streak=0.62+0.38*sin(vY*95.0+uTime*sp+vU*7.0);
        vec3 c=mix(vec3(0.30,0.56,1.0),vec3(0.93,0.96,1.0),vSnow);
        gl_FragColor=vec4(c,clamp(vI*edge*fade*streak*0.6,0.0,0.85)); }`,
    flatVS: `attribute vec2 aXZ; attribute float aElev; attribute float aBase; attribute float aShade;
      uniform mat4 uMVP; uniform float uVS; uniform float uLift; uniform float uBaseY; varying float vShade;
      void main(){ float y=mix(aElev*uVS+uLift,uBaseY,aBase); vShade=aShade; gl_Position=uMVP*vec4(aXZ.x,y,aXZ.y,1.0); }`,
    flatFS: PREC + `uniform vec4 uColor; varying float vShade; void main(){ gl_FragColor=vec4(uColor.rgb*vShade,uColor.a); }`
  };

  // ── 정적 기하 생성 (순수 함수: 테스트 대상) ──
  /** 지형 정점: aXZ(2) aElev aGradX aGradZ aSea = 6 float/정점, 인덱스 Uint16 */
  function buildTerrain(dem) {
    const {nx, ny, elev} = dem, dLon = (dem.lon1 - dem.lon0) / (nx - 1), dLat = (dem.lat0 - dem.lat1) / (ny - 1);
    const verts = new Float32Array(nx * ny * 6), E = (i, j) => elev[Math.max(0, Math.min(ny - 1, j)) * nx + Math.max(0, Math.min(nx - 1, i))];
    const dxw = dLon * COSL, dzw = dLat;
    for (let j = 0; j < ny; j++) for (let i = 0; i < nx; i++) {
      const k = (j * nx + i) * 6, e = Math.max(0, E(i, j));
      verts[k] = lonToX(dem.lon0 + i * dLon); verts[k + 1] = latToZ(dem.lat0 - j * dLat); verts[k + 2] = e;
      verts[k + 3] = (E(i + 1, j) - E(i - 1, j)) / ((Math.min(nx - 1, i + 1) - Math.max(0, i - 1)) * dxw);
      verts[k + 4] = (E(i, j + 1) - E(i, j - 1)) / ((Math.min(ny - 1, j + 1) - Math.max(0, j - 1)) * dzw);
      verts[k + 5] = e <= 0.5 ? 1 : 0;
    }
    const idx = new Uint16Array((nx - 1) * (ny - 1) * 6); let p = 0;
    for (let j = 0; j < ny - 1; j++) for (let i = 0; i < nx - 1; i++) {
      const a = j * nx + i, b = a + 1, c = a + nx, d = c + 1;
      idx[p++] = a; idx[p++] = c; idx[p++] = b; idx[p++] = b; idx[p++] = c; idx[p++] = d;
    }
    return {verts, idx};
  }
  /** 해안선·경계 선분: 지형 메시(삼각형 보간) 위 투영용 aXZ aElev aBase aShade (5 float), 0.05° 이하로 잘게 나눔 */
  function buildCoast(geo, dem) {
    const out = [];
    const push = (lon, lat, shade) => out.push(lonToX(lon), latToZ(lat), sampleDemTri(dem, lon, lat), 0, shade);
    const lines = [];
    for (const f of (geo && geo.features) || []) {
      const g = f.geometry || {}, shade = f.properties && f.properties.kind === 'coastline' ? 1 : 0.7;
      if (g.type === 'LineString') lines.push([g.coordinates, shade]);
      else if (g.type === 'MultiLineString' || g.type === 'Polygon') g.coordinates.forEach(c => lines.push([c, shade]));
      else if (g.type === 'MultiPolygon') g.coordinates.forEach(p => p.forEach(c => lines.push([c, shade])));
    }
    for (const [coords, shade] of lines) for (let s = 1; s < coords.length; s++) {
      const [lo0, la0] = coords[s - 1], [lo1, la1] = coords[s];
      if (!inBounds(dem, lo0, la0) && !inBounds(dem, lo1, la1)) continue;
      const n = Math.max(1, Math.ceil(Math.hypot(lo1 - lo0, la1 - la0) / 0.05));
      for (let q = 0; q < n; q++) {
        const t0 = q / n, t1 = (q + 1) / n;
        const a = [lo0 + (lo1 - lo0) * t0, la0 + (la1 - la0) * t0], b = [lo0 + (lo1 - lo0) * t1, la0 + (la1 - la0) * t1];
        if (!inBounds(dem, ...a) || !inBounds(dem, ...b)) continue;
        push(a[0], a[1], shade); push(b[0], b[1], shade);
      }
    }
    return new Float32Array(out);
  }
  /** 지형 블록 측면(스커트) 삼각형 */
  function buildSkirt(dem) {
    const out = [], {nx, ny} = dem;
    const pt = (i, j) => [lonToX(dem.lon0 + i * (dem.lon1 - dem.lon0) / (nx - 1)), latToZ(dem.lat0 - j * (dem.lat0 - dem.lat1) / (ny - 1)), Math.max(0, dem.elev[j * nx + i])];
    const edge = (list, shade) => {
      for (let s = 1; s < list.length; s++) {
        const a = pt(...list[s - 1]), b = pt(...list[s]);
        const v = (p, base) => out.push(p[0], p[1], p[2], base, shade);
        v(a, 0); v(a, 1); v(b, 0); v(b, 0); v(a, 1); v(b, 1);
      }
    };
    edge(Array.from({length: nx}, (_, i) => [i, ny - 1]), 0.85);   // 남
    edge(Array.from({length: nx}, (_, i) => [i, 0]), 0.55);        // 북
    edge(Array.from({length: ny}, (_, j) => [0, j]), 0.65);        // 서
    edge(Array.from({length: ny}, (_, j) => [nx - 1, j]), 0.75);   // 동
    return new Float32Array(out);
  }
  /** 구름층 경계 상자(고도 기준선): 층별 사각형 + 모서리 기둥 */
  function buildFrame(dem) {
    const x0 = lonToX(dem.lon0), x1 = lonToX(dem.lon1), z0 = latToZ(dem.lat0), z1 = latToZ(dem.lat1), out = [];
    const ranges = {};
    for (const L of LAYERS) {
      const m = L.km * 1000, start = out.length / 5;
      [[x0, z0, x1, z0], [x1, z0, x1, z1], [x1, z1, x0, z1], [x0, z1, x0, z0]].forEach(([a, b, c, d]) => out.push(a, b, m, 0, 1, c, d, m, 0, 1));
      ranges[L.key] = [start, 8];
    }
    const start = out.length / 5;
    [[x0, z0], [x1, z0], [x1, z1], [x0, z1]].forEach(([x, z]) => out.push(x, z, 0, 0, 1, x, z, 9000, 0, 1));
    ranges.posts = [start, 8];
    return {verts: new Float32Array(out), ranges};
  }
  /** 강수 커튼: tp>=0.5mm 격자점마다 교차 사각형 2장 (7 float/정점) */
  function buildRain(tp, meta, dem, t2m) {
    const out = [];
    if (!tp || !meta) return {verts: new Float32Array(0), count: 0, cells: 0};
    const dLon = (meta.lon1 - meta.lon0) / (meta.nx - 1), dLat = (meta.lat0 - meta.lat1) / (meta.ny - 1), hw = dLon * 0.5, hh = dLat * 0.5;
    let cells = 0;
    for (let j = 0; j < meta.ny; j++) for (let i = 0; i < meta.nx; i++) {
      const v = tp[j * meta.nx + i];
      if (!(v >= RAIN_MIN_MM)) continue;
      cells++;
      const lon = meta.lon0 + i * dLon, lat = meta.lat0 - j * dLat;
      const inten = Math.min(1, 0.3 + 0.7 * Math.log(v / RAIN_MIN_MM) / Math.log(60));
      const tk = t2m ? t2m[j * meta.nx + i] : NaN, snow = Number.isFinite(tk) && tk <= 0.5 ? 1 : 0;
      for (const [ax, az, bx, bz] of [[lon - hw, lat, lon + hw, lat], [lon, lat - hh, lon, lat + hh]]) {
        const ea = Math.max(0, sampleDem(dem, ax, az) || 0), eb = Math.max(0, sampleDem(dem, bx, bz) || 0);
        const A = [lonToX(ax), latToZ(az)], B = [lonToX(bx), latToZ(bz)];
        const V = (p, e, top, u) => out.push(p[0], p[1], e, top, inten, u, snow);
        V(A, ea, 0, 0); V(A, ea, 1, 0); V(B, eb, 0, 1); V(B, eb, 0, 1); V(A, ea, 1, 0); V(B, eb, 1, 1);
      }
    }
    return {verts: new Float32Array(out), count: out.length / 7, cells};
  }

  // ── 런타임(브라우저) ──
  const S = {
    mounted: false, active: false, mf: null, root: null, staging: false, scenario: 'real',
    dem: null, coast: null, demErr: null,
    model: null, runs: [], run: null, steps: [], stepIdx: 0,
    surf: 'dswrf', ex: 2,
    layers: {high: true, mid: true, low: true, rain: true, relief: true, coast: true, wind: false},
    frame: null, frameToken: 0, loading: false, note: '',
    cam: null, camAnim: null, pin: null,
    gl: null, glr: null, raf: 0, dirty: true, lastT: 0, time: 0,
    playTimer: 0, particles: [], snowCache: new Map(), monsoon: null, el: {}
  };

  function $(id) { return host.document.getElementById(id); }

  function camFromView(v) {
    return {yaw: v.yaw, pitch: v.pitch, dist: v.dist, tx: v.target[0], tyKm: v.target[1], tz: v.target[2]};
  }
  function camEye(c, ex) {
    const ty = heightY(c.tyKm * 1000, ex);
    return {eye: [c.tx + c.dist * Math.cos(c.pitch) * Math.sin(c.yaw), ty + c.dist * Math.sin(c.pitch), c.tz + c.dist * Math.cos(c.pitch) * Math.cos(c.yaw)], at: [c.tx, ty, c.tz]};
  }
  function viewProj(c, ex, aspect) {
    const {eye, at} = camEye(c, ex);
    return M4.multiply(M4.perspective(40 * Math.PI / 180, aspect, 0.05, 200), M4.lookAt(eye, at, [0, 1, 0]));
  }

  // ── UI ──
  function layerChip(key, label, checked) {
    return `<label class="w3d-chip" data-layer="${key}"><input type="checkbox" id="w3dL_${key}"${checked ? ' checked' : ''}><span>${label}</span></label>`;
  }
  function buildUI(root) {
    S.staging = isStaging(host.document);
    root.innerHTML =
      `<div class="w3d-head"><h2>3D 기상장 <span class="w3d-beta">α</span></h2>` +
      `<p class="w3d-sub">한반도 실측 지형(DEM) 위에 수치모델 층별 운량·일사량·2m 기온·강수를 입체로 표출합니다.</p></div>` +
      stagingBarHTML(S.staging, S.scenario) +
      `<div class="w3d-controls">` +
      `<div class="w3d-grp"><span class="w3d-lab">모델</span><div class="w3d-seg" id="w3dModels">${MODELS.map(m => `<button type="button" data-model="${m}" disabled>${m}</button>`).join('')}</div>` +
      `<select id="w3dRun" aria-label="런 선택" disabled></select></div>` +
      `<div class="w3d-grp"><span class="w3d-lab">지표</span><div class="w3d-seg" id="w3dSurf">` +
      `<button type="button" data-surf="dswrf" class="on">일사량</button><button type="button" data-surf="t2m">2m 기온</button><button type="button" data-surf="dem">지형 DEM</button></div></div>` +
      `<div class="w3d-grp w3d-time"><button type="button" id="w3dPrev" aria-label="이전 시각">◀</button>` +
      `<input type="range" id="w3dStep" min="0" max="0" value="0" aria-label="예보 시각">` +
      `<button type="button" id="w3dNext" aria-label="다음 시각">▶</button><button type="button" id="w3dPlay" class="w3d-play">▶ 자동재생</button>` +
      `<span id="w3dTime" class="w3d-timelab">—</span></div>` +
      `<div class="w3d-grp w3d-layers" id="w3dLayers">` +
      layerChip('high', '상층운', true) + layerChip('mid', '중층운', true) + layerChip('low', '하층운', true) +
      layerChip('rain', '강수', true) + layerChip('relief', '지형 기복', true) + layerChip('coast', '해안선·도시', true) +
      `<label class="w3d-chip" data-layer="wind"><input type="checkbox" id="w3dL_wind" disabled><span id="w3dWindLab">바람 유선 (10m 바람 격자 추가 예정)</span></label></div>` +
      `<div class="w3d-grp"><span class="w3d-lab">고도 과장</span><input type="range" id="w3dEx" min="1" max="4" step="0.5" value="2" aria-label="고도 과장">` +
      `<output id="w3dExOut">2×</output></div>` +
      `<div class="w3d-grp"><span class="w3d-lab">시점</span><div class="w3d-seg" id="w3dViews">` +
      Object.entries(VIEWS).map(([k, v]) => `<button type="button" data-view="${k}"${k === 'default' ? ' class="on"' : ''}>${v.label}</button>`).join('') +
      `</div></div></div>` +
      `<div class="w3d-stage" id="w3dStage">` +
      `<canvas id="w3dGL" class="w3d-gl" role="img" aria-label="한반도 3D 기상장"></canvas>` +
      `<canvas id="w3dHud" class="w3d-hud" aria-hidden="true"></canvas>` +
      `<div id="w3dStatus" class="w3d-status" role="status">3D 장면을 준비하는 중…</div>` +
      `<div id="w3dReadout" class="w3d-readout" hidden></div>` +
      `<div id="w3dLegend" class="w3d-legend"></div>` +
      `<div class="w3d-hint">드래그 회전 · 휠/핀치 확대 · 우클릭/두 손가락 이동 · 탭/클릭 지점값</div></div>` +
      `<p class="w3d-note" id="w3dNote"></p>`;
    ['Models', 'Run', 'Surf', 'Prev', 'Step', 'Next', 'Play', 'Time', 'Layers', 'Ex', 'ExOut', 'Views', 'Stage', 'GL', 'Hud',
      'Status', 'Readout', 'Legend', 'Note', 'StagingBar'].forEach(k => { S.el[k] = $('w3d' + k); });
    bindUI();
  }

  function setStatus(text, isError) {
    const n = S.el.Status; if (!n) return;
    n.hidden = !text; n.textContent = text || ''; n.classList.toggle('err', !!isError);
  }

  function bindUI() {
    const E = S.el;
    E.Models.addEventListener('click', ev => {
      const b = ev.target.closest('button[data-model]'); if (!b || b.disabled) return;
      selectModel(b.dataset.model);
    });
    E.Run.addEventListener('change', () => { const r = S.runs.find(x => x.run === E.Run.value); if (r) selectRun(r, true); });
    E.Surf.addEventListener('click', ev => {
      const b = ev.target.closest('button[data-surf]'); if (!b) return;
      S.surf = b.dataset.surf; E.Surf.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
      uploadSurface(); renderLegend(); requestRender();
    });
    E.Prev.addEventListener('click', () => stepBy(-1));
    E.Next.addEventListener('click', () => stepBy(1));
    E.Step.addEventListener('input', () => { S.stepIdx = +E.Step.value; loadFrame(); });
    E.Play.addEventListener('click', () => (S.playTimer ? stopPlay() : startPlay()));
    E.Layers.addEventListener('change', ev => {
      const key = ev.target.id && ev.target.id.replace('w3dL_', ''); if (!(key in S.layers)) return;
      S.layers[key] = ev.target.checked;
      if (key === 'wind') resetParticles();
      renderLegend(); requestRender();
    });
    E.Ex.addEventListener('input', () => { S.ex = +E.Ex.value; E.ExOut.textContent = S.ex + '×'; requestRender(); });
    E.Views.addEventListener('click', ev => {
      const b = ev.target.closest('button[data-view]'); if (!b) return;
      E.Views.querySelectorAll('button').forEach(x => x.classList.toggle('on', x === b));
      animateCamera(camFromView(VIEWS[b.dataset.view]));
    });
    if (E.StagingBar) E.StagingBar.addEventListener('click', ev => {
      const b = ev.target.closest('button[data-scn]'); if (!b) return;
      setScenario(b.dataset.scn);
    });
    E.Readout.addEventListener('click', ev => { if (ev.target.closest('.w3d-close')) { S.pin = null; E.Readout.hidden = true; requestRender(); } });
  }

  // ── 시나리오 ──
  function setScenario(name) {
    if (!S.gl || S.contextLost) return;
    S.scenario = resolveScenario(isStaging(host.document), name);
    if (S.el.StagingBar) S.el.StagingBar.querySelectorAll('button[data-scn]').forEach(b => {
      const on = b.dataset.scn === S.scenario; b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on));
    });
    stopPlay();
    if (S.scenario !== 'real') { for (const k of Object.keys(S.layers)) S.layers[k] = true; }
    if (S.scenario === 'snow') { S.steps = SNOW_STEPS.slice(); S.stepIdx = 1; }   // +3h = 12시 KST (저일사 대비가 잘 보이는 낮)
    else if (S.run) { S.steps = stepsOf(S.run.entry); S.stepIdx = pickInitialStepIndex(S.run.run, S.run.entry, S.steps, S.surf, Date.now()); }
    else { S.steps = []; S.stepIdx = 0; }
    syncControls(); resetParticles(); loadFrame();
  }

  // ── 모델/런/스텝 ──
  function setManifest(mf) {
    if (mf) S.mf = mf;
    if (S.active && S.mf && !S.run && S.dem && S.gl && !S.contextLost) initRunSelection();
  }
  function initRunSelection() {
    const r = pickDefaultRun(S.mf);
    if (!r) { S.note = '표출 가능한 격자 런이 없습니다 (모든 런의 grids가 비어 있음).'; syncControls(); loadFrame(); return; }
    S.model = r.model; S.runs = listRuns(S.mf, r.model); selectRun(r, false);
  }
  function selectModel(m) {
    if (!S.gl || S.contextLost) return;
    const runs = listRuns(S.mf, m); if (!runs.length) return;
    S.model = m; S.runs = runs; selectRun(runs[0], true);
  }
  function selectRun(r, keepTime) {
    const prevEpoch = S.run && S.steps.length ? runEpoch(S.run.run) + S.steps[S.stepIdx] * 3600e3 : null;
    S.run = r; S.steps = stepsOf(r.entry);
    S.stepIdx = (keepTime && prevEpoch !== null)
      ? nearestStepIndex(r.run, S.steps, prevEpoch)
      : pickInitialStepIndex(r.run, r.entry, S.steps, S.surf, Date.now());
    S.note = hasField(r.entry, 'cloud3') ? '' : `${r.model} ${fmtRun(r.run)} 런에는 층별 운량(cloud3) 격자가 없어 구름층을 표시하지 않습니다.`;
    if (S.scenario === 'snow') { S.steps = SNOW_STEPS.slice(); S.stepIdx = Math.min(S.stepIdx, S.steps.length - 1); }
    syncControls(); loadFrame();
  }
  function stepBy(d) {
    if (!S.steps.length || !S.gl || S.contextLost) return;
    S.stepIdx = (S.stepIdx + d + S.steps.length) % S.steps.length; S.el.Step.value = S.stepIdx; loadFrame();
  }
  function startPlay() {
    if (!S.steps.length || S.playTimer || !S.gl || S.contextLost || !S.glr) return;
    S.el.Play.classList.add('on'); S.el.Play.textContent = '⏸ 정지';
    S.playTimer = host.setInterval(() => { if (!S.loading) stepBy(1); }, 1300);
  }
  function stopPlay() {
    if (S.playTimer) host.clearInterval(S.playTimer);
    S.playTimer = 0;
    if (S.el.Play) { S.el.Play.classList.remove('on'); S.el.Play.textContent = '▶ 자동재생'; }
  }
  function windAvailable() {
    if (S.scenario !== 'real') return true;
    return !!(S.run && hasField(S.run.entry, 'wind10'));
  }
  function cloudAvailable() { return S.scenario === 'snow' || !!(S.run && hasField(S.run.entry, 'cloud3')); }

  function syncControls() {
    const E = S.el, dev = S.scenario === 'snow';
    E.Models.querySelectorAll('button').forEach(b => {
      const ok = !dev && listRuns(S.mf, b.dataset.model).length > 0;
      b.disabled = !ok; b.classList.toggle('on', b.dataset.model === S.model && !dev);
      b.title = ok ? '' : (dev ? 'Dev 예시 표출 중' : '표출 가능한 격자 런 없음');
    });
    E.Run.textContent = '';
    for (const r of S.runs) {
      const opt = host.document.createElement('option');
      opt.value = r.run; opt.textContent = `${fmtRun(r.run)} 런`;
      E.Run.appendChild(opt);
    }
    if (S.run) E.Run.value = S.run.run;
    E.Run.disabled = dev || S.runs.length < 2;
    E.Step.max = String(Math.max(0, S.steps.length - 1)); E.Step.value = String(S.stepIdx);
    [E.Prev, E.Next, E.Play, E.Step].forEach(x => { x.disabled = !S.steps.length; });
    const wOk = windAvailable(), wBox = $('w3dL_wind');
    if (!wOk) S.layers.wind = false;
    wBox.disabled = !wOk; wBox.checked = S.layers.wind;
    $('w3dWindLab').textContent = wOk ? (S.scenario === 'real' ? '바람 유선' : '바람 유선 (Dev 예시)') : '바람 유선 (10m 바람 격자 추가 예정)';
    wBox.closest('.w3d-chip').classList.toggle('disabled', !wOk);
    const cOk = cloudAvailable();
    for (const k of ['high', 'mid', 'low']) {
      const box = $('w3dL_' + k); box.checked = S.layers[k]; box.disabled = !cOk;
      box.closest('.w3d-chip').classList.toggle('disabled', !cOk);
      box.closest('.w3d-chip').title = cOk ? '' : '이 런에는 층별 운량(cloud3) 격자가 없습니다';
    }
    for (const k of ['rain', 'relief', 'coast']) $('w3dL_' + k).checked = S.layers[k];
    updateTimeLabel(); renderNote(); renderLegend();
  }
  function updateTimeLabel() {
    const E = S.el; if (!E.Time) return;
    if (!S.steps.length) { E.Time.textContent = '—'; return; }
    const step = S.steps[S.stepIdx];
    if (S.scenario === 'snow') { E.Time.textContent = `Dev 예시 · ${String((step + 9) % 24).padStart(2, '0')}시 KST (+${step}h)`; return; }
    E.Time.textContent = `${validKST(S.run.run, step)} · ${S.run.model} ${fmtRun(S.run.run)} +${step}h`;
  }
  function renderNote() {
    const parts = [];
    if (S.scenario === 'wind') parts.push('Dev 미리보기: 실제 NWP 위에 예시 북서계절풍 유선을 얹었습니다 (운영 미표시).');
    if (S.scenario === 'snow') parts.push('Dev 미리보기: 폭설·저일사 복합 예시 자료입니다. 실제 예보가 아닙니다 (운영 미표시).');
    if (S.scenario !== 'snow' && S.note) parts.push(S.note);
    if (S.frame && S.frame.missing && S.frame.missing.length) parts.push(`이 시각 결측: ${S.frame.missing.join(', ')} (회색/미표시)`);
    if (S.scenario === 'real' && !windAvailable()) parts.push('바람 유선은 10m 바람 격자(wind10) 발행 후 실데이터로 표시됩니다.');
    if (S.el.Note) S.el.Note.textContent = parts.join(' · ');
  }

  // ── 자료 로딩 ──
  async function loadAssets() {
    const [demRes, coastRes] = await Promise.all([host.fetch('korea-dem.json?v=1'), host.fetch('surface-coast.json?v=1')]);
    if (!demRes.ok) throw new Error('지형 자료 수신 실패');
    const dem = await demRes.json();
    if (!dem || dem.nx * dem.ny !== (dem.elev || []).length) throw new Error('지형 자료 형식 오류');
    dem.elev = Float32Array.from(dem.elev);
    S.dem = dem;
    S.coast = coastRes.ok ? await coastRes.json() : {features: []};
  }
  const FIELD_NAME = {cloud3: '층별 운량', dswrf: '일사량', t2m: '2m 기온', tp: '강수', wind10: '10m 바람'};
  async function loadFrame() {
    if (!S.gl || S.contextLost) return;
    const token = ++S.frameToken; S.loading = true; updateTimeLabel();
    if (S.el.Step) S.el.Step.value = String(S.stepIdx);
    try {
      let frame;
      if (S.scenario === 'snow') {
        const step = S.steps[S.stepIdx];
        if (!S.snowCache.has(step)) S.snowCache.set(step, snowScenario(S.dem, step));
        const d = S.snowCache.get(step);
        frame = {dev: true, metas: {cloud3: d.meta, dswrf: d.meta, t2m: d.meta, tp: d.meta, wind10: d.meta},
          cloud3: d.cloud3, dswrf: d.dswrf, t2m: d.t2m, tp: d.tp, wind10: d.wind10, missing: []};
      } else if (S.run && S.steps.length) {
        const step = S.steps[S.stepIdx], SG = host.SurfaceGrid;
        if (!SG || typeof SG.readFrame !== 'function') throw new Error('격자 해석 모듈 없음');
        setStatus('격자 자료를 불러오는 중…');
        const metas = {}, missing = [];
        const vals = await Promise.all(FIELDS.map(async f => {
          const m = S.run.entry.grids && S.run.entry.grids[f] && S.run.entry.grids[f][String(step)];
          if (!m || (m.channels || 1) !== FIELD_CHANNELS[f]) {
            // wind10 미발행·cloud3 없는 모델은 안내문으로 따로 표시. 그 외는 이 시각의 결측.
            const silent = f === 'wind10' || (f === 'cloud3' && !hasField(S.run.entry, 'cloud3'));
            if (!silent) missing.push(FIELD_NAME[f]);
            return null;
          }
          try { const v = await SG.readFrame(m); metas[f] = m; return v; } catch (e) { missing.push(FIELD_NAME[f]); return null; }
        }));
        frame = {dev: false, metas, missing};
        FIELDS.forEach((f, i) => { frame[f] = vals[i]; });
        if (S.scenario === 'wind') {
          if (!S.monsoon) S.monsoon = windGrid(S.dem, Object.assign({channels: 2}, GRID_META));
          frame.wind10 = S.monsoon; frame.metas.wind10 = Object.assign({channels: 2}, GRID_META); frame.devWind = true;
        }
        const next = S.steps[S.stepIdx + 1];
        if (next !== undefined) for (const f of FIELDS) { const m = S.run.entry.grids[f] && S.run.entry.grids[f][String(next)]; if (m) SG.readFrame(m).catch(() => {}); }
      } else {
        frame = {dev: false, metas: {}, missing: []};
        if (S.scenario === 'wind') { S.monsoon = S.monsoon || windGrid(S.dem, GRID_META); frame.wind10 = S.monsoon; frame.metas.wind10 = GRID_META; frame.devWind = true; }
      }
      if (token !== S.frameToken) return;
      S.frame = frame; setStatus('');
      applyFrame();
    } catch (e) {
      if (token !== S.frameToken) return;
      setStatus('격자 자료를 표시하지 못했습니다: ' + e.message, true);
    } finally {
      if (token === S.frameToken) S.loading = false;
      updateTimeLabel(); renderNote();
    }
  }

  // ── WebGL ──
  function compile(gl, type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error('셰이더 오류: ' + gl.getShaderInfoLog(s));
    return s;
  }
  function program(gl, vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl, gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl, gl.FRAGMENT_SHADER, fs)); gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error('셰이더 연결 오류: ' + gl.getProgramInfoLog(p));
    const a = {}, u = {};
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_ATTRIBUTES); i++) { const n = gl.getActiveAttrib(p, i).name; a[n] = gl.getAttribLocation(p, n); }
    for (let i = 0; i < gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i++) { const n = gl.getActiveUniform(p, i).name; u[n] = gl.getUniformLocation(p, n); }
    return {p, a, u};
  }
  /** layout: [[attr, size, offsetFloats]] — 사용 후 disable 하도록 위치 목록 반환 */
  function bindAttrs(gl, P, buf, stride, layout) {
    gl.bindBuffer(gl.ARRAY_BUFFER, buf); const used = [];
    for (const [name, size, off] of layout) {
      const loc = P.a[name]; if (loc === undefined || loc < 0) continue;
      gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, size, gl.FLOAT, false, stride * 4, off * 4); used.push(loc);
    }
    return used;
  }
  function bindSingle(gl, P, name, buf) {
    const loc = P.a[name]; if (loc === undefined || loc < 0) return [];
    gl.bindBuffer(gl.ARRAY_BUFFER, buf); gl.enableVertexAttribArray(loc); gl.vertexAttribPointer(loc, 1, gl.FLOAT, false, 0, 0); return [loc];
  }
  const unbind = (gl, locs) => locs.forEach(l => gl.disableVertexAttribArray(l));

  function initGL() {
    const c = S.el.GL, opts = {alpha: true, antialias: true, premultipliedAlpha: true, preserveDrawingBuffer: false, powerPreference: 'default'};
    let gl = null;
    try { gl = c.getContext('webgl2', opts) || c.getContext('webgl', opts) || c.getContext('experimental-webgl', opts); } catch (e) { gl = null; }
    if (!gl) return false;
    S.gl = gl; S.glVersion = (typeof host.WebGL2RenderingContext !== 'undefined' && gl instanceof host.WebGL2RenderingContext) ? 2 : 1;
    createResources();
    return true;
  }
  function createResources() {
    const gl = S.gl, R = {};
    R.terrainP = program(gl, SH.terrainVS, SH.terrainFS);
    R.cloudP = program(gl, SH.cloudVS, SH.cloudFS);
    R.rainP = program(gl, SH.rainVS, SH.rainFS);
    R.flatP = program(gl, SH.flatVS, SH.flatFS);
    const t = buildTerrain(S.dem), n = S.dem.nx * S.dem.ny;
    R.terrain = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, R.terrain); gl.bufferData(gl.ARRAY_BUFFER, t.verts, gl.STATIC_DRAW);
    R.idx = gl.createBuffer(); gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, R.idx); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, t.idx, gl.STATIC_DRAW); R.idxCount = t.idx.length;
    R.val = gl.createBuffer(); R.miss = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, R.val); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(n), gl.DYNAMIC_DRAW);
    gl.bindBuffer(gl.ARRAY_BUFFER, R.miss); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(n).fill(1), gl.DYNAMIC_DRAW);
    R.cloud = {};
    for (const L of LAYERS) { R.cloud[L.key] = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, R.cloud[L.key]); gl.bufferData(gl.ARRAY_BUFFER, new Float32Array(n), gl.DYNAMIC_DRAW); }
    R.cloudHas = {};
    const coast = buildCoast(S.coast, S.dem); R.coast = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, R.coast); gl.bufferData(gl.ARRAY_BUFFER, coast, gl.STATIC_DRAW); R.coastCount = coast.length / 5;
    const skirt = buildSkirt(S.dem); R.skirt = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, R.skirt); gl.bufferData(gl.ARRAY_BUFFER, skirt, gl.STATIC_DRAW); R.skirtCount = skirt.length / 5;
    const fr = buildFrame(S.dem); R.frame = gl.createBuffer(); gl.bindBuffer(gl.ARRAY_BUFFER, R.frame); gl.bufferData(gl.ARRAY_BUFFER, fr.verts, gl.STATIC_DRAW); R.frameRanges = fr.ranges;
    R.rain = gl.createBuffer(); R.rainCount = 0;
    R.lut = {};
    for (const k of Object.keys(SURF)) {
      const tex = gl.createTexture(); gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 256, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, buildLut(SURF[k]));
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE); gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      R.lut[k] = tex;
    }
    S.glr = R;
  }

  function uploadSurface() {
    const gl = S.gl, R = S.glr; if (!gl || !R || !S.dem) return;
    const n = S.dem.nx * S.dem.ny, val = new Float32Array(n), miss = new Float32Array(n);
    const f = S.frame, key = S.surf;
    if (key !== 'dem') {
      const src = f && f[key] ? resampleToDem(f[key], f.metas[key], S.dem) : null;
      for (let k = 0; k < n; k++) { const v = src ? src[k] : NaN; if (Number.isFinite(v)) val[k] = v; else miss[k] = 1; }
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, R.val); gl.bufferSubData(gl.ARRAY_BUFFER, 0, val);
    gl.bindBuffer(gl.ARRAY_BUFFER, R.miss); gl.bufferSubData(gl.ARRAY_BUFFER, 0, miss);
  }
  function applyFrame() {
    const gl = S.gl, R = S.glr, f = S.frame;
    if (gl && R && f) {
      uploadSurface();
      const n = S.dem.nx * S.dem.ny;
      for (const L of LAYERS) {
        const a = new Float32Array(n);
        R.cloudHas[L.key] = false;
        if (f.cloud3) {
          const r = resampleToDem(f.cloud3, f.metas.cloud3, S.dem, L.ch);
          for (let k = 0; k < n; k++) { const v = r[k]; a[k] = Number.isFinite(v) ? Math.max(0, Math.min(100, v)) : 0; if (a[k] >= CLOUD_MIN_PCT) R.cloudHas[L.key] = true; }
        }
        gl.bindBuffer(gl.ARRAY_BUFFER, R.cloud[L.key]); gl.bufferSubData(gl.ARRAY_BUFFER, 0, a);
      }
      const rain = buildRain(f.tp, f.metas.tp, S.dem, f.t2m);
      gl.bindBuffer(gl.ARRAY_BUFFER, R.rain); gl.bufferData(gl.ARRAY_BUFFER, rain.verts.length ? rain.verts : new Float32Array(7), gl.DYNAMIC_DRAW);
      R.rainCount = rain.count; S.rainCells = rain.cells;
    }
    if (S.pin) updateReadout();
    syncControls();
    requestRender();
  }

  function resize() {
    const E = S.el; if (!E.Stage) return;
    const w = Math.max(1, E.Stage.clientWidth), h = Math.max(1, E.Stage.clientHeight);
    const coarse = host.matchMedia && host.matchMedia('(pointer: coarse)').matches;
    const dpr = Math.min(host.devicePixelRatio || 1, coarse ? 1.5 : 2);
    for (const c of [E.GL, E.Hud]) {
      const W = Math.round(w * dpr), H = Math.round(h * dpr);
      if (c.width !== W || c.height !== H) { c.width = W; c.height = H; }
    }
    S.view = {w, h, dpr}; requestRender();
  }

  function needsAnim() {
    if (S.camAnim) return true;
    if (S.layers.wind && windAvailable() && S.frame && S.frame.wind10) return true;
    if (S.layers.rain && S.glr && S.glr.rainCount > 0) return true;
    return false;
  }
  function requestRender() { S.dirty = true; ensureLoop(); }
  function ensureLoop() {
    if (!S.active || !S.gl || S.contextLost || !S.glr || S.raf || (host.document && host.document.hidden)) return;
    S.raf = host.requestAnimationFrame(tick);
  }
  function stopLoop() { if (S.raf) host.cancelAnimationFrame(S.raf); S.raf = 0; }
  function tick(ts) {
    S.raf = 0;
    if (!S.active || host.document.hidden || !S.gl || S.contextLost || !S.glr) return;
    const anim = needsAnim();
    // 강수 커튼만 움직일 때는 30fps 로 제한 (배터리·CPU 보호). 조작·카메라 전환·유선은 매 프레임.
    const slow = anim && !S.dirty && !S.camAnim && !(S.layers.wind && S.frame && S.frame.wind10);
    if (slow && S.lastT && ts - S.lastT < 32) { S.raf = host.requestAnimationFrame(tick); return; }
    const dt = S.lastT ? Math.min(0.05, (ts - S.lastT) / 1000) : 0.016; S.lastT = ts;
    if (S.dirty || anim) {
      S.time += dt;
      if (S.camAnim) stepCamAnim(ts);
      if (S.layers.wind) stepParticles(dt);
      draw(); S.dirty = false;
    }
    if (needsAnim()) S.raf = host.requestAnimationFrame(tick); else S.lastT = 0;
  }

  function draw() {
    const gl = S.gl, R = S.glr, V = S.view; if (!gl || !R || !V || gl.isContextLost()) return;
    const ex = S.ex, vsAtm = V_KM / 1000 * ex, vsTer = S.layers.relief ? vsAtm : 0;
    const mvp = viewProj(S.cam, ex, V.w / V.h); S.mvp = mvp;
    gl.viewport(0, 0, S.el.GL.width, S.el.GL.height);
    gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    gl.enable(gl.DEPTH_TEST); gl.depthFunc(gl.LEQUAL); gl.disable(gl.BLEND); gl.depthMask(true);

    // 지형
    let P = R.terrainP; gl.useProgram(P.p);
    let used = bindAttrs(gl, P, R.terrain, 6, [['aXZ', 2, 0], ['aElev', 1, 2], ['aGrad', 2, 3], ['aSea', 1, 5]]);
    used = used.concat(bindSingle(gl, P, 'aVal', R.val), bindSingle(gl, P, 'aMiss', R.miss));
    gl.uniformMatrix4fv(P.u.uMVP, false, mvp); gl.uniform1f(P.u.uVS, vsTer);
    gl.uniform1f(P.u.uMode, S.surf === 'dem' ? 1 : 0);
    const conf = SURF[S.surf]; gl.uniform2f(P.u.uRange, conf.min, conf.max);
    const sun = [-0.55, 0.62, 0.45], sl = Math.hypot(...sun); gl.uniform3f(P.u.uSun, sun[0] / sl, sun[1] / sl, sun[2] / sl);
    gl.activeTexture(gl.TEXTURE0); gl.bindTexture(gl.TEXTURE_2D, R.lut[S.surf]); gl.uniform1i(P.u.uLut, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, R.idx); gl.drawElements(gl.TRIANGLES, R.idxCount, gl.UNSIGNED_SHORT, 0);
    unbind(gl, used);

    // 측면
    P = R.flatP; gl.useProgram(P.p);
    used = bindAttrs(gl, P, R.skirt, 5, [['aXZ', 2, 0], ['aElev', 1, 2], ['aBase', 1, 3], ['aShade', 1, 4]]);
    gl.uniformMatrix4fv(P.u.uMVP, false, mvp); gl.uniform1f(P.u.uVS, vsTer); gl.uniform1f(P.u.uLift, 0); gl.uniform1f(P.u.uBaseY, -0.12);
    gl.uniform4f(P.u.uColor, 0.24, 0.29, 0.35, 1); gl.drawArrays(gl.TRIANGLES, 0, R.skirtCount); unbind(gl, used);

    gl.enable(gl.BLEND); gl.blendFuncSeparate(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA, gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.depthMask(false);
    // 해안선·경계
    if (S.layers.coast && R.coastCount) {
      used = bindAttrs(gl, P, R.coast, 5, [['aXZ', 2, 0], ['aElev', 1, 2], ['aBase', 1, 3], ['aShade', 1, 4]]);
      gl.uniform1f(P.u.uVS, vsTer); gl.uniform1f(P.u.uLift, 0.006);
      gl.uniform4f(P.u.uColor, 0.08, 0.11, 0.16, 0.9); gl.drawArrays(gl.LINES, 0, R.coastCount); unbind(gl, used);
    }
    // 고도 기준 상자
    used = bindAttrs(gl, P, R.frame, 5, [['aXZ', 2, 0], ['aElev', 1, 2], ['aBase', 1, 3], ['aShade', 1, 4]]);
    gl.uniform1f(P.u.uVS, vsAtm); gl.uniform1f(P.u.uLift, 0);
    gl.uniform4f(P.u.uColor, 0.85, 0.9, 1, 0.22); gl.drawArrays(gl.LINES, R.frameRanges.posts[0], R.frameRanges.posts[1]);
    const cOk = cloudAvailable();
    for (const L of LAYERS) if (S.layers[L.key] && cOk) {
      gl.uniform4f(P.u.uColor, L.color[0], L.color[1], L.color[2], 0.45); gl.drawArrays(gl.LINES, R.frameRanges[L.key][0], R.frameRanges[L.key][1]);
    }
    unbind(gl, used);

    // 강수 커튼
    if (S.layers.rain && R.rainCount) {
      P = R.rainP; gl.useProgram(P.p); gl.disable(gl.CULL_FACE);
      used = bindAttrs(gl, P, R.rain, 7, [['aXZ', 2, 0], ['aElev', 1, 2], ['aTop', 1, 3], ['aI', 1, 4], ['aU', 1, 5], ['aSnow', 1, 6]]);
      gl.uniformMatrix4fv(P.u.uMVP, false, mvp); gl.uniform1f(P.u.uVS, vsTer); gl.uniform1f(P.u.uTopY, heightY(1500, ex));
      gl.uniform1f(P.u.uTime, S.time); gl.drawArrays(gl.TRIANGLES, 0, R.rainCount); unbind(gl, used);
    }
    // 구름층: 카메라에서 먼 판부터
    if (cOk) {
      P = R.cloudP; gl.useProgram(P.p);
      const eyeY = camEye(S.cam, ex).eye[1], slices = [];
      for (const L of LAYERS) if (S.layers[L.key] && R.cloudHas[L.key]) for (const [dk, op] of L.slices) {
        const y = heightY((L.km + dk) * 1000, ex); slices.push({L, y, op, d: Math.abs(eyeY - y)});
      }
      slices.sort((a, b) => b.d - a.d);
      if (slices.length) {
        gl.uniformMatrix4fv(P.u.uMVP, false, mvp);
        gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, R.idx);
        for (const s of slices) {
          used = bindAttrs(gl, P, R.terrain, 6, [['aXZ', 2, 0]]).concat(bindSingle(gl, P, 'aA', R.cloud[s.L.key]));
          gl.uniform1f(P.u.uY, s.y); gl.uniform3f(P.u.uColor, ...s.L.color); gl.uniform1f(P.u.uOpacity, s.op);
          gl.uniform1f(P.u.uSeed, s.L.ch * 2.1 + s.y * 3.0);
          gl.drawElements(gl.TRIANGLES, R.idxCount, gl.UNSIGNED_SHORT, 0); unbind(gl, used);
        }
      }
    }
    gl.depthMask(true); gl.disable(gl.BLEND);
    drawHud(mvp);
  }

  // ── HUD ──
  function terrainY(lon, lat) { return S.layers.relief ? heightY(sampleDemTri(S.dem, lon, lat), S.ex) : 0; }
  function drawHud(mvp) {
    const c = S.el.Hud, V = S.view, ctx = c.getContext('2d'); if (!ctx) return;
    ctx.setTransform(V.dpr, 0, 0, V.dpr, 0, 0); ctx.clearRect(0, 0, V.w, V.h);
    const P = (lon, lat, y) => project(mvp, [lonToX(lon), y, latToZ(lat)], V.w, V.h);
    // 바람 유선
    if (S.layers.wind && S.frame && S.frame.wind10 && windAvailable()) {
      ctx.lineCap = 'round'; ctx.lineJoin = 'round';
      const buckets = [[], [], [], []];
      for (const p of S.particles) {
        if (p.trail.length < 4) continue;
        const b = p.speed < 5 ? 0 : p.speed < 9 ? 1 : p.speed < 14 ? 2 : 3; buckets[b].push(p);
      }
      const colors = ['rgba(226,242,255,', 'rgba(255,255,255,', 'rgba(255,236,150,', 'rgba(255,176,96,'];
      buckets.forEach((list, b) => {
        for (let seg = 0; seg < 3; seg++) {
          ctx.strokeStyle = colors[b] + (0.18 + seg * 0.36).toFixed(2) + ')'; ctx.lineWidth = 0.9 + seg * 0.55 + b * 0.2; ctx.beginPath();
          for (const p of list) {
            const t = p.trail, n = t.length / 3, a = Math.floor(seg * (n - 1) / 3), z = Math.floor((seg + 1) * (n - 1) / 3);
            let first = true;
            for (let q = a; q <= z; q++) {
              const s = P(t[q * 3], t[q * 3 + 1], t[q * 3 + 2]);
              if (!s.visible) { first = true; continue; }
              if (first) { ctx.moveTo(s.x, s.y); first = false; } else ctx.lineTo(s.x, s.y);
            }
          }
          ctx.stroke();
        }
      });
    }
    // 고도 축
    drawAxis(ctx, P);
    // 도시 핀
    if (S.layers.coast) {
      ctx.font = '600 12px system-ui, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif';
      ctx.textAlign = 'center'; ctx.textBaseline = 'bottom';
      for (const [name, lon, lat, dx = 0] of CITIES) {
        const s = P(lon, lat, terrainY(lon, lat)); if (!s.visible) continue;
        ctx.strokeStyle = 'rgba(15,23,42,.85)'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x, s.y - 14); ctx.stroke();
        ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(s.x, s.y - 16, 3.2, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(15,23,42,.8)'; ctx.strokeText(name, s.x + dx, s.y - 21);
        ctx.fillStyle = '#fff'; ctx.fillText(name, s.x + dx, s.y - 21);
      }
    }
    // 클릭 지점 핀
    if (S.pin) {
      const s = P(S.pin.lon, S.pin.lat, terrainY(S.pin.lon, S.pin.lat));
      if (s.visible) {
        ctx.strokeStyle = '#0f172a'; ctx.lineWidth = 2; ctx.beginPath(); ctx.moveTo(s.x, s.y); ctx.lineTo(s.x, s.y - 26); ctx.stroke();
        ctx.fillStyle = '#ef4444'; ctx.beginPath(); ctx.arc(s.x, s.y - 30, 6, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(s.x, s.y - 30, 2, 0, Math.PI * 2); ctx.fill();
      }
    }
  }
  function drawAxis(ctx, P) {
    const d = S.dem, corners = [[d.lon0, d.lat1], [d.lon1, d.lat1], [d.lon0, d.lat0], [d.lon1, d.lat0]];
    let best = null;
    for (const [lon, lat] of corners) { const s = P(lon, lat, 0); if (s.visible && (!best || s.x < best.s.x)) best = {lon, lat, s}; }
    if (!best) return;
    const ticks = [[0, '지표'], [1.5, '1.5km 하층'], [4.5, '4.5km 중층'], [9, '9km 상층']];
    const pts = ticks.map(([km]) => P(best.lon, best.lat, heightY(km * 1000, S.ex)));
    if (pts.some(p => !p.visible) || Math.hypot(pts[3].x - pts[0].x, pts[3].y - pts[0].y) < 40) return;
    ctx.strokeStyle = 'rgba(255,255,255,.85)'; ctx.lineWidth = 1.5; ctx.beginPath(); ctx.moveTo(pts[0].x, pts[0].y); ctx.lineTo(pts[3].x, pts[3].y); ctx.stroke();
    ctx.font = '600 11px system-ui, -apple-system, "Apple SD Gothic Neo", "Malgun Gothic", sans-serif'; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    let lastY = Infinity;
    ticks.forEach(([, label], i) => {
      const p = pts[i]; ctx.beginPath(); ctx.moveTo(p.x - 5, p.y); ctx.lineTo(p.x + 5, p.y); ctx.stroke();
      const x = Math.max(4, p.x + 8), y = Math.min(p.y, lastY - 13); lastY = y;   // 라벨 겹침 방지
      ctx.lineWidth = 3; ctx.strokeStyle = 'rgba(15,23,42,.75)'; ctx.strokeText(label, x, y);
      ctx.fillStyle = '#fff'; ctx.fillText(label, x, y); ctx.strokeStyle = 'rgba(255,255,255,.85)'; ctx.lineWidth = 1.5;
    });
  }

  // ── 유선 입자 ──
  const TRAIL = 26, K_VIS = 0.07;
  function particleCount() { return S.view && S.view.w < 700 ? 420 : 750; }
  function windAt(lon, lat) {
    const f = S.frame; if (!f || !f.wind10) return null;
    const m = f.metas.wind10, u = sampleGrid(f.wind10, m, lon, lat, 0), v = sampleGrid(f.wind10, m, lon, lat, 1);
    return Number.isFinite(u) && Number.isFinite(v) ? [u, v] : null;
  }
  function spawn(p) {
    const d = S.dem;
    p.lon = d.lon0 + 0.2 + Math.random() * (d.lon1 - d.lon0 - 0.4); p.lat = d.lat1 + 0.2 + Math.random() * (d.lat0 - d.lat1 - 0.4);
    p.age = 0; p.life = 2.5 + Math.random() * 3; p.trail = []; p.speed = 0;
  }
  function resetParticles() {
    S.particles = [];
    if (!S.dem) return;
    for (let i = 0; i < particleCount(); i++) { const p = {}; spawn(p); p.age = Math.random() * p.life; S.particles.push(p); }
  }
  function stepParticles(dt) {
    if (!S.dem || !S.frame || !S.frame.wind10) return;
    if (S.particles.length !== particleCount()) resetParticles();
    const d = S.dem;
    for (const p of S.particles) {
      p.age += dt;
      const w = windAt(p.lon, p.lat);
      if (!w || p.age > p.life || !inBounds(d, p.lon, p.lat)) { spawn(p); continue; }
      [p.lon, p.lat] = advect(p.lon, p.lat, w[0], w[1], dt, K_VIS); p.speed = Math.hypot(w[0], w[1]);
      p.trail.push(p.lon, p.lat, streamlineY(d, p.lon, p.lat, S.ex, S.layers.relief));
      if (p.trail.length > TRAIL * 3) p.trail.splice(0, 3);
    }
  }

  // ── 카메라 조작 ──
  function clampCam(c) {
    c.pitch = Math.max(0.05, Math.min(1.553, c.pitch)); c.dist = Math.max(3.5, Math.min(42, c.dist));
    c.tx = Math.max(-6.5, Math.min(6.5, c.tx)); c.tz = Math.max(-7, Math.min(7, c.tz));
  }
  function animateCamera(to) {
    const from = Object.assign({}, S.cam);
    let dy = to.yaw - from.yaw; while (dy > Math.PI) dy -= 2 * Math.PI; while (dy < -Math.PI) dy += 2 * Math.PI;
    S.camAnim = {from, to: Object.assign({}, to, {yaw: from.yaw + dy}), t0: 0}; requestRender();
  }
  function stepCamAnim(ts) {
    const A = S.camAnim; if (!A.t0) A.t0 = ts;
    const t = Math.min(1, (ts - A.t0) / 650), e = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    for (const k of ['yaw', 'pitch', 'dist', 'tx', 'tyKm', 'tz']) S.cam[k] = A.from[k] + (A.to[k] - A.from[k]) * e;
    if (t >= 1) S.camAnim = null;
  }
  function clearViewButtons() { S.el.Views.querySelectorAll('button').forEach(x => x.classList.remove('on')); }
  function bindPointer() {
    const c = S.el.GL, ptrs = new Map(); let g = null;
    c.addEventListener('contextmenu', e => e.preventDefault());
    c.addEventListener('pointerdown', e => {
      try { c.setPointerCapture(e.pointerId); } catch (err) { /* 무시 */ }
      ptrs.set(e.pointerId, {x: e.clientX, y: e.clientY});
      if (ptrs.size === 1) g = {sx: e.clientX, sy: e.clientY, t: performance.now(), multi: false, pan: e.button === 2 || e.shiftKey || e.ctrlKey || e.metaKey};
      else if (g) g.multi = true;
      S.camAnim = null;
    });
    c.addEventListener('pointermove', e => {
      const prev = ptrs.get(e.pointerId); if (!prev || !g) return;
      const cam = S.cam;
      if (ptrs.size === 1) {
        const dx = e.clientX - prev.x, dy = e.clientY - prev.y;
        if (g.pan) pan(dx, dy); else { cam.yaw -= dx * 0.006; cam.pitch += dy * 0.005; }
        clearViewButtons();
      } else if (ptrs.size >= 2) {
        const others = [...ptrs.entries()].filter(([id]) => id !== e.pointerId).map(([, p]) => p), o = others[0];
        const d0 = Math.hypot(prev.x - o.x, prev.y - o.y), d1 = Math.hypot(e.clientX - o.x, e.clientY - o.y);
        if (d0 > 4 && d1 > 4) cam.dist *= d0 / d1;
        pan((e.clientX - prev.x) / 2, (e.clientY - prev.y) / 2); clearViewButtons();
      }
      prev.x = e.clientX; prev.y = e.clientY; clampCam(cam); requestRender();
    });
    const end = e => {
      if (!ptrs.has(e.pointerId)) return;
      ptrs.delete(e.pointerId);
      if (g && ptrs.size === 0) {
        const moved = Math.hypot(e.clientX - g.sx, e.clientY - g.sy), dt = performance.now() - g.t;
        if (e.type === 'pointerup' && !g.multi && !g.pan && moved < 6 && dt < 600) pickAt(e);
        g = null;
      }
    };
    c.addEventListener('pointerup', end); c.addEventListener('pointercancel', end); c.addEventListener('lostpointercapture', end);
    S.clearPointers = () => { ptrs.clear(); g = null; };
    c.addEventListener('wheel', e => {
      e.preventDefault(); S.camAnim = null;
      S.cam.dist *= Math.exp(Math.max(-1, Math.min(1, e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)))); clampCam(S.cam); requestRender();
    }, {passive: false});
  }
  function pan(dx, dy) {
    const c = S.cam, s = c.dist * 0.0016, cy = Math.cos(c.yaw), sy = Math.sin(c.yaw);
    c.tx -= cy * dx * s; c.tz -= -sy * dx * s;          // 오른쪽 벡터 (cos, 0, -sin)
    c.tx += -sy * dy * s; c.tz += -cy * dy * s;         // 수평 전방 (-sin, 0, -cos)
  }
  function pickAt(e) {
    if (!S.mvp || !S.view || !S.dem) return;
    const box = S.el.GL.getBoundingClientRect(), inv = M4.invert(S.mvp); if (!inv) return;
    const ray = screenRay(inv, e.clientX - box.left, e.clientY - box.top, S.view.w, S.view.h), d = S.dem;
    const hit = intersectHeightfield(ray, (x, z) => {
      const lon = xToLon(x), lat = zToLat(z);
      return inBounds(d, lon, lat) ? terrainY(lon, lat) : null;
    }, Math.min(ray.far, S.cam.dist * 3 + 10), 0.008);
    if (!hit) return;
    S.pin = {lon: xToLon(hit[0]), lat: zToLat(hit[2])}; updateReadout(); requestRender();
  }
  /** 지점값 (순수: 테스트 대상) */
  function pointValues(frame, dem, lon, lat) {
    const g = (f, ch = 0) => frame && frame[f] ? sampleGrid(frame[f], frame.metas[f], lon, lat, ch) : NaN;
    return {elev: Math.max(0, sampleDem(dem, lon, lat) || 0), dswrf: g('dswrf'), t2m: g('t2m'),
      low: g('cloud3', 0), mid: g('cloud3', 1), high: g('cloud3', 2), tp: g('tp')};
  }
  function updateReadout() {
    const E = S.el, p = S.pin; if (!p) return;
    const v = pointValues(S.frame, S.dem, p.lon, p.lat);
    const fmt = (x, dgt, unit) => Number.isFinite(x) ? x.toFixed(dgt) + unit : '결측';
    const near = CITIES.map(([n, lo, la]) => [n, Math.hypot((lo - p.lon) * COSL, la - p.lat)]).sort((a, b) => a[1] - b[1])[0];
    const tpWin = S.frame && S.frame.metas && S.frame.metas.tp && S.frame.metas.tp.window_h;
    const tpUnit = Number.isFinite(tpWin) && tpWin > 0 ? ` mm/${tpWin}h` : ' mm';
    E.Readout.hidden = false;
    E.Readout.innerHTML =
      `<div class="w3d-ro-head"><b>${p.lat.toFixed(2)}°N ${p.lon.toFixed(2)}°E</b>${near && near[1] < 0.25 ? ` · ${near[0]} 인근` : ''}` +
      `${S.frame && S.frame.dev ? ' <span class="w3d-devtag">Dev 예시</span>' : ''}<button type="button" class="w3d-close" aria-label="지점값 닫기">×</button></div>` +
      `<dl><dt>표고</dt><dd>${Math.round(v.elev)} m</dd><dt>일사량</dt><dd>${fmt(v.dswrf, 0, ' W/m²')}</dd>` +
      `<dt>2m 기온</dt><dd>${fmt(v.t2m, 1, ' ℃')}</dd>` +
      `<dt>하/중/상층운</dt><dd>${[v.low, v.mid, v.high].map(x => fmt(x, 0, '%')).join(' / ')}</dd>` +
      `<dt>강수량</dt><dd>${fmt(v.tp, 1, tpUnit)}</dd></dl>`;
  }

  function renderLegend() {
    const E = S.el; if (!E.Legend) return;
    const conf = SURF[S.surf];
    const tpWin = S.frame && S.frame.metas && S.frame.metas.tp && S.frame.metas.tp.window_h;
    const rainLab = Number.isFinite(tpWin) && tpWin > 0 ? `강수 ≥${RAIN_MIN_MM}mm/${tpWin}h` : `강수 ≥${RAIN_MIN_MM}mm`;
    const cl = LAYERS.slice().reverse().map(L => `<span class="w3d-lg-item"><i style="background:rgb(${L.color.map(x => Math.round(x * 255)).join(',')})"></i>${L.name} ${L.km}km</span>`).join('');
    E.Legend.innerHTML =
      `<div class="w3d-lg-title">${conf.label} (${conf.unit})${S.surf !== 'dem' ? ' · 회색 결측' : ''}</div>` +
      `<div class="w3d-lg-bar" style="background:${cssGradient(conf)}"></div>` +
      `<div class="w3d-lg-ticks">${conf.ticks.map(t => `<span>${t}</span>`).join('')}</div>` +
      `<div class="w3d-lg-row">${cl}<span class="w3d-lg-item"><i class="rain"></i>${rainLab}</span></div>` +
      (S.layers.wind && windAvailable() ? `<div class="w3d-lg-row"><span class="w3d-lg-item">유선 풍속</span>` +
        `<span class="w3d-lg-item"><i style="background:#e2f2ff"></i>&lt;5</span><span class="w3d-lg-item"><i style="background:#fff"></i>5–9</span>` +
        `<span class="w3d-lg-item"><i style="background:#ffec96"></i>9–14</span><span class="w3d-lg-item"><i style="background:#ffb060"></i>≥14 m/s</span></div>` : '');
  }

  function onVisibility() {
    if (host.document.hidden) { stopLoop(); stopPlay(); if (S.clearPointers) S.clearPointers(); }
    else if (S.active && S.gl && !S.contextLost && S.glr) { S.lastT = 0; requestRender(); }
  }

  async function mount() {
    S.mounted = true;
    S.contextLost = false;
    S.root = $('w3dApp') || $('tab-3d');
    buildUI(S.root);
    S.cam = camFromView(VIEWS.default);
    host.document.addEventListener('visibilitychange', onVisibility);
    try { await loadAssets(); } catch (e) {
      S.demErr = e; setStatus('3D 지형 자료를 불러오지 못했습니다. ', true);
      const b = host.document.createElement('button'); b.type = 'button'; b.textContent = '다시 불러오기';
      b.onclick = () => { S.mounted = false; mount(); }; S.el.Status.appendChild(b); return;
    }
    let ok = false;
    try { ok = initGL(); } catch (e) { ok = false; console.warn('[weather-3d]', e.message); }
    if (!ok) {
      S.gl = null;
      S.el.Stage.classList.add('nogl');
      S.root.querySelectorAll('button, input, select').forEach(el => { el.disabled = true; });
      setStatus('이 브라우저·기기에서는 WebGL을 사용할 수 없어 3D 기상장을 표시할 수 없습니다. 최신 Chrome·Edge·Safari에서 열거나 [NWP] 탭의 2D 지도를 이용해 주세요.', true);
      return;
    }
    S.el.GL.addEventListener('webglcontextlost', e => {
      e.preventDefault(); S.contextLost = true; stopLoop(); stopPlay(); S.glr = null;
      if (S.clearPointers) S.clearPointers();
      setStatus('그래픽 자원을 다시 준비하는 중…');
    });
    S.el.GL.addEventListener('webglcontextrestored', () => {
      S.contextLost = false;
      try { createResources(); applyFrame(); setStatus(''); requestRender(); }
      catch (e) { setStatus('3D 장면을 다시 그리지 못했습니다.', true); }
    });
    bindPointer();
    if (host.ResizeObserver) new host.ResizeObserver(resize).observe(S.el.Stage); else host.addEventListener('resize', resize);
    resize(); resetParticles(); setStatus(S.mf ? '' : '자료 목록을 불러오는 중…');
    renderLegend();
    if (S.mf) initRunSelection(); else syncControls();
  }

  function activate(mf) {
    if (mf) S.mf = mf;
    S.active = true;
    if (!S.mounted) { mount(); return; }
    if (S.mf && !S.run && S.dem && S.gl && !S.contextLost) initRunSelection();
    if (S.gl && !S.contextLost && S.glr) { resize(); requestRender(); }
  }
  function deactivate() {
    if (!S.active) return;
    S.active = false; stopLoop(); stopPlay(); if (S.clearPointers) S.clearPointers(); S.lastT = 0;
  }

  const api = {
    activate, deactivate, setManifest,
    // 테스트용 순수 함수
    M4, project, screenRay, intersectHeightfield, lonToX, latToZ, xToLon, zToLat, heightY,
    bilinear, sampleDem, sampleDemTri, sampleGrid, resampleToDem, hasGrids, listRuns, pickDefaultRun, stepsOf, nearestStepIndex, pickInitialStepIndex, validKST,
    advect, streamlineY, monsoonWind, snowScenario, isStaging, stagingBarHTML, resolveScenario,
    buildTerrain, buildCoast, buildRain, buildSkirt, buildFrame, buildLut, pointValues,
    constants: {V_KM, RAIN_MIN_MM, CLOUD_MIN_PCT, LAYERS, CITIES, VIEWS, MODELS, GRID_META},
    _state: S
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else host.Weather3D = api;
})(typeof window === 'undefined' ? globalThis : window);
