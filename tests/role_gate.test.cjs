const test = require("node:test");
const assert = require("node:assert/strict");
const { createRoleGate, STORAGE_KEY } = require("../site/role-gate.js");

function makeClassList() {
  const set = new Set();
  return {
    add: c => set.add(c),
    remove: c => set.delete(c),
    contains: c => set.has(c),
    toggle: (c, force) => (force === undefined ? (set.has(c) ? set.delete(c) : set.add(c)) : (force ? set.add(c) : set.delete(c))),
  };
}

function makeFakeDom() {
  const els = {
    emAuthBtn: { textContent: "", title: "", attrs: {}, classList: makeClassList(), setAttribute(k, v) { this.attrs[k] = v; } },
    emAuthModal: { hidden: true },
    emAuthForm: {},
    emAuthId: { value: "", disabled: false, focus() {} },
    emAuthKey: { value: "", disabled: false, focus() {} },
    emAuthSubmit: { disabled: false },
    emAuthCancel: {},
    emAuthStatus: { textContent: "" },
  };
  let fallbackClicked = 0;
  let userLeftActive = false;
  const doc = {
    body: { classList: makeClassList() },
    documentElement: { dataset: {} },
    getElementById: id => els[id] || null,
    querySelector: sel => {
      if (sel.includes("#emLeftViewBar") && sel.includes('[data-role-min="user"].on') && userLeftActive) return { on: true };
      if (sel === '#emLeftViewBar button[data-leftview="todayHourly"]') return { click() { fallbackClicked += 1; userLeftActive = false; } };
      return null;
    },
  };
  const mem = new Map();
  const storage = {
    getItem: k => (mem.has(k) ? mem.get(k) : null),
    setItem: (k, v) => mem.set(k, String(v)),
    removeItem: k => mem.delete(k),
  };
  return {
    doc,
    els,
    storage,
    setUserLeftActive: v => { userLeftActive = v; },
    getFallbackClicks: () => fallbackClicked,
  };
}

test("role-gate: 26109329/admin_26109329 로그인은 전체(admin), user/battery^7 로그인은 일부(user), 오답 거부", async () => {
  const dom = makeFakeDom();
  const gate = createRoleGate({ document: dom.doc, storage: dom.storage });
  assert.equal(gate.mount(), "guest");
  assert.equal(dom.els.emAuthBtn.textContent, "🔒 로그인");

  // 오답 거부
  dom.els.emAuthId.value = "user";
  dom.els.emAuthKey.value = "wrong";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "guest");
  assert.match(dom.els.emAuthStatus.textContent, /올바르지 않습니다/);

  // user / battery^7 → user 역할
  dom.els.emAuthId.value = "user";
  dom.els.emAuthKey.value = "battery^7";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "user");
  assert.equal(dom.doc.body.classList.contains("em-role-user"), true);
  assert.equal(dom.doc.body.classList.contains("em-role-admin"), false);
  assert.equal(dom.els.emAuthBtn.textContent, "👤 user");
  assert.equal(dom.storage.getItem(STORAGE_KEY), "user");

  // 로그아웃 시 user 전용 뷰 보고 있으면 기본 뷰로 복귀
  dom.setUserLeftActive(true);
  dom.els.emAuthBtn.onclick();
  assert.equal(gate.getRole(), "guest");
  assert.equal(dom.getFallbackClicks(), 1);
  assert.equal(dom.storage.getItem(STORAGE_KEY), null);

  // 구 admin/admin 거부 확인
  dom.els.emAuthId.value = "admin";
  dom.els.emAuthKey.value = "admin";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "guest");

  // 26109329 / admin_26109329 → admin 역할 (전체 기능)
  dom.els.emAuthId.value = "26109329";
  dom.els.emAuthKey.value = "admin_26109329";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "admin");
  assert.equal(dom.doc.body.classList.contains("em-role-admin"), true);
  assert.equal(dom.doc.body.classList.contains("em-admin"), true);
  assert.equal(dom.els.emAuthBtn.textContent, "🔓 admin");
});

test("role-gate: 새로고침 시 localStorage 저장 역할 자동 복원", () => {
  const dom = makeFakeDom();
  dom.storage.setItem(STORAGE_KEY, "admin");
  const gate = createRoleGate({ document: dom.doc, storage: dom.storage });
  assert.equal(gate.mount(), "admin");
  assert.equal(dom.doc.documentElement.dataset.role, "admin");
});
