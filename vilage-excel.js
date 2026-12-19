/* 기상청 동네예보(단기예보) 발표시각별 D+1(1~24시) 엑셀(.xlsx) 다운로드 — 소개 탭.
 * 외부 CDN 의존 없이 표준 OpenXML(.xlsx, DEFLATE/STORE ZIP)을 브라우저에서 즉시 조립한다(폐쇄망/사내망 호환).
 */
(function () {
  "use strict";

  const CITY_ORDER = ["서울", "인천", "수원", "원주", "대전", "대구", "광주", "부산"];
  const WEIGHT_PCT = {
    "서울": "43.76", "인천": "5.58", "수원": "4.48", "원주": "3.06",
    "대전": "6.33", "대구": "8.38", "광주": "6.47", "부산": "21.94",
  };

  function fmtYmd(ymd) {
    return ymd && ymd.length === 8 ? `${ymd.slice(0, 4)}-${ymd.slice(4, 6)}-${ymd.slice(6, 8)}` : String(ymd || "");
  }

  function xmlEsc(text) {
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function colRef(colIdx1) {
    let s = "";
    let n = colIdx1;
    while (n > 0) {
      const rem = (n - 1) % 26;
      s = String.fromCharCode(65 + rem) + s;
      n = Math.floor((n - 1) / 26);
    }
    return s;
  }

  function roundHalfUp(val, decimals = 1) {
    if (val === null || val === undefined || !Number.isFinite(val)) return null;
    const factor = Math.pow(10, decimals);
    const sign = val < 0 ? -1 : 1;
    return (sign * Math.round(Math.abs(val) * factor + 1e-9)) / factor;
  }

  function roundHalfUp1(val) {
    return roundHalfUp(val, 1);
  }

  function roundHalfUp2(val) {
    return roundHalfUp(val, 2);
  }

  function seriesStats(vals, decimals = 2) {
    const valid = (vals || []).filter((v) => v !== null && v !== undefined && Number.isFinite(v));
    if (!valid.length) return { avg: null, min: null, max: null };
    const sum = valid.reduce((a, b) => a + b, 0);
    return {
      avg: roundHalfUp(sum / valid.length, decimals),
      min: roundHalfUp(Math.min(...valid), decimals),
      max: roundHalfUp(Math.max(...valid), decimals),
    };
  }

  function fmtNum(v, decimals = 2) {
    return v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(decimals);
  }

  function sliceIssueForMode(rec, hourMode = "00_23") {
    if (!rec || hourMode !== "01_24") return rec;
    const n0 = rec.next_00 || {};
    const n0Cities = n0.cities || {};
    const cities = {};
    for (const c of CITY_ORDER) {
      const sc = (rec.cities || {})[c] || {};
      cities[c] = {};
      for (const k of ["temp", "feel", "wsd", "reh"]) {
        const arr = Array.isArray(sc[k]) ? sc[k] : Array(24).fill(null);
        cities[c][k] = arr.slice(1, 24).concat([(n0Cities[c] || {})[k] ?? null]);
      }
    }
    const ft = [];
    for (let h = 1; h <= 23; h++) ft.push(`${String(h).padStart(2, "0")}:00`);
    ft.push("24:00(익일00:00)");
    return {
      ...rec,
      fcst_times: ft,
      weighted_temp: (rec.weighted_temp || []).slice(1, 24).concat([n0.weighted_temp ?? null]),
      weighted_feel: (rec.weighted_feel || []).slice(1, 24).concat([n0.weighted_feel ?? null]),
      seoul_temp: (rec.seoul_temp || []).slice(1, 24).concat([n0.seoul_temp ?? null]),
      cities,
    };
  }

  function buildSheetXml(rows, colWidths, freezeRow = 5) {
    const colsXml = colWidths
      .map((w, i) => `<col min="${i + 1}" max="${i + 1}" width="${w}" customWidth="1"/>`)
      .join("");
    const rowsXml = rows
      .map((row, rIdx0) => {
        const rIdx = rIdx0 + 1;
        const cells = row
          .map((cell, cIdx0) => {
            const val = cell[0];
            const style = cell[1] || 0;
            const ref = `${colRef(cIdx0 + 1)}${rIdx}`;
            if (val === null || val === undefined || val === "") {
              return `<c r="${ref}" s="${style}"/>`;
            }
            if (typeof val === "number" && Number.isFinite(val)) {
              return `<c r="${ref}" s="${style}"><v>${val}</v></c>`;
            }
            return `<c r="${ref}" s="${style}" t="inlineStr"><is><t xml:space="preserve">${xmlEsc(val)}</t></is></c>`;
          })
          .join("");
        return `<row r="${rIdx}">${cells}</row>`;
      })
      .join("");
    const paneXml =
      freezeRow > 0
        ? `<sheetViews><sheetView workbookViewId="0"><pane ySplit="${freezeRow}" topLeftCell="A${freezeRow + 1}" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>`
        : "";
    return (
      '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
      '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' +
      paneXml +
      `<cols>${colsXml}</cols>` +
      `<sheetData>${rowsXml}</sheetData>` +
      "</worksheet>"
    );
  }

  function issueSummarySheet(recRaw, hourMode = "00_23") {
    const rec = sliceIssueForMode(recRaw, hourMode);
    const issue = rec.issue;
    const hh = issue.slice(8, 10);
    const baseFmt = `${fmtYmd(issue.slice(0, 8))} ${hh}:00 KST`;
    const targetFmt = fmtYmd(rec.target_date);
    const ruleLabel = hourMode === "01_24" ? "1~24시 = 01:00~익일00:00" : "1~24시 = 00:00~23:00";
    const spanLabel = hourMode === "01_24" ? "01:00~24:00" : "00:00~23:00";
    const rows = [
      [[`기상청 동네예보(단기예보) D+1 시간별 기온 데이터 (${hh}시 발표)`, 1], ["", 0], ["", 0], ["", 0], ["", 0]],
      [[`발표시각: ${baseFmt}`, 0], ["", 0], [`예보 대상일(D+1): ${targetFmt}`, 0], ["", 0], [`시간기준: ${ruleLabel}`, 0]],
      [["가중치: 서울 43.76% · 부산 21.94% · 대구 8.38% · 광주 6.47% · 대전 6.33% · 인천 5.58% · 수원 4.48% · 원주 3.06%", 0], ["", 0], ["", 0], ["", 0], ["", 0]],
      [["", 0], ["", 0], ["", 0], ["", 0], ["", 0]],
      [["시간(1~24시)", 2], ["예보시각(KST)", 2], ["8대도시 가중기온(℃)", 2], ["8대도시 가중체감온도(℃)", 2], ["서울기온(℃)", 2]],
    ];
    const wt = rec.weighted_temp || [];
    const wf = rec.weighted_feel || [];
    const st = rec.seoul_temp || [];
    const ft = rec.fcst_times || Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`);
    for (let i = 0; i < 24; i++) {
      rows.push([
        [i + 1, 3],
        [ft[i], 4],
        [wt[i] ?? null, 8],
        [wf[i] ?? null, 8],
        [st[i] ?? null, 5],
      ]);
    }
    const sWt = seriesStats(wt, 2);
    const sWf = seriesStats(wf, 2);
    const sSt = seriesStats(st, 1);
    rows.push([["평균", 6], [spanLabel, 6], [sWt.avg, 9], [sWf.avg, 9], [sSt.avg, 7]]);
    rows.push([["최저", 6], [spanLabel, 6], [sWt.min, 9], [sWf.min, 9], [sSt.min, 7]]);
    rows.push([["최고", 6], [spanLabel, 6], [sWt.max, 9], [sWf.max, 9], [sSt.max, 7]]);
    return { rows, widths: [14, 17, 22, 24, 16] };
  }

  function issueDetailSheet(recRaw, hourMode = "00_23") {
    const rec = sliceIssueForMode(recRaw, hourMode);
    const issue = rec.issue;
    const hh = issue.slice(8, 10);
    const targetFmt = fmtYmd(rec.target_date);
    const header = [["시간(1~24시)", 2], ["예보시각(KST)", 2]];
    for (const c of CITY_ORDER) header.push([`${c} 기온(℃) [${WEIGHT_PCT[c]}%]`, 2]);
    for (const c of CITY_ORDER) header.push([`${c} 체감(℃)`, 2]);
    for (const c of CITY_ORDER) header.push([`${c} 풍속(m/s)`, 2]);
    for (const c of CITY_ORDER) header.push([`${c} 습도(%)`, 2]);
    const ncols = header.length;
    const pad = (arr) => {
      const out = arr.slice();
      while (out.length < ncols) out.push(["", 0]);
      return out;
    };
    const rows = [
      pad([[`8대도시 상세 원자료 및 도시별 체감온도 — ${fmtYmd(issue.slice(0, 8))} ${hh}시 발표 (대상일 D+1: ${targetFmt})`, 1]]),
      pad([["체감온도: 기상청 공식 도시별 산출(0.1℃ 반올림) 후 8대도시 가중합(0.01℃ 반올림)", 0]]),
      pad([["", 0]]),
      pad([["", 0]]),
      header,
    ];
    const cities = rec.cities || {};
    const ft = rec.fcst_times || Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`);
    for (let i = 0; i < 24; i++) {
      const r = [[i + 1, 3], [ft[i], 4]];
      for (const c of CITY_ORDER) r.push([((cities[c] || {}).temp || [])[i] ?? null, 5]);
      for (const c of CITY_ORDER) r.push([((cities[c] || {}).feel || [])[i] ?? null, 5]);
      for (const c of CITY_ORDER) r.push([((cities[c] || {}).wsd || [])[i] ?? null, 5]);
      for (const c of CITY_ORDER) r.push([((cities[c] || {}).reh || [])[i] ?? null, 3]);
      rows.push(r);
    }
    const widths = [13, 16, ...Array(8).fill(18), ...Array(24).fill(14)];
    return { rows, widths };
  }

  function dayCompareSheet(dayDoc, hourMode = "00_23") {
    const issuesMap = dayDoc.issues || {};
    const ordered = Object.keys(issuesMap).sort().map((k) => sliceIssueForMode(issuesMap[k], hourMode));
    const header = [["시간(1~24시)", 2], ["예보시각(KST)", 2]];
    for (const label of ["8대도시 가중기온(℃)", "8대도시 가중체감온도(℃)", "서울기온(℃)"]) {
      for (const rec of ordered) {
        header.push([`${rec.issue.slice(8, 10)}시발표 ${label}`, 2]);
      }
    }
    const ncols = header.length;
    const pad = (arr) => {
      const out = arr.slice();
      while (out.length < ncols) out.push(["", 0]);
      return out;
    };
    const ruleLabel = hourMode === "01_24" ? "1~24시 = D+1 01:00~익일 00:00 KST" : "1~24시 = D+1 00:00~23:00 KST";
    const rows = [
      pad([[`기상청 동네예보 발표시각별 D+1 비교 — 발표일 ${fmtYmd(dayDoc.base_date)} / 대상일(D+1) ${fmtYmd(dayDoc.target_date)}`, 1]]),
      pad([[`수록 발표시각(${ordered.length}건): ${ordered.map((r) => `${r.issue.slice(8, 10)}시`).join(", ")}`, 0]]),
      pad([[`시간기준: ${ruleLabel}`, 0]]),
      pad([["", 0]]),
      header,
    ];
    const ft = ordered.length && ordered[0].fcst_times
      ? ordered[0].fcst_times
      : Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`);
    for (let i = 0; i < 24; i++) {
      const r = [[i + 1, 3], [ft[i], 4]];
      for (const [field, style] of [["weighted_temp", 8], ["weighted_feel", 8], ["seoul_temp", 5]]) {
        for (const rec of ordered) {
          r.push([(rec[field] || [])[i] ?? null, style]);
        }
      }
      rows.push(r);
    }
    const widths = [13, 16, ...Array(3 * ordered.length).fill(23)];
    return { rows, widths };
  }

  const STYLES_XML =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' +
    '<numFmts count="2"><numFmt numFmtId="164" formatCode="0.0"/><numFmt numFmtId="165" formatCode="0.00"/></numFmts>' +
    '<fonts count="3">' +
    '<font><sz val="10"/><name val="맑은 고딕"/></font>' +
    '<font><b/><sz val="12"/><name val="맑은 고딕"/></font>' +
    '<font><b/><sz val="10"/><name val="맑은 고딕"/></font>' +
    "</fonts>" +
    '<fills count="4">' +
    '<fill><patternFill patternType="none"/></fill>' +
    '<fill><patternFill patternType="gray125"/></fill>' +
    '<fill><patternFill patternType="solid"><fgColor rgb="FFEAF1FB"/></patternFill></fill>' +
    '<fill><patternFill patternType="solid"><fgColor rgb="FFF4F6F9"/></patternFill></fill>' +
    "</fills>" +
    '<borders count="2">' +
    "<border><left/><right/><top/><bottom/><diagonal/></border>" +
    "<border>" +
    '<left style="thin"><color rgb="FFD0D7DE"/></left>' +
    '<right style="thin"><color rgb="FFD0D7DE"/></right>' +
    '<top style="thin"><color rgb="FFD0D7DE"/></top>' +
    '<bottom style="thin"><color rgb="FFD0D7DE"/></bottom>' +
    "<diagonal/>" +
    "</border>" +
    "</borders>" +
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>' +
    '<cellXfs count="10">' +
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>' +
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/>' +
    '<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>' +
    '<xf numFmtId="1" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>' +
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="1" xfId="0" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>' +
    '<xf numFmtId="164" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>' +
    '<xf numFmtId="0" fontId="2" fillId="3" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>' +
    '<xf numFmtId="164" fontId="2" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>' +
    '<xf numFmtId="165" fontId="0" fillId="0" borderId="1" xfId="0" applyNumberFormat="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>' +
    '<xf numFmtId="165" fontId="2" fillId="3" borderId="1" xfId="0" applyNumberFormat="1" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="right" vertical="center"/></xf>' +
    "</cellXfs>" +
    '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>' +
    "</styleSheet>";

  // IEEE 802.3 CRC-32 테이블
  const CRC_TABLE = (() => {
    const t = new Uint32Array(256);
    for (let i = 0; i < 256; i++) {
      let c = i;
      for (let k = 0; k < 8; k++) c = (c & 1) ? (0xedb88320 ^ (c >>> 1)) : (c >>> 1);
      t[i] = c >>> 0;
    }
    return t;
  })();

  function crc32(bytes) {
    let crc = 0xffffffff;
    for (let i = 0; i < bytes.length; i++) {
      crc = CRC_TABLE[(crc ^ bytes[i]) & 0xff] ^ (crc >>> 8);
    }
    return (crc ^ 0xffffffff) >>> 0;
  }

  async function deflateRawIfAvailable(bytes) {
    if (typeof CompressionStream === "function") {
      try {
        const cs = new CompressionStream("deflate-raw");
        const writer = cs.writable.getWriter();
        writer.write(bytes);
        writer.close();
        const chunks = [];
        const reader = cs.readable.getReader();
        let total = 0;
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          chunks.push(value);
          total += value.byteLength;
        }
        const out = new Uint8Array(total);
        let offset = 0;
        for (const ch of chunks) {
          out.set(ch, offset);
          offset += ch.byteLength;
        }
        return { method: 8, data: out };
      } catch (_e) {
        // CompressionStream("deflate-raw") 미지원 브라우저에서는 표준 ZIP STORE(0)로 안전 폴백
      }
    }
    return { method: 0, data: bytes };
  }

  async function zipEntries(entries) {
    const enc = new TextEncoder();
    const localParts = [];
    const centralParts = [];
    let localOffset = 0;

    for (const entry of entries) {
      const nameBytes = enc.encode(entry.name);
      const rawBytes = typeof entry.content === "string" ? enc.encode(entry.content) : entry.content;
      const crc = crc32(rawBytes);
      const compressed = await deflateRawIfAvailable(rawBytes);
      const compBytes = compressed.data;
      const method = compressed.method;

      const lh = new Uint8Array(30 + nameBytes.length);
      const ldv = new DataView(lh.buffer);
      ldv.setUint32(0, 0x04034b50, true);
      ldv.setUint16(4, 20, true);
      ldv.setUint16(6, 0x0800, true); // UTF-8
      ldv.setUint16(8, method, true);
      ldv.setUint16(10, 0, true);
      ldv.setUint16(12, 0x598e, true);
      ldv.setUint32(14, crc, true);
      ldv.setUint32(18, compBytes.length, true);
      ldv.setUint32(22, rawBytes.length, true);
      ldv.setUint16(26, nameBytes.length, true);
      ldv.setUint16(28, 0, true);
      lh.set(nameBytes, 30);

      localParts.push(lh, compBytes);

      const ch = new Uint8Array(46 + nameBytes.length);
      const cdv = new DataView(ch.buffer);
      cdv.setUint32(0, 0x02014b50, true);
      cdv.setUint16(4, 20, true);
      cdv.setUint16(6, 20, true);
      cdv.setUint16(8, 0x0800, true);
      cdv.setUint16(10, method, true);
      cdv.setUint16(12, 0, true);
      cdv.setUint16(14, 0x598e, true);
      cdv.setUint32(16, crc, true);
      cdv.setUint32(20, compBytes.length, true);
      cdv.setUint32(24, rawBytes.length, true);
      cdv.setUint16(28, nameBytes.length, true);
      cdv.setUint16(30, 0, true);
      cdv.setUint16(32, 0, true);
      cdv.setUint16(34, 0, true);
      cdv.setUint16(36, 0, true);
      cdv.setUint32(38, 0, true);
      cdv.setUint32(42, localOffset, true);
      ch.set(nameBytes, 46);

      centralParts.push(ch);
      localOffset += lh.length + compBytes.length;
    }

    const centralSize = centralParts.reduce((a, b) => a + b.length, 0);
    const eocd = new Uint8Array(22);
    const edv = new DataView(eocd.buffer);
    edv.setUint32(0, 0x06054b50, true);
    edv.setUint16(4, 0, true);
    edv.setUint16(6, 0, true);
    edv.setUint16(8, entries.length, true);
    edv.setUint16(10, entries.length, true);
    edv.setUint32(12, centralSize, true);
    edv.setUint32(16, localOffset, true);
    edv.setUint16(20, 0, true);

    const totalLen = localOffset + centralSize + eocd.length;
    const out = new Uint8Array(totalLen);
    let pos = 0;
    for (const p of localParts) {
      out.set(p, pos);
      pos += p.length;
    }
    for (const p of centralParts) {
      out.set(p, pos);
      pos += p.length;
    }
    out.set(eocd, pos);
    return out;
  }

  async function buildWorkbookBytes(sheets) {
    const wbSheets = [];
    const wbRels = [];
    const ctOverrides = [
      '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>',
      '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>',
    ];
    const files = [];

    sheets.forEach((sh, idx0) => {
      const idx = idx0 + 1;
      const safeName = String(sh.name || `Sheet${idx}`).replace(/[:\\/?*[\]]/g, "_").slice(0, 31) || `Sheet${idx}`;
      wbSheets.push(`<sheet name="${xmlEsc(safeName)}" sheetId="${idx}" r:id="rId${idx}"/>`);
      wbRels.push(
        `<Relationship Id="rId${idx}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet${idx}.xml"/>`
      );
      ctOverrides.push(
        `<Override PartName="/xl/worksheets/sheet${idx}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>`
      );
      files.push({
        name: `xl/worksheets/sheet${idx}.xml`,
        content: buildSheetXml(sh.rows, sh.widths),
      });
    });

    wbRels.push(
      `<Relationship Id="rId${sheets.length + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>`
    );

    const entries = [
      {
        name: "[Content_Types].xml",
        content:
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">' +
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>' +
          '<Default Extension="xml" ContentType="application/xml"/>' +
          ctOverrides.join("") +
          "</Types>",
      },
      {
        name: "_rels/.rels",
        content:
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
          '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>' +
          "</Relationships>",
      },
      {
        name: "xl/workbook.xml",
        content:
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" ' +
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">' +
          `<sheets>${wbSheets.join("")}</sheets>` +
          "</workbook>",
      },
      {
        name: "xl/_rels/workbook.xml.rels",
        content:
          '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
          '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' +
          wbRels.join("") +
          "</Relationships>",
      },
      {
        name: "xl/styles.xml",
        content: STYLES_XML,
      },
      ...files,
    ];
    return zipEntries(entries);
  }

  async function buildIssueXlsxBytes(rec, hourMode = "00_23") {
    const s1 = issueSummarySheet(rec, hourMode);
    const s2 = issueDetailSheet(rec, hourMode);
    return buildWorkbookBytes([
      { name: "D+1_요약(1-24시)", rows: s1.rows, widths: s1.widths },
      { name: "8대도시_상세", rows: s2.rows, widths: s2.widths },
    ]);
  }

  async function buildDayBundleXlsxBytes(dayDoc, hourMode = "00_23") {
    const cmp = dayCompareSheet(dayDoc, hourMode);
    const sheets = [{ name: "발표시각별_비교", rows: cmp.rows, widths: cmp.widths }];
    for (const issue of Object.keys(dayDoc.issues || {}).sort()) {
      const s = issueSummarySheet(dayDoc.issues[issue], hourMode);
      sheets.push({ name: `${issue.slice(8, 10)}시발표`, rows: s.rows, widths: s.widths });
    }
    return buildWorkbookBytes(sheets);
  }

  function issueFilename(rec, hourMode = "00_23") {
    const b = rec.issue.slice(0, 8);
    const hh = rec.issue.slice(8, 10);
    const suffix = hourMode === "01_24" ? "_01-24시" : "";
    return `동네예보_D+1_${b}_${hh}시발표_대상${rec.target_date}${suffix}.xlsx`;
  }

  function dayBundleFilename(dayDoc, hourMode = "00_23") {
    const suffix = hourMode === "01_24" ? "_01-24시" : "";
    return `동네예보_D+1_${dayDoc.base_date}_전발표묶음_대상${dayDoc.target_date}${suffix}.xlsx`;
  }

  function triggerDownload(bytes, filename) {
    const blob = new Blob([bytes], {
      type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
  }

  function initBrowser() {
    if (typeof document === "undefined") return;
    const box = document.getElementById("vilageD1Box");
    if (!box) return;

    const dateSel = document.getElementById("vd1BaseDate");
    const issueSel = document.getElementById("vd1Issue");
    const modeSel = document.getElementById("vd1HourMode");
    const btnIssue = document.getElementById("vd1DownloadIssue");
    const btnDay = document.getElementById("vd1DownloadDay");
    const statusEl = document.getElementById("vd1Status");
    const previewBody = document.getElementById("vd1PreviewBody");

    const dayCache = new Map();
    let indexDoc = null;

    const curMode = () => (modeSel && modeSel.value === "01_24" ? "01_24" : "00_23");

    const setBusy = (busy, msg) => {
      if (dateSel) dateSel.disabled = busy;
      if (issueSel) issueSel.disabled = busy;
      if (modeSel) modeSel.disabled = busy;
      if (btnIssue) btnIssue.disabled = busy;
      if (btnDay) btnDay.disabled = busy;
      if (msg && statusEl) statusEl.textContent = msg;
    };

    const loadDay = async (baseDate) => {
      if (dayCache.has(baseDate)) return dayCache.get(baseDate);
      const entry = (indexDoc.days || []).find((d) => d.base_date === baseDate);
      if (!entry) throw new Error("선택한 발표일 정보가 없습니다.");
      const res = await fetch(`vilage_d1/${entry.file}?t=${Date.now()}`, { cache: "no-store" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const doc = await res.json();
      dayCache.set(baseDate, doc);
      return doc;
    };

    const renderSelectedIssue = (dayDoc) => {
      const issue = issueSel.value;
      const rawRec = (dayDoc.issues || {})[issue];
      if (!rawRec) {
        statusEl.textContent = "선택한 발표시각 자료가 없습니다.";
        if (previewBody) previewBody.innerHTML = "";
        return;
      }
      const mode = curMode();
      const rec = sliceIssueForMode(rawRec, mode);
      const sWt = seriesStats(rec.weighted_temp, 2);
      const sWf = seriesStats(rec.weighted_feel, 2);
      const sSt = seriesStats(rec.seoul_temp, 1);
      const count = Object.keys(dayDoc.issues || {}).length;
      const modeText = mode === "01_24" ? "01:00~익일00:00" : "00:00~23:00";
      statusEl.textContent =
        `발표 ${fmtYmd(rec.base_date)} ${rec.issue.slice(8, 10)}:00 KST → 대상일(D+1) ${fmtYmd(rec.target_date)} 1~24시(${modeText}) · ` +
        `8대도시 가중기온 평균 ${fmtNum(sWt.avg, 2)}℃ (${fmtNum(sWt.min, 2)}~${fmtNum(sWt.max, 2)}℃) · ` +
        `가중체감 평균 ${fmtNum(sWf.avg, 2)}℃ (${fmtNum(sWf.min, 2)}~${fmtNum(sWf.max, 2)}℃) · ` +
        `서울 평균 ${fmtNum(sSt.avg, 1)}℃ (${fmtNum(sSt.min, 1)}~${fmtNum(sSt.max, 1)}℃) · 당일 저장 발표 ${count}건`;

      if (previewBody) {
        const ft = rec.fcst_times || Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`);
        const rowsHtml = [];
        for (let i = 0; i < 24; i++) {
          rowsHtml.push(
            `<tr><td>${i + 1}</td><td>${ft[i]}</td>` +
            `<td>${fmtNum((rec.weighted_temp || [])[i], 2)}</td>` +
            `<td>${fmtNum((rec.weighted_feel || [])[i], 2)}</td>` +
            `<td>${fmtNum((rec.seoul_temp || [])[i], 1)}</td></tr>`
          );
        }
        previewBody.innerHTML = rowsHtml.join("");
      }
    };

    const onDateChange = async () => {
      try {
        setBusy(true, "발표시각 목록을 불러오는 중…");
        const dayDoc = await loadDay(dateSel.value);
        const issues = Object.keys(dayDoc.issues || {}).sort().reverse();
        const latestOverall =
          indexDoc.days && indexDoc.days.length
            ? (indexDoc.days[indexDoc.days.length - 1].issues || []).slice(-1)[0]
            : null;
        issueSel.innerHTML = issues
          .map((iss) => {
            const tag = iss === latestOverall ? " (최신)" : "";
            return `<option value="${iss}">${iss.slice(8, 10)}시 발표${tag}</option>`;
          })
          .join("");
        setBusy(false);
        renderSelectedIssue(dayDoc);
      } catch (err) {
        setBusy(false, `발표 자료 로드 실패: ${err.message || err}`);
      }
    };

    (async () => {
      try {
        setBusy(true, "동네예보 발표시각 목록 확인 중…");
        const res = await fetch(`vilage_d1/index.json?t=${Date.now()}`, { cache: "no-store" });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        indexDoc = await res.json();
        const days = (indexDoc.days || []).slice().reverse();
        if (!days.length) {
          statusEl.textContent = "아직 저장된 동네예보 D+1 발표 자료가 없습니다.";
          return;
        }
        dateSel.innerHTML = days
          .map(
            (d) =>
              `<option value="${d.base_date}">${fmtYmd(d.base_date)} 발표 → 대상 D+1 ${fmtYmd(d.target_date)} (${(d.issues || []).length}회)</option>`
          )
          .join("");
        await onDateChange();
      } catch (err) {
        statusEl.textContent = `동네예보 엑셀 목록을 아직 불러오지 못했습니다 (${err.message || err}).`;
      }
    })();

    dateSel.addEventListener("change", onDateChange);
    issueSel.addEventListener("change", async () => {
      const dayDoc = await loadDay(dateSel.value);
      renderSelectedIssue(dayDoc);
    });
    if (modeSel) {
      modeSel.addEventListener("change", async () => {
        const dayDoc = await loadDay(dateSel.value);
        renderSelectedIssue(dayDoc);
      });
    }

    btnIssue.addEventListener("click", async () => {
      try {
        const dayDoc = await loadDay(dateSel.value);
        const rec = (dayDoc.issues || {})[issueSel.value];
        if (!rec) return;
        const mode = curMode();
        btnIssue.disabled = true;
        const bytes = await buildIssueXlsxBytes(rec, mode);
        triggerDownload(bytes, issueFilename(rec, mode));
      } finally {
        btnIssue.disabled = false;
      }
    });

    btnDay.addEventListener("click", async () => {
      try {
        const dayDoc = await loadDay(dateSel.value);
        if (!dayDoc || !dayDoc.issues) return;
        const mode = curMode();
        btnDay.disabled = true;
        const bytes = await buildDayBundleXlsxBytes(dayDoc, mode);
        triggerDownload(bytes, dayBundleFilename(dayDoc, mode));
      } finally {
        btnDay.disabled = false;
      }
    });
  }

  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", initBrowser);
    } else {
      initBrowser();
    }
  }

  if (typeof module !== "undefined" && module.exports) {
    module.exports = {
      CITY_ORDER,
      colRef,
      roundHalfUp,
      roundHalfUp1,
      roundHalfUp2,
      seriesStats,
      sliceIssueForMode,
      issueSummarySheet,
      issueDetailSheet,
      dayCompareSheet,
      buildIssueXlsxBytes,
      buildDayBundleXlsxBytes,
      issueFilename,
      dayBundleFilename,
    };
  }
})();
