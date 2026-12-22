// SPDX-License-Identifier: MPL-2.0
/**
 * Behaviour of the Connections page: opening/closing the manage and «Add
 * connection» dialogs, the search filter, the overflow menu. No network here:
 * saving, testing and unlinking stay in connector-forms.js and are reached through
 * the same `data-action` buttons as before.
 *
 * Slot for a guided connect flow: picking a service that has its own flow does
 * not hard-wire anything. It scrolls to the service's section (the existing
 * card) and fires `eri:connect-request` on the hub, with `detail.kind`, so a
 * dialog component (e.g. a GitHub device-flow one) can listen and open itself.
 */
import { t } from '../i18n.js';
import { matches } from './conn-model.js';
import { stateHtml } from './conn-ui.js';
import { reloadCurrentForms } from './connector-forms.js';

const open = dlg => { if (dlg && !dlg.open) { if (typeof dlg.showModal === 'function') dlg.showModal(); else dlg.setAttribute('open', ''); } };
const close = dlg => { if (dlg && dlg.open) { if (typeof dlg.close === 'function') dlg.close(); else dlg.removeAttribute('open'); } };

/** Hide what does not match the search box; groups with nothing visible go too. */
export function applyFilter(hub) {
  const q = hub.querySelector('[data-conn-q]')?.value || '';
  let shown = 0;
  hub.querySelectorAll('[data-conn][data-search]').forEach(el => {
    const ok = matches(q, el.dataset.search);
    el.hidden = !ok;
    if (ok) shown++;
  });
  hub.querySelectorAll('[data-conn-group]').forEach(g => { g.hidden = !g.querySelector('[data-conn]:not([hidden])'); });
  const none = hub.querySelector('[data-conn-nomatch]');
  if (none) {
    const miss = q.trim() && !shown;
    none.hidden = !miss;
    none.innerHTML = miss ? stateHtml('empty', t('tab.sistema.hub.no_match', { query: q.trim() }))
      + `<button type="button" class="btn btn-sm" data-conn-clear>${t('tab.sistema.hub.clear_search')}</button>` : '';
  }
}

function filterPicks(dlg) {
  const q = dlg.querySelector('[data-conn-pick-q]')?.value || '';
  dlg.querySelectorAll('[data-conn-pick-li]').forEach(li => { li.hidden = !matches(q, li.dataset.search); });
}

/**
 * `pick(kind)` is called after the picker closes; it decides what a logo opens.
 */
export function wireHub(hub, { pick }) {
  hub.onclick = e => {
    const el = e.target;
    // click on the dialog's own backdrop closes it
    if (el.tagName === 'DIALOG' && el.classList.contains('conn-dialog')) { close(el); return; }
    hub.querySelectorAll('[data-conn-more][open]').forEach(d => { if (!d.contains(el)) d.removeAttribute('open'); });
    const b = el.closest('button, summary');
    if (!b) return;
    if (b.matches('.conn-mi')) b.closest('[data-conn-more]')?.removeAttribute('open');
    if (b.dataset.connOpen !== undefined) open(b.closest('.conn-card')?.querySelector('dialog.conn-dialog'));
    else if (b.dataset.connClose !== undefined) close(b.closest('dialog'));
    else if (b.dataset.connAdd !== undefined) open(hub.querySelector('[data-conn-add-dialog]'));
    else if (b.dataset.connPick !== undefined) {
      close(b.closest('dialog'));
      pick(b.dataset.connPick);
    } else if (b.dataset.connRetry !== undefined) reloadCurrentForms();
    else if (b.dataset.connClear !== undefined) {
      const q = hub.querySelector('[data-conn-q]'); if (q) { q.value = ''; applyFilter(hub); q.focus(); }
    }
  };
  hub.oninput = e => {
    if (e.target.matches('[data-conn-q]')) applyFilter(hub);
    else if (e.target.matches('[data-conn-pick-q]')) filterPicks(e.target.closest('dialog'));
  };
  hub.onkeydown = e => {
    if (e.key !== 'Escape') return;
    const m = hub.querySelector('[data-conn-more][open]');
    if (m) { m.removeAttribute('open'); m.querySelector('summary')?.focus(); e.stopPropagation(); }
  };
}

/** Bring a card's manage dialog up (used by «focus» jumps and the picker). */
export function openCard(root, key) {
  const dlg = root.querySelector(`.conn-card[data-svc="${CSS.escape(key)}"] dialog.conn-dialog`);
  if (!dlg) return false;
  open(dlg);
  return true;
}
