// SPDX-License-Identifier: MPL-2.0
/** ERI Finance (new web UI), what the screens of «Budget e cassa» share: the settled read, the in-place «missing» line and the tabs of the zone. */
import { escHtml } from '../finance/esc.js';
import { routeHref } from './router.js';
import { partMissingHtml } from './parts.js';

const kindOf = e => (e && e.kind) || 'error';
/** A read that never rejects: `{ ok }` or `{ error: kind }` (an abort still propagates). */
export const settled = async p => { try { return { ok: await p }; } catch (e) { if (e && e.name === 'AbortError') throw e; return { error: kindOf(e) }; } };

/** The quiet line of a part that failed: switched off for this person, or a real error. */
export function missingHtml(h, part) {
  const off = part && part.error && (part.error === 'disabled' || part.error === 'not_found' || part.error === 'unavailable');
  return partMissingHtml(h, off ? 'finance.cash.part_off' : 'finance.cash.part_error');
}

/** The tabs of the zone as links (back button and bookmarks work); «Flussi» goes to the classic history view. */
export function tabsHtml(h, current, asOf = '') {
  const link = (id, label, href) => `<a class="fa-tab" href="${escHtml(href)}"${current === id ? ' aria-current="page"' : ''}>${escHtml(label)}</a>`;
  const when = asOf ? `<span class="fa-muted fa-asof">${escHtml(h.t('finance.cash.as_of', { date: h.f.day(asOf) }))}</span>` : '';
  return `<div class="fa-tabrow"><nav class="fa-tabs" aria-label="${escHtml(h.t('finance.cash.tabs_label'))}">` +
    link('month', h.t('finance.cash.tab.month'), routeHref('flows', 'month')) + link('cash', h.t('finance.cash.tab.cash'), routeHref('flows', 'cash')) +
    link('flows', h.t('finance.cash.tab.flows'), routeHref('legacy')) + `</nav><span class="fa-tabrow-end">${String(when)}<a class="fa-link" href="${escHtml(routeHref('roles'))}">${escHtml(h.t('finance.app.nav.roles'))}</a> <a class="fa-link" href="${escHtml(routeHref('settings'))}">${escHtml(h.t('finance.app.nav.settings'))}</a></span></div>`;
}

/** The value of a named field of a form (`checkbox` → boolean), read through the form's own `querySelector` so a fake form drives it in the node tests. */
export function field(form, name) {
  const el = form && form.querySelector ? form.querySelector(`[name="${name}"]`) : null;
  if (!el) return '';
  return el.type === 'checkbox' ? !!el.checked : String(el.value == null ? '' : el.value);
}

/** «12,50» or «12.5» → 1250 cents; anything else (negative, text, more than two decimals) → null. */
export function toCents(text) {
  const m = /^(\d{1,7})(?:[.,](\d{1,2}))?$/.exec(String(text || '').trim());
  return m ? Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0') || 0) : null;
}
