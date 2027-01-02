/* 기상청 동네예보(단기예보) 발표시각별 D 및 D+1(48시간) 엑셀(.xlsx) 다운로드 — 소개 탭.
 * 외부 CDN 의존 없이 표준 OpenXML(.xlsx, DEFLATE/STORE ZIP)을 브라우저에서 즉시 조립한다(폐쇄망/사내망 호환).
 */
(function () {
  "use strict";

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

  function fmtNum(v, decimals = 2) {
    return v === null || v === undefined || !Number.isFinite(v) ? "—" : v.toFixed(decimals);
  }

  function buildSheetXml(rows, colWidths, freezeRow = 3) {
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
        ? `<sheetViews><sheetView workbookViewId="0"><pane xSplit="1" ySplit="${freezeRow}" topLeftCell="B${freezeRow + 1}" activePane="bottomRight" state="frozen"/></sheetView></sheetViews>`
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


  function hourly(rec) {
    if (!Array.isArray(rec.rows48) || rec.rows48.length !== 48)
      throw new Error("48시간 자료 갱신 중입니다. 잠시 후 다시 시도하세요.");
    return rec.rows48.map((values, i) => ({
      date: fmtYmd(i < 24 ? rec.base_date : rec.target_date),
      hour: i % 24 + 1,
      kind: i < Number(rec.issue.slice(8)) ? "실적" : "예보",
      values,
    }));
  }

  function issueSummarySheet(rec) {
    const hh = rec.issue.slice(8);
    const data = hourly(rec);
    const missing = data.filter(row => row.values.some(v => v == null)).length;
    const rows = [
      [["동네예보   " + fmtYmd(rec.base_date) + "   " + hh + "시 발표   |   D · D+1", 1]],
      [["KST   ·   24시 = 다음 날 00시   ·   발표시각까지 실적   ·   결측 포함 " + missing + "행 (빈칸)", 0]],
      ["날짜", "시각", "구분", "전국가중 기온(℃)", "가중 체감온도(℃)", "서울 기온(℃)"].map(label => [label, 2]),
    ];
    data.forEach(({date, hour, kind, values}, i) => {
      const style = kind === "실적" ? 8 : i === 24 ? 13 : 3;
      const serial = Date.parse(date + "T00:00:00Z") / 86400000 + 25569;
      rows.push([[serial, style], [hour, style+1], [kind, style+2],
                 [values[0], style+3], [values[1], style+4], [values[2], style+3]]);
    });
    return { name: hh + "시발표", rows, widths: [17, 10, 10, 22, 22, 19] };
  }

  // 날짜, 시간, 구분, 기온, 체감 순으로 예보·실적·날짜 경계에 같은 서식을 적용한다.
  const rowFormats = [0, 4, 0].map((fill, group) =>
    [166, 167, 0, 164, 165].map(fmt =>
      '<xf numFmtId="' + fmt + '" fontId="0" fillId="' + fill + '" borderId="' +
      (group === 2 ? 2 : 1) + '" xfId="0" applyNumberFormat="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>'
    ).join("")
  ).join("");
  const STYLES_XML =
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>' +
    '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">' +
    '<numFmts count="4"><numFmt numFmtId="164" formatCode="0.0"/><numFmt numFmtId="165" formatCode="0.00"/><numFmt numFmtId="166" formatCode="yyyy-mm-dd"/><numFmt numFmtId="167" formatCode="00&quot;시&quot;"/></numFmts>' +
    '<fonts count="3">' +
    '<font><sz val="10"/><name val="맑은 고딕"/></font>' +
    '<font><b/><sz val="12"/><name val="맑은 고딕"/></font>' +
    '<font><b/><sz val="10"/><name val="맑은 고딕"/></font>' +
    "</fonts>" +
    '<fills count="5">' +
    '<fill><patternFill patternType="none"/></fill>' +
    '<fill><patternFill patternType="gray125"/></fill>' +
    '<fill><patternFill patternType="solid"><fgColor rgb="FFEAF1FB"/></patternFill></fill>' +
    '<fill><patternFill patternType="solid"><fgColor rgb="FFF4F6F9"/></patternFill></fill>' +
    '<fill><patternFill patternType="solid"><fgColor rgb="FFE1F6EF"/></patternFill></fill>' +
    "</fills>" +
    '<borders count="3">' +
    "<border><left/><right/><top/><bottom/><diagonal/></border>" +
    "<border>" +
    '<left style="thin"><color rgb="FFD0D7DE"/></left>' +
    '<right style="thin"><color rgb="FFD0D7DE"/></right>' +
    '<top style="thin"><color rgb="FFD0D7DE"/></top>' +
    '<bottom style="thin"><color rgb="FFD0D7DE"/></bottom>' +
    "<diagonal/>" +
    "</border>" +
    '<border><left/><right/><top style="medium"><color rgb="FF254E76"/></top><bottom/><diagonal/></border>' +
    "</borders>" +
    '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>' +
    '<cellXfs count="18">' +
    '<xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>' +
    '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0"/>' +
    '<xf numFmtId="0" fontId="2" fillId="2" borderId="1" xfId="0" applyFont="1" applyFill="1" applyBorder="1" applyAlignment="1"><alignment horizontal="center" vertical="center"/></xf>' +
    rowFormats +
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


  async function buildIssueXlsxBytes(rec) {
    return buildWorkbookBytes([issueSummarySheet(rec)]);
  }
  async function buildDayBundleXlsxBytes(doc) {
    return buildWorkbookBytes(Object.keys(doc.issues).sort().map(k => issueSummarySheet(doc.issues[k])));
  }
  function issueFilename(rec) {
    return "동네예보_D_D1_" + rec.base_date + "_" + rec.issue.slice(8) + "시발표.xlsx";
  }
  function dayBundleFilename(doc) {
    return "동네예보_D_D1_" + doc.base_date + "_전발표묶음.xlsx";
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
    const btnIssue = document.getElementById("vd1DownloadIssue");
    const btnDay = document.getElementById("vd1DownloadDay");

    const statusEl = document.getElementById("vd1Status");
    const previewBody = document.getElementById("vd1PreviewBody");
    let indexDoc, current;
    function busy(flag) {
      dateSel.disabled = flag;
      issueSel.disabled = flag;
      btnDay.disabled = btnIssue.disabled = flag || !current;
    }
    async function read(path) {
      const res = await fetch("vilage_d1/" + path + "?t=" + Date.now(), { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status);
      return res.json();
    }
    function preview() {
      const rec = current.issues[issueSel.value];
      const data = hourly(rec);
      const n = data.filter(row => row.values.some(v => v == null)).length;
      statusEl.textContent = fmtYmd(rec.base_date) + " " + rec.issue.slice(8) +
        "시까지 실적 · 이후 " + fmtYmd(rec.target_date) + " 24시까지 예보 · " +
        (n ? "결측 포함 " + n + "행 (엑셀 빈칸)" : "48시간 모두 수신");
      previewBody.innerHTML = data.map(({date, hour, kind, values}, i) => {
        const style = kind === "실적" ? "background:#e1f6ef;color:#086552" :
          i === 24 ? "border-top:3px solid #254e76" : "";
        return "<tr>" + [date, String(hour).padStart(2, "0") + "시", kind,
          ...values.map((v,j) => fmtNum(v, j === 1 ? 2 : 1))]
          .map(v => '<td style="' + style + '">' + xmlEsc(v) + "</td>").join("") + "</tr>";
      }).join("");
    }
    async function refresh(reset = false, download = "") {
      busy(true);
      try {
        if (!indexDoc) {
          indexDoc = await read("index.json");
          const days = indexDoc.days.slice().reverse();
          if (!days.length) throw new Error("수신된 발표 자료가 없습니다.");
          dateSel.replaceChildren(...days.map(d => new Option(fmtYmd(d.base_date) + " 발표", d.base_date)));
        }
        const entry = indexDoc.days.find(d => d.base_date === dateSel.value);
        const doc = await read(entry.file);
        const keys = Object.keys(doc.issues).sort().reverse();
        const selected = !reset && keys.includes(issueSel.value) ? issueSel.value : keys[0];
        issueSel.replaceChildren(...keys.map(k => new Option(k.slice(8) + "시 발표", k)));
        issueSel.value = selected;
        current = doc;
        preview();
        if (download === "day") {
          triggerDownload(await buildDayBundleXlsxBytes(doc), dayBundleFilename(doc));
        } else if (download === "issue") {
          const rec = doc.issues[selected];
          triggerDownload(await buildIssueXlsxBytes(rec), issueFilename(rec));
        }
      } catch (err) {
        statusEl.textContent = "자료 확인 실패 · " + err.message;
        current = null;
        previewBody.innerHTML = "";
      } finally { busy(false); }
    }
    dateSel.addEventListener("change", () => refresh(true));
    issueSel.addEventListener("change", () => refresh());
    btnIssue.addEventListener("click", () => refresh(false, "issue"));
    btnDay.addEventListener("click", () => refresh(false, "day"));
    refresh(true);
  }
  if (typeof document !== "undefined") {
    if (document.readyState === "loading") {
      document.addEventListener("DOMContentLoaded", initBrowser);
    } else {
      initBrowser();
    }
  }


  if (typeof module !== "undefined" && module.exports) {
    module.exports = { hourly, issueSummarySheet, buildIssueXlsxBytes, buildDayBundleXlsxBytes,
      issueFilename, dayBundleFilename };
  }
})();
