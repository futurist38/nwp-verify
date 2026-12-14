const { test } = require("node:test");
const assert = require("node:assert/strict");
const zlib = require("node:zlib");
const vex = require("../site/vilage-excel.js");

function makeFixtureRecord(issue = "2026121414", offset = 0) {
  const cities = {};
  const n0Cities = {};
  for (const c of vex.CITY_ORDER) {
    cities[c] = {
      temp: Array.from({ length: 24 }, (_, i) => Number((-3 + i * 0.3 + offset).toFixed(1))),
      feel: Array.from({ length: 24 }, (_, i) => Number((-5.5 + i * 0.3 + offset).toFixed(1))),
      wsd: Array.from({ length: 24 }, () => 2.4),
      reh: Array.from({ length: 24 }, () => 55),
    };
    n0Cities[c] = { temp: 4.5, feel: 2.1, wsd: 2.2, reh: 50 };
  }
  return {
    issue,
    base_date: issue.slice(0, 8),
    target_date: "20261215",
    hours: Array.from({ length: 24 }, (_, i) => i + 1),
    fcst_times: Array.from({ length: 24 }, (_, i) => `${String(i).padStart(2, "0")}:00`),
    weighted_temp: Array.from({ length: 24 }, (_, i) => Number((-1.23 + i * 0.3 + offset).toFixed(2))),
    weighted_feel: Array.from({ length: 24 }, (_, i) => Number((-3.84 + i * 0.3 + offset).toFixed(2))),
    seoul_temp: Array.from({ length: 24 }, (_, i) => Number((-2.5 + i * 0.3 + offset).toFixed(1))),
    next_00: {
      weighted_temp: 6.12,
      weighted_feel: 3.45,
      seoul_temp: 4.8,
      cities: n0Cities,
    },
    cities,
  };
}

function unzipEntries(bytes) {
  const buf = Buffer.from(bytes);
  let eocdPos = -1;
  for (let i = buf.length - 22; i >= 0; i--) {
    if (buf.readUInt32LE(i) === 0x06054b50) {
      eocdPos = i;
      break;
    }
  }
  assert.ok(eocdPos >= 0, "EOCD signature must exist");
  const totalEntries = buf.readUInt16LE(eocdPos + 10);
  const cdOffset = buf.readUInt32LE(eocdPos + 16);
  let pos = cdOffset;
  const out = {};
  for (let n = 0; n < totalEntries; n++) {
    assert.equal(buf.readUInt32LE(pos), 0x02014b50);
    const method = buf.readUInt16LE(pos + 10);
    const compSize = buf.readUInt32LE(pos + 20);
    const uncompSize = buf.readUInt32LE(pos + 24);
    const nameLen = buf.readUInt16LE(pos + 28);
    const extraLen = buf.readUInt16LE(pos + 30);
    const commentLen = buf.readUInt16LE(pos + 32);
    const localOff = buf.readUInt32LE(pos + 42);
    const name = buf.subarray(pos + 46, pos + 46 + nameLen).toString("utf8");
    pos += 46 + nameLen + extraLen + commentLen;

    assert.equal(buf.readUInt32LE(localOff), 0x04034b50);
    const lNameLen = buf.readUInt16LE(localOff + 26);
    const lExtraLen = buf.readUInt16LE(localOff + 28);
    const dataStart = localOff + 30 + lNameLen + lExtraLen;
    const compSlice = buf.subarray(dataStart, dataStart + compSize);
    const raw = method === 8 ? zlib.inflateRawSync(compSlice) : compSlice;
    assert.equal(raw.length, uncompSize);
    out[name] = raw.toString("utf8");
  }
  return out;
}

test("issueSummarySheet maps D+1 00:00..23:00 and 01:00..24:00 modes accurately and preserves null missing values", () => {
  const rec = makeFixtureRecord("2026121405");
  rec.weighted_feel[3] = null;
  const sheet = vex.issueSummarySheet(rec, "00_23");
  assert.deepEqual(
    sheet.rows[4].map((c) => c[0]),
    ["시간(1~24시)", "예보시각(KST)", "8대도시 가중기온(℃)", "8대도시 가중체감온도(℃)", "서울기온(℃)"]
  );
  assert.equal(sheet.rows[5][0][0], 1);
  assert.equal(sheet.rows[5][1][0], "00:00");
  assert.equal(sheet.rows[28][0][0], 24);
  assert.equal(sheet.rows[28][1][0], "23:00");
  assert.equal(sheet.rows[5 + 3][3][0], null);

  const shifted = vex.issueSummarySheet(rec, "01_24");
  assert.equal(shifted.rows[5][0][0], 1);
  assert.equal(shifted.rows[5][1][0], "01:00");
  assert.equal(shifted.rows[28][0][0], 24);
  assert.equal(shifted.rows[28][1][0], "24:00(익일00:00)");
  assert.equal(shifted.rows[28][2][0], 6.12);
  assert.equal(shifted.rows[28][3][0], 3.45);
  assert.equal(shifted.rows[28][4][0], 4.8);
});

test("buildIssueXlsxBytes produces valid OpenXML .xlsx archive with 0.00 weighted format and 8-city detail sheet", async () => {
  const rec = makeFixtureRecord("2026121414");
  assert.equal(vex.issueFilename(rec, "00_23"), "동네예보_D+1_20261214_14시발표_대상20261215.xlsx");
  assert.equal(vex.issueFilename(rec, "01_24"), "동네예보_D+1_20261214_14시발표_대상20261215_01-24시.xlsx");
  const bytes = await vex.buildIssueXlsxBytes(rec);
  const files = unzipEntries(bytes);
  assert.ok(files["[Content_Types].xml"].includes("spreadsheetml.sheet.main+xml"));
  assert.ok(files["xl/styles.xml"].includes('formatCode="0.00"'));
  assert.ok(files["xl/workbook.xml"].includes('name="D+1_요약(1-24시)"'));
  assert.ok(files["xl/workbook.xml"].includes('name="8대도시_상세"'));
  assert.ok(files["xl/worksheets/sheet1.xml"].includes("<c r=\"C6\" s=\"8\"><v>-1.23</v></c>"));
  assert.ok(files["xl/worksheets/sheet1.xml"].includes("<c r=\"D6\" s=\"8\"><v>-3.84</v></c>"));
  assert.ok(files["xl/worksheets/sheet1.xml"].includes("<c r=\"E6\" s=\"5\"><v>-2.5</v></c>"));
});

test("buildDayBundleXlsxBytes includes side-by-side comparison and individual announcement sheets", async () => {
  const dayDoc = {
    base_date: "20261214",
    target_date: "20261215",
    issues: {
      "2026121402": makeFixtureRecord("2026121402", 0),
      "2026121405": makeFixtureRecord("2026121405", 0.5),
      "2026121408": makeFixtureRecord("2026121408", 1.0),
    },
  };
  assert.equal(vex.dayBundleFilename(dayDoc), "동네예보_D+1_20261214_전발표묶음_대상20261215.xlsx");
  const bytes = await vex.buildDayBundleXlsxBytes(dayDoc);
  const files = unzipEntries(bytes);
  assert.ok(files["xl/workbook.xml"].includes('name="발표시각별_비교"'));
  assert.ok(files["xl/workbook.xml"].includes('name="02시발표"'));
  assert.ok(files["xl/workbook.xml"].includes('name="05시발표"'));
  assert.ok(files["xl/workbook.xml"].includes('name="08시발표"'));
  assert.ok(files["xl/worksheets/sheet1.xml"].includes("02시발표 8대도시 가중기온(℃)"));
  assert.ok(files["xl/worksheets/sheet1.xml"].includes("08시발표 8대도시 가중체감온도(℃)"));
});
