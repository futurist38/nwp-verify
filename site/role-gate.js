/* Role-based UI view gate (Option A: client-side UI differentiation).
 * Roles:
 *   - "guest": default public view
 *   - "user" : public + [data-role-min="user"]
 *   - "admin": all views ([data-role-min="user"], [data-role-min="admin"], [data-admin-only])
 */
(function (root) {
  'use strict';

  const STORAGE_KEY = 'kpx-energy-login-role-v2';
  const CREDENTIAL_HASHES = {
    '116c32ccd637f39d2ce7ccf55a16ac6ba3cd2e05176a3fee16ebb2a9271d4223': 'admin',
    '79673207714ff228a6563544963cdeb3fc84fd032b2f4e1dcc93f636f5c004dd': 'user',
  };

  async function sha256Hex(text) {
    if (root.crypto && root.crypto.subtle && typeof root.TextEncoder === 'function') {
      const buf = await root.crypto.subtle.digest('SHA-256', new root.TextEncoder().encode(text));
      return Array.from(new Uint8Array(buf), b => b.toString(16).padStart(2, '0')).join('');
    }
    if (typeof require === 'function') {
      return require('node:crypto').createHash('sha256').update(text, 'utf8').digest('hex');
    }
    throw new Error('sha256_unavailable');
  }

  function createRoleGate(opts) {
    const doc = (opts && opts.document) || root.document;
    const storage = (opts && opts.storage) || root.localStorage;

    let role = 'guest';

    function applyRole(nextRole) {
      role = (nextRole === 'admin' || nextRole === 'user') ? nextRole : 'guest';
      const isAdmin = role === 'admin';
      const isUser = role === 'user';
      if (doc.body && doc.body.classList) {
        doc.body.classList.toggle('em-admin', isAdmin);
        doc.body.classList.toggle('em-role-admin', isAdmin);
        doc.body.classList.toggle('em-role-user', isUser);
      }
      if (doc.documentElement && doc.documentElement.dataset) {
        doc.documentElement.dataset.role = role;
      }
      const btn = doc.getElementById('emAuthBtn');
      if (btn) {
        if (isAdmin) {
          btn.textContent = '🔓 admin';
          btn.title = '관리자(전체 기능) 로그인 중 · 클릭 시 로그아웃';
        } else if (isUser) {
          btn.textContent = '👤 user';
          btn.title = '사용자(일부 기능) 로그인 중 · 클릭 시 로그아웃';
        } else {
          btn.textContent = '🔒 로그인';
          btn.title = '로그인하여 추가 기능 표시';
        }
        btn.setAttribute('aria-pressed', role !== 'guest' ? 'true' : 'false');
        btn.classList.toggle('on', isAdmin);
        btn.classList.toggle('user', isUser);
      }
      if (!isAdmin && doc.querySelector) {
        const hiddenSel = isUser
          ? '[data-admin-only].on, [data-role-min="admin"].on'
          : '[data-admin-only].on, [data-role-min="admin"].on, [data-role-min="user"].on';
        if (doc.querySelector('#tabs button' + hiddenSel.replace(/,/g, ', #tabs button'))) {
          const fallbackTab = doc.querySelector('#tabs button[data-tab="energy"]');
          if (fallbackTab && typeof fallbackTab.click === 'function') fallbackTab.click();
        }
        if (doc.querySelector('#emLeftViewBar button' + hiddenSel.replace(/,/g, ', #emLeftViewBar button'))) {
          const fallbackLeft = doc.querySelector('#emLeftViewBar button[data-leftview="todayHourly"]');
          if (fallbackLeft && typeof fallbackLeft.click === 'function') fallbackLeft.click();
        }
      }
      if (typeof root.dispatchEvent === 'function' && typeof root.CustomEvent === 'function') {
        root.dispatchEvent(new root.CustomEvent('em-role-change', { detail: { role } }));
      }
      return role;
    }

    function setModalOpen(open) {
      const modal = doc.getElementById('emAuthModal');
      if (!modal) return;
      modal.hidden = !open;
      const status = doc.getElementById('emAuthStatus');
      const idInput = doc.getElementById('emAuthId');
      const pwInput = doc.getElementById('emAuthKey');
      if (status) status.textContent = '';
      if (open) {
        if (idInput) idInput.value = '';
        if (pwInput) pwInput.value = '';
        if (idInput && typeof idInput.focus === 'function') idInput.focus();
      }
    }

    function loadSaved() {
      let saved = 'guest';
      try {
        const raw = storage && storage.getItem(STORAGE_KEY);
        if (raw === 'admin' || raw === 'user') saved = raw;
      } catch {}
      return applyRole(saved);
    }

    async function login(id, pw) {
      const cleanId = String(id || '').trim();
      const cleanPw = String(pw || '');
      if (!cleanId || !cleanPw) {
        throw Object.assign(new Error('empty_credentials'), { status: 400 });
      }
      const digest = await sha256Hex(`${cleanId}:${cleanPw}`);
      const matched = CREDENTIAL_HASHES[digest];
      if (!matched) {
        throw Object.assign(new Error('invalid_credentials'), { status: 403 });
      }
      try { if (storage) storage.setItem(STORAGE_KEY, matched); } catch {}
      return applyRole(matched);
    }

    function logout() {
      try { if (storage) storage.removeItem(STORAGE_KEY); } catch {}
      return applyRole('guest');
    }

    function mount() {
      const btn = doc.getElementById('emAuthBtn');
      const modal = doc.getElementById('emAuthModal');
      const form = doc.getElementById('emAuthForm');
      const idInput = doc.getElementById('emAuthId');
      const pwInput = doc.getElementById('emAuthKey');
      const submit = doc.getElementById('emAuthSubmit');
      const cancel = doc.getElementById('emAuthCancel');
      const status = doc.getElementById('emAuthStatus');

      if (btn) {
        btn.onclick = () => {
          if (role !== 'guest') {
            logout();
          } else {
            setModalOpen(true);
          }
        };
      }
      if (cancel) {
        cancel.onclick = () => setModalOpen(false);
      }
      if (modal) {
        modal.onclick = (e) => {
          if (e && e.target === modal) setModalOpen(false);
        };
      }
      if (form) {
        form.onsubmit = async (e) => {
          if (e && typeof e.preventDefault === 'function') e.preventDefault();
          const uid = idInput ? idInput.value.trim() : '';
          const upw = pwInput ? pwInput.value : '';
          if (!uid || !upw) {
            if (status) status.textContent = '아이디와 비밀번호를 모두 입력하세요.';
            if (idInput && !uid && typeof idInput.focus === 'function') idInput.focus();
            else if (pwInput && typeof pwInput.focus === 'function') pwInput.focus();
            return;
          }
          if (idInput) idInput.disabled = true;
          if (pwInput) pwInput.disabled = true;
          if (submit) submit.disabled = true;
          if (status) status.textContent = '확인 중…';
          try {
            await login(uid, upw);
            setModalOpen(false);
          } catch (err) {
            if (status) {
              status.textContent = err && err.status === 403
                ? '아이디 또는 비밀번호가 올바르지 않습니다.'
                : '로그인 처리 중 오류가 발생했습니다.';
            }
            if (pwInput) {
              pwInput.value = '';
              if (typeof pwInput.focus === 'function') pwInput.focus();
            }
          } finally {
            if (idInput) idInput.disabled = false;
            if (pwInput) pwInput.disabled = false;
            if (submit) submit.disabled = false;
          }
        };
      }
      return loadSaved();
    }

    return {
      mount,
      loadSaved,
      login,
      logout,
      applyRole,
      getRole: () => role,
    };
  }

  root.createRoleGate = createRoleGate;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { createRoleGate, STORAGE_KEY, sha256Hex };
  } else if (root.document) {
    const gate = createRoleGate();
    root.energyRoleGate = gate;
    if (root.document.readyState === 'loading') {
      root.document.addEventListener('DOMContentLoaded', () => gate.mount(), { once: true });
    } else {
      gate.mount();
    }
  }
})(globalThis);
