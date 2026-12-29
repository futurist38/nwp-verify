/* Personal / Admin view gate (Option A).
 * Reuses existing Supabase EnergySharedStore (energy_unlock) so no extra backend is needed.
 * Elements marked with [data-admin-only] are hidden unless body has class "em-admin".
 */
(function (root) {
  'use strict';

  const MANUAL_LOCK_KEY = 'kpx-energy-role-locked-v1';

  function createRoleGate(opts) {
    const doc = (opts && opts.document) || root.document;
    const storage = (opts && opts.storage) || root.sessionStorage;
    const storeFactory = (opts && opts.createStore) || (() => (
      typeof root.EnergySharedStore === 'function' ? new root.EnergySharedStore() : null
    ));

    let role = 'viewer';
    let store = null;

    function getStore() {
      if (!store) store = storeFactory();
      return store;
    }

    function applyRole(nextRole) {
      role = nextRole === 'admin' ? 'admin' : 'viewer';
      const isAdmin = role === 'admin';
      if (doc.body && doc.body.classList) {
        doc.body.classList.toggle('em-admin', isAdmin);
      }
      if (doc.documentElement && doc.documentElement.dataset) {
        doc.documentElement.dataset.role = role;
      }
      const btn = doc.getElementById('emAuthBtn');
      if (btn) {
        btn.textContent = isAdmin ? '🔓 관리자' : '🔒';
        btn.title = isAdmin ? '관리자 전용 화면 표시 중 (클릭 시 일반 화면 전환)' : '관리자 로그인 (전용 기능 표시)';
        btn.setAttribute('aria-pressed', isAdmin ? 'true' : 'false');
        btn.classList.toggle('on', isAdmin);
      }
      if (!isAdmin) {
        // 활성 탭이나 좌측 뷰가 관리자 전용이면 기본 화면으로 복귀
        const activeAdminTab = doc.querySelector && doc.querySelector('#tabs button[data-admin-only].on');
        if (activeAdminTab) {
          const fallbackTab = doc.querySelector('#tabs button[data-tab="energy"]');
          if (fallbackTab && typeof fallbackTab.click === 'function') fallbackTab.click();
        }
        const activeAdminLeft = doc.querySelector && doc.querySelector('#emLeftViewBar button[data-admin-only].on');
        if (activeAdminLeft) {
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
      const input = doc.getElementById('emAuthKey');
      if (status) status.textContent = '';
      if (open && input) {
        input.value = '';
        if (typeof input.focus === 'function') input.focus();
      }
    }

    async function checkExisting() {
      applyRole('viewer');
      try {
        if (storage && storage.getItem(MANUAL_LOCK_KEY) === '1') return 'viewer';
      } catch {}
      const s = getStore();
      if (!s || typeof s.access !== 'function') return 'viewer';
      try {
        const until = await s.access();
        if (until) return applyRole('admin');
      } catch {}
      return 'viewer';
    }

    async function unlockWithKey(key) {
      const trimmed = String(key || '').trim();
      if (!trimmed) throw Object.assign(new Error('empty_key'), { status: 400 });
      const s = getStore();
      if (!s || typeof s.unlock !== 'function') {
        throw Object.assign(new Error('store_unavailable'), { status: 503 });
      }
      await s.unlock(trimmed);
      try { if (storage) storage.removeItem(MANUAL_LOCK_KEY); } catch {}
      applyRole('admin');
      return 'admin';
    }

    function lockToViewer() {
      try { if (storage) storage.setItem(MANUAL_LOCK_KEY, '1'); } catch {}
      return applyRole('viewer');
    }

    function mount() {
      const btn = doc.getElementById('emAuthBtn');
      const modal = doc.getElementById('emAuthModal');
      const form = doc.getElementById('emAuthForm');
      const input = doc.getElementById('emAuthKey');
      const submit = doc.getElementById('emAuthSubmit');
      const cancel = doc.getElementById('emAuthCancel');
      const status = doc.getElementById('emAuthStatus');

      if (btn) {
        btn.onclick = () => {
          if (role === 'admin') {
            lockToViewer();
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
          const key = input ? input.value.trim() : '';
          if (!key) {
            if (status) status.textContent = '관리자 키를 입력하세요.';
            if (input && typeof input.focus === 'function') input.focus();
            return;
          }
          if (input) input.disabled = true;
          if (submit) submit.disabled = true;
          if (status) status.textContent = '키를 확인하고 있습니다…';
          try {
            await unlockWithKey(key);
            setModalOpen(false);
          } catch (err) {
            if (status) {
              status.textContent = err && err.status === 403
                ? '키가 올바르지 않습니다.'
                : '인증 서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.';
            }
            if (input && typeof input.select === 'function') input.select();
          } finally {
            if (input) input.disabled = false;
            if (submit) submit.disabled = false;
          }
        };
      }
      return checkExisting();
    }

    return {
      mount,
      checkExisting,
      unlockWithKey,
      lockToViewer,
      applyRole,
      getRole: () => role,
    };
  }

  root.createRoleGate = createRoleGate;

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = { createRoleGate, MANUAL_LOCK_KEY };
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
