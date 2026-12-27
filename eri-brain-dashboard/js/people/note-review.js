// SPDX-License-Identifier: MPL-2.0
/**
 * «Notes to review» on a contact's card, and the global «Review imported notes» list of the contacts page.
 *
 * Two modes of one controller: `person` (the panel under a card; it hides itself when there is nothing to settle or the service is
 * off) and `global` (a banner with the count of waiting notes and a list to settle one by one or in bulk). Every note is `Confirm`
 * (it may enter search and the assistant) or `Keep private` (it stays out). A bulk button shows the count it will act on (a dry run
 * first) and needs a second click; the second click carries that count back, so a list that changed meanwhile is refused.
 *
 * `h` is {t}; the text of a note goes through `esc`. `api` is `reviewApi({call, user})` below, injected so tests need no network.
 */
import * as M from './note-review-model.js';

const escHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const qs = (o) => { const p = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v)); const s = p.toString(); return s ? `?${s}` : ''; };
const PAGE = 20;

export function reviewApi({ call, user }) {
  return {
    summary: () => call(`/v1/pim/note-review${qs({ user_id: user() })}`, {}),
    notes: (o = {}) => call(`/v1/pim/note-review/notes${qs({ person_id: o.person, limit: o.limit, offset: o.offset, user_id: user() })}`, {}),
    act: (action, target, extra) => call('/v1/pim/note-review', { method: 'POST', body: M.actionBody(action, target, user(), extra) }),
    dismiss: (person, extra) => call('/v1/pim/import-review/dismiss', { method: 'POST', body: M.dismissBody(user(), person, extra) }),
  };
}

// every piece of markup is built by a function whose name ends in `Html` and puts each value through escHtml
const btnHtml = (cls, act, label, extraHtml = '') => `<button type="button" class="cr-btn cr-btn--sm ${escHtml(cls)}" data-nr="${escHtml(act)}" ${extraHtml}>${escHtml(label)}</button>`;
const idAttr = (id) => `data-id="${escHtml(id)}"`;
const actsHtml = (innerHtml) => `<div class="cr-pim-acts">${innerHtml}</div>`;
const hintHtml = (text) => `<p class="cr-hint">${escHtml(text)}</p>`;
const sectionHtml = (innerHtml) => `<section class="cr-block cr-pim" aria-labelledby="nr-h">${innerHtml}</section>`;
const headHtml = (title, actionsHtml = '') => { const wrapHtml = actionsHtml ? actsHtml(actionsHtml) : ''; return `<div class="cr-pim-head"><h3 class="cr-label" id="nr-h">${escHtml(title)}</h3>${wrapHtml}</div>`; };

function noteHtml(h, n, global) {
  const whoHtml = global ? `<button type="button" class="cr-link" data-nr="open" data-id="${escHtml(n.personId)}">${escHtml(n.person || '—')}</button>` : '';
  const noteActsHtml = actsHtml(btnHtml('', 'confirm', h.t('tab.crm_review.confirm'), idAttr(n.id)) + btnHtml('', 'keep', h.t('tab.crm_review.keep_private'), idAttr(n.id)));
  return `<div class="cr-note" data-note="${escHtml(n.id)}">${whoHtml}<p class="cr-note-body">${escHtml(n.body)}</p>${noteActsHtml}</div>`;
}

/** A bulk button: once armed its label shows the count and says «click again», and a Cancel appears beside it. */
function bulkHtml(h, st, key, act, label) {
  const armed = !!(st.armed && st.armed.key === key);
  const text = armed ? h.t('tab.crm_review.again', { count: st.armed.count }) : label;
  return btnHtml(armed ? 'cr-btn--danger' : '', act, text, `aria-pressed="${armed}"`) + (armed ? btnHtml('', 'disarm', h.t('tab.crm_review.cancel')) : '');
}

function statusHtml(h, st) {
  const err = st.error ? `<p class="cr-none" role="alert">${escHtml(h.t('tab.crm_review.failed', { message: st.error }))}</p>` : '';
  const live = st.done ? `<p class="cr-hint" role="status">${escHtml(h.t('tab.crm_review.done', { count: st.done }))}</p>` : '';
  return live + err;
}

function globalHtml(h, st) {
  const total = st.total || 0; const imp = st.imports || 0;
  if (!total && !imp && !st.done) return '';
  const toggle = total || imp ? btnHtml('', 'toggle', st.open ? h.t('tab.crm_review.hide') : h.t('tab.crm_review.review'), `aria-expanded="${!!st.open}"`) : '';
  const bannerText = h.t('tab.crm_review.banner', { count: total }) + (imp ? ` ${h.t('tab.crm_review.import_banner', { count: imp })}` : '');
  const headHtmlStr = headHtml(h.t('tab.crm_review.global_title'), toggle) + hintHtml(bannerText) + statusHtml(h, st);
  if (!st.open) return sectionHtml(headHtmlStr);
  const bulk = total ? actsHtml(bulkHtml(h, st, 'all-confirm', 'bulk-confirm', h.t('tab.crm_review.confirm_all', { count: total })) + bulkHtml(h, st, 'all-keep', 'bulk-keep', h.t('tab.crm_review.keep_all', { count: total }))) : '';
  const imports = imp ? actsHtml(bulkHtml(h, st, 'imports', 'bulk-dismiss', h.t('tab.crm_review.dismiss_all', { count: imp }))) + hintHtml(h.t('tab.crm_review.import_hint')) : '';
  const list = (st.notes || []).map((n) => noteHtml(h, n, true)).join('');
  const more = st.more ? actsHtml(btnHtml('', 'more', h.t('tab.crm_review.more'))) : '';
  return sectionHtml(headHtmlStr + hintHtml(h.t('tab.crm_review.hint')) + bulk + imports + list + more);
}

function personHtml(h, st) {
  const notes = st.notes || [];
  const imp = st.imports || 0;
  if (!notes.length && !imp) return '';
  const bulk = notes.length > 1 ? actsHtml(bulkHtml(h, st, 'p-confirm', 'bulk-confirm', h.t('tab.crm_review.confirm_all', { count: notes.length })) + bulkHtml(h, st, 'p-keep', 'bulk-keep', h.t('tab.crm_review.keep_all', { count: notes.length }))) : '';
  const dismissHtml = actsHtml(btnHtml('', 'dismiss', h.t('tab.crm_review.dismiss')));
  const imported = imp ? `<div class="cr-note"><p class="cr-note-body">${escHtml(h.t('tab.crm_review.card_import'))}</p>${dismissHtml}</div>` : '';
  return sectionHtml(headHtml(h.t('tab.crm_review.card_title')) + (notes.length ? hintHtml(h.t('tab.crm_review.hint')) : '') + statusHtml(h, st) + bulk + notes.map((n) => noteHtml(h, n, false)).join('') + imported);
}

export function reviewHtml(h, st, mode) {
  return mode === 'global' ? globalHtml(h, st) : personHtml(h, st);
}

/**
 * @param host   the element to fill
 * @param opts   {api, h, mode: 'person'|'global', personId?, isCurrent?, onChange?(), open?(id)}
 * @returns      {destroy, reload}
 */
export function mountNoteReview(host, opts) {
  const { api, h, mode } = opts;
  const alive = () => (opts.isCurrent ? opts.isCurrent() : true);
  const st = { notes: [], more: false, total: 0, imports: 0, open: false, armed: null, error: '', done: 0, busy: false };
  const draw = () => { if (alive()) host.innerHTML = reviewHtml(h, st, mode); };
  const fail = (e) => { st.error = String((e && e.message) || e); st.armed = null; draw(); };

  async function load() {
    try {
      if (mode === 'person') {
        const r = await api.notes({ person: opts.personId, limit: 100 });
        if (!alive()) return;
        st.notes = M.notesOf(r); st.imports = M.dismissable(r).length; st.more = !!r.more;
      } else {
        const s = await api.summary();
        if (!alive()) return;
        st.total = Number(s.notes_to_review) || 0; st.imports = M.importCount(s);
        if (st.open && st.total) { const r = await api.notes({ limit: PAGE, offset: 0 }); st.notes = M.notesOf(r); st.more = !!r.more; } else { st.notes = []; st.more = false; }
      }
      st.error = '';
      draw();
    } catch (e) {
      if (!alive()) return;
      if (M.hiddenError(e)) { host.innerHTML = ''; return; }
      fail(e);
    }
  }
  const changed = async (n) => { st.armed = null; st.done = n; await load(); if (opts.onChange) opts.onChange(); };
  const target = () => (mode === 'person' ? { person: opts.personId } : { all: true });

  async function bulk(key, kind) {
    const c = M.clickBulk(st.armed, key);
    try {
      if (c.arm) {
        // the first click only asks how many it would touch, then waits for the second
        const r = key === 'imports' ? await api.dismiss(null, { dry_run: true }) : await api.act(kind, target(), { dry_run: true });
        st.armed = { key, count: r.count }; st.error = ''; draw(); return;
      }
      const count = st.armed.count;
      const r = key === 'imports' ? await api.dismiss(null, { expect_count: count }) : await api.act(kind, target(), { expect_count: count });
      await changed(r.count);
    } catch (e) { fail(e); }
  }

  const onClick = async (e) => {
    const b = e.target.closest('[data-nr]');
    if (!b || !host.contains(b)) return;
    const a = b.dataset.nr; const id = Number(b.dataset.id);
    if (a === 'open') { if (opts.open) opts.open(id); return; }
    if (a === 'disarm') { st.armed = null; draw(); return; }
    if (a === 'toggle') { st.open = !st.open; st.armed = null; if (st.open) await load(); else draw(); return; }
    if (a === 'more') { try { const r = await api.notes({ limit: PAGE, offset: st.notes.length }); st.notes = st.notes.concat(M.notesOf(r)); st.more = !!r.more; draw(); } catch (err) { fail(err); } return; }
    if (a === 'confirm' || a === 'keep') {
      st.armed = null;
      try { const r = await api.act(a === 'confirm' ? 'confirm' : 'keep_private', { ids: [id] }); await changed(r.count); } catch (err) { fail(err); }
      return;
    }
    if (a === 'dismiss') { st.armed = null; try { const r = await api.dismiss(opts.personId, {}); await changed(r.count); } catch (err) { fail(err); } return; }
    if (a === 'bulk-confirm') { await bulk(mode === 'person' ? 'p-confirm' : 'all-confirm', 'confirm'); return; }
    if (a === 'bulk-keep') { await bulk(mode === 'person' ? 'p-keep' : 'all-keep', 'keep_private'); return; }
    if (a === 'bulk-dismiss') { await bulk('imports', null); }
  };
  host.addEventListener('click', onClick);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); } };
}
