const test = require("node:test");
const assert = require("node:assert/strict");
const { createRoleGate, MANUAL_LOCK_KEY } = require("../site/role-gate.js");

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
    emAuthKey: { value: "", disabled: false, focus() {}, select() {} },
    emAuthSubmit: { disabled: false },
    emAuthCancel: {},
    emAuthStatus: { textContent: "" },
  };
  let fallbackClicked = 0;
  let adminLeftActive = false;
  const doc = {
    body: { classList: makeClassList() },
    documentElement: { dataset: {} },
    getElementById: id => els[id] || null,
    querySelector: sel => {
      if (sel === "#emLeftViewBar button[data-admin-only].on" && adminLeftActive) return { on: true };
      if (sel === '#emLeftViewBar button[data-leftview="todayHourly"]') return { click() { fallbackClicked += 1; adminLeftActive = false; } };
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
    setAdminLeftActive: v => { adminLeftActive = v; },
    getFallbackClicks: () => fallbackClicked,
  };
}

test("role-gate: 기본값은 viewer(잠금)이며 기존 Supabase 세션 유효 시 자동 admin 전환", async () => {
  const dom = makeFakeDom();
  const gate = createRoleGate({
    document: dom.doc,
    storage: dom.storage,
    createStore: () => ({ access: async () => Date.now() + 3600000 }),
  });
  const role = await gate.mount();
  assert.equal(role, "admin");
  assert.equal(dom.doc.body.classList.contains("em-admin"), true);
  assert.equal(dom.doc.documentElement.dataset.role, "admin");
  assert.equal(dom.els.emAuthBtn.textContent, "🔓 관리자");
});

test("role-gate: 키 입력 성공 시 admin 전환, 잘못된 키(403)는 거부, 잠금 시 기본 뷰 복귀", async () => {
  const dom = makeFakeDom();
  const gate = createRoleGate({
    document: dom.doc,
    storage: dom.storage,
    createStore: () => ({
      access: async () => 0,
      unlock: async key => {
        if (key !== "secret-key") throw Object.assign(new Error("forbidden"), { status: 403 });
        return { ok: true };
      },
    }),
  });
  assert.equal(await gate.mount(), "viewer");
  assert.equal(dom.doc.body.classList.contains("em-admin"), false);

  // 버튼 클릭 → 모달 열림
  dom.els.emAuthBtn.onclick();
  assert.equal(dom.els.emAuthModal.hidden, false);

  // 오답 키 입력
  dom.els.emAuthKey.value = "wrong";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "viewer");
  assert.match(dom.els.emAuthStatus.textContent, /올바르지 않습니다/);

  // 정답 키 입력 → admin 활성화 및 모달 닫힘
  dom.els.emAuthKey.value = "secret-key";
  await dom.els.emAuthForm.onsubmit({ preventDefault() {} });
  assert.equal(gate.getRole(), "admin");
  assert.equal(dom.doc.body.classList.contains("em-admin"), true);
  assert.equal(dom.els.emAuthModal.hidden, true);

  // 관리자 전용 뷰(pvForecast) 보던 중 잠금 전환 시 todayHourly로 자동 복귀
  dom.setAdminLeftActive(true);
  dom.els.emAuthBtn.onclick();
  assert.equal(gate.getRole(), "viewer");
  assert.equal(dom.doc.body.classList.contains("em-admin"), false);
  assert.equal(dom.storage.getItem(MANUAL_LOCK_KEY), "1");
  assert.equal(dom.getFallbackClicks(), 1);
});
