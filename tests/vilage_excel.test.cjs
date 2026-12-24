const { test } = require("node:test");
const assert = require("node:assert/strict");
const zlib = require("node:zlib");
const vex = require("../site/vilage-excel.js");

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


function fixture(hh) {
  return {issue: "20261231"+hh, base_date: "20261231", target_date: "20270101",
    rows48: Array.from({length:48}, (_, i) => [i === 4 ? null : -1.2, 3.45, i])};
}

test("all eight issues use 01-24 twice with a fixed observation cutoff", () => {
  for (const hh of ["02","05","08","11","14","17","20","23"]) {
    const rec = fixture(hh);
    const data = vex.hourly(rec);
    assert.equal(data.length, 48);
    assert.equal(data.filter(r => r.kind === "실적").length, Number(hh));
    assert.equal(data[Number(hh)].kind, "예보");
    assert.deepEqual([data[23].date, data[23].hour], ["2026-12-31",24]);
    assert.deepEqual([data[24].date, data[24].hour], ["2027-01-01",1]);
    assert.equal(data[47].hour, 24);
    assert.equal(vex.issueSummarySheet(rec).rows[7][3][0], null);
  }
});

test("XLSX includes numeric dates, green actuals, midnight divider and blank gaps", async () => {
  const rec = fixture("02");
  const files = unzipEntries(await vex.buildIssueXlsxBytes(rec));
  const xml = files["xl/worksheets/sheet1.xml"];
  assert.equal((xml.match(/<row /g)||[]).length, 51);
  assert.ok(xml.includes('<c r="A4" s="8"><v>46387</v>'));
  assert.ok(xml.includes('<c r="D4" s="11"><v>-1.2</v>'));
  assert.ok(xml.includes('<c r="D8" s="6"/>'));
  assert.ok(xml.includes('<c r="A28" s="13"><v>46388</v>'));
  assert.ok(xml.includes('<c r="F51" s="6"><v>47</v>'));
  assert.ok(files["xl/styles.xml"].includes("FFE1F6EF"));
  assert.ok(files["xl/styles.xml"].includes('formatCode="0.00"'));
  assert.equal(vex.issueFilename(rec), "동네예보_D_D1_20261231_02시발표.xlsx");
});

test("bundle gives each release its own 48 rows in chronological order", async () => {
  const doc = {base_date:"20261231", issues:{2026123105:fixture("05"),2026123102:fixture("02")}};
  const files = unzipEntries(await vex.buildDayBundleXlsxBytes(doc));
  assert.match(files["xl/workbook.xml"], /02시발표.*05시발표/);
  for (const i of [1,2]) assert.equal((files["xl/worksheets/sheet"+i+".xml"].match(/<row /g)||[]).length,51);
});
