// SPDX-License-Identifier: MPL-2.0
/**
 * The people screens as pure HTML strings (the pattern of mail-app): `h` is `{t, d, n}` (translate, date, number), every value that
 * came from a person or a server goes through `esc`. No DOM, no fetch: tests/people-views.test.mjs draws them with the real catalogs.
 */
import * as M from './model.js';
import { REL_TYPES, SIDED, SIDES, IX_KINDS, SOURCES, aroundParts } from './model.js';
import { parseIso } from '../tabs/crm-heat-model.js';

export const escHtml = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const day = (h, iso, o = { dateStyle: 'medium' }) => { const dt = parseIso(String(iso || '').slice(0, 10)); return dt ? h.d(dt, { timeZone: 'UTC', ...o }) : ''; };
/** The catalog key of a relation type: «other» would read as a plural form (`_other`), so that one is spelled out. */
export const relKey = (code) => (code === 'other' ? 'other_type' : code);
export const relWord = (h, code, side) => h.t(`tab.crm.relty_${relKey(code)}`, null, code) + (side ? ` · ${h.t(`tab.crm.rel_side_${side}`, null, side)}` : '');
const btnHtml = (cls, act, label, extra = '') => `<button type="button" class="${cls}" data-pim="${act}" ${extra}>${escHtml(label)}</button>`;
const sectionHtml = (id, title, head, body) => `<section class="cr-block cr-pim" id="${id}" aria-labelledby="${id}-h">
  <div class="cr-pim-head"><h3 class="cr-label" id="${id}-h">${escHtml(title)}</h3><div class="cr-pim-acts">${head || ''}</div></div>${body}</section>`;
const note = (h, key) => `<p class="cr-hint">${escHtml(h.t(key))}</p>`;

// ── relations ────────────────────────────────────────────────────────────────

function relItemHtml(h, e, { confirm = false } = {}) {
  return `<li class="cr-rel-item${e.source === 'proposed' ? ' is-proposed' : ''}">
    <span class="cr-rel-type">${escHtml(relWord(h, e.is, e.side))}</span>
    <button type="button" class="cr-link" data-pim="open" data-id="${escHtml(e.person_id)}">${escHtml(e.name || '—')}</button>
    ${e.scope === 'others' ? `<span class="cr-chip" title="${escHtml(h.t('tab.crm.pim_scope_others_hint'))}">${escHtml(h.t('tab.crm.pim_scope_others'))}</span>` : ''}
    <span class="cr-rel-acts">
      ${confirm ? btnHtml('cr-btn cr-btn--sm', 'rel-confirm', h.t('tab.crm.pim_confirm'), `data-id="${escHtml(e.person_id)}" data-type="${escHtml(e.is)}" aria-label="${escHtml(h.t('tab.crm.pim_confirm_rel', { name: e.name }))}"`) : ''}
      ${btnHtml('icon-btn cr-x', 'rel-remove', confirm ? h.t('tab.crm.pim_dismiss') : '×', `data-id="${escHtml(e.person_id)}" data-type="${escHtml(e.is)}" aria-label="${escHtml(h.t(confirm ? 'tab.crm.pim_dismiss_rel' : 'tab.crm.pim_remove_rel', { name: e.name }))}"`)}
    </span></li>`;
}

function sentence(h, e) {
  const p = aroundParts(e);
  const rel = relWord(h, p.rel).toLowerCase() + (p.side ? ` (${h.t(`tab.crm.rel_side_${p.side}`, null, p.side)})` : '');
  return h.t('tab.crm.pim_around_sentence', { a: p.a, rel, b: p.b });
}

/** `v`: {tree: treeView(), suggestions: [], people: [{id,name}], form: bool, error, busy} */
export function relationsHtml(h, v) {
  const t = v.tree;
  const head = btnHtml('cr-btn', 'rel-add', h.t('tab.crm.pim_rel_add'), `aria-expanded="${v.form ? 'true' : 'false'}" aria-controls="cr-rel-form"`)
    + btnHtml('cr-btn', 'rel-suggest', h.t('tab.crm.pim_rel_suggest'), v.busy ? 'disabled' : '');
  const list = (items, title) => (items.length ? `<h4 class="cr-sub">${escHtml(title)}</h4><ul class="cr-rel-list">${items.map((e) => relItemHtml(h, e)).join('')}</ul>` : '');
  let body = '';
  if (t.proposed.length) {
    body += `<div class="cr-pim-prop" role="group" aria-label="${escHtml(h.t('tab.crm.pim_to_confirm'))}"><h4 class="cr-sub">${escHtml(h.t('tab.crm.pim_to_confirm'))}</h4>
      <p class="cr-hint">${escHtml(h.t('tab.crm.pim_rel_proposed_hint'))}</p>
      <ul class="cr-rel-list">${t.proposed.map((e) => relItemHtml(h, e, { confirm: true })).join('')}</ul></div>`;
  }
  body += list(t.family, h.t('tab.crm.pim_family')) + list(t.others, h.t('tab.crm.pim_others'));
  if (t.around.length || t.aroundProposed.length) {
    body += `<h4 class="cr-sub">${escHtml(h.t('tab.crm.pim_around'))}</h4>${note(h, 'tab.crm.pim_around_hint')}
      <ul class="cr-rel-list cr-rel-around">${[...t.around, ...t.aroundProposed].map((e) => `<li class="${e.source === 'proposed' ? 'is-proposed' : ''}">${escHtml(sentence(h, e))}${e.source === 'proposed' ? ` <span class="cr-chip">${escHtml(h.t('tab.crm.pim_proposed'))}</span>` : ''}</li>`).join('')}</ul>`;
  }
  if (v.suggestions && v.suggestions.length) {
    body += `<div class="cr-pim-prop" role="group" aria-label="${escHtml(h.t('tab.crm.pim_suggestions'))}"><h4 class="cr-sub">${escHtml(h.t('tab.crm.pim_suggestions'))}</h4>
      ${note(h, 'tab.crm.pim_suggestions_hint')}<ul class="cr-rel-list">${v.suggestions.map((s) => `<li>${escHtml(sentence(h, s))}</li>`).join('')}</ul>
      ${btnHtml('cr-btn', 'rel-propose', h.t('tab.crm.pim_suggestions_add'))}</div>`;
  } else if (v.suggested) {
    body += `<p class="cr-hint" role="status">${escHtml(h.t('tab.crm.pim_suggestions_none'))}</p>`;
  }
  if (t.empty && !v.suggestions) body += `<p class="cr-none">${escHtml(h.t('tab.crm.pim_rel_empty'))}</p>`;
  if (v.form) body += relationFormHtml(h, v);
  if (v.error) body += `<p class="cr-none" role="alert">${escHtml(v.error)}</p>`;
  return sectionHtml('cr-rel', h.t('tab.crm.pim_relations'), head, body);
}

function relationFormHtml(h, v) {
  const opts = v.people.map((p) => `<option value="${escHtml(p.id)}">${escHtml(p.name)}</option>`).join('');
  const types = REL_TYPES.map((c) => `<option value="${c}">${escHtml(h.t(`tab.crm.relty_${relKey(c)}`))}</option>`).join('');
  const sides = `<option value="">${escHtml(h.t('tab.crm.pim_side_none'))}</option>${SIDES.map((s) => `<option value="${s}">${escHtml(h.t(`tab.crm.rel_side_${s}`))}</option>`).join('')}`;
  return `<form class="cr-pim-form" id="cr-rel-form" data-pim-form="rel" aria-label="${escHtml(h.t('tab.crm.pim_rel_add'))}">
    <p class="cr-hint">${escHtml(h.t('tab.crm.pim_rel_form_hint', { name: v.selfName || '' }))}</p>
    <label>${escHtml(h.t('tab.crm.pim_rel_who'))}<select name="other" required><option value="">—</option>${opts}</select></label>
    <label>${escHtml(h.t('tab.crm.pim_rel_is'))}<select name="type" required><option value="">—</option>${types}</select></label>
    <label data-side hidden>${escHtml(h.t('tab.crm.pim_side'))}<select name="side">${sides}</select></label>
    <div class="cr-pim-formacts">${btnHtml('cr-btn cr-btn--pri', 'rel-save', h.t('tab.crm.pim_save'), 'data-submit')}${btnHtml('cr-btn', 'rel-cancel', h.t('tab.crm.pim_cancel'))}</div></form>`;
}

// ── timeline ─────────────────────────────────────────────────────────────────

/** The kinds of the filter, in the order a person looks for them: everything, then mail, calls and messages. */
const IX_FILTER = ['', 'mail', 'call', 'message', 'meeting', 'event', 'note', 'photo'];
const IX_ICON = { mail: '✉', call: '☎', message: '❝', meeting: '◉', event: '★', note: '✐', photo: '▣' };

function ixEntryHtml(h, r, editing) {
  const e = M.entryView(r);
  const label = h.t(`tab.crm.heat_kind_${e.kind}`, null, e.kind);
  const countsHtml = e.counts ? `<span class="cr-tl-count">${escHtml(h.t(`tab.crm.pim_ix_n_${e.kind === 'mail' ? 'mail' : 'message'}`, { count: e.counts.n, in: e.counts.in, out: e.counts.out }))}</span>` : '';
  const titleHtml = e.title ? `<span class="cr-tl-sum">${escHtml(e.title)}</span>` : '';
  let textHtml = e.text ? `<span class="cr-tl-text">${escHtml(e.text)}</span>` : '';
  let actsHtml = '';
  if (e.editable) {
    if (editing === e.id) {
      textHtml = `<form class="cr-tl-edit" data-pim-form="ix-text" data-id="${escHtml(e.id)}">
        <label class="cr-vh" for="cr-tl-ed-${escHtml(e.id)}">${escHtml(h.t('tab.crm.pim_ix_text'))}</label>
        <textarea id="cr-tl-ed-${escHtml(e.id)}" name="text" rows="3" maxlength="300">${escHtml(e.text)}</textarea>
        <span class="cr-pim-formacts">${btnHtml('cr-btn cr-btn--sm cr-btn--pri', 'ixt-save', h.t('tab.crm.pim_save'), `data-id="${escHtml(e.id)}"`)}${btnHtml('cr-btn cr-btn--sm', 'ixt-cancel', h.t('tab.crm.pim_cancel'))}</span></form>`;
    } else {
      actsHtml = `<span class="cr-rel-acts">${btnHtml('cr-btn cr-btn--sm', 'ixt-edit', h.t(e.text ? 'tab.crm.pim_ix_edit' : 'tab.crm.pim_ix_write'), `data-id="${escHtml(e.id)}"`)}${e.text ? btnHtml('cr-btn cr-btn--sm', 'ixt-clear', h.t('tab.crm.pim_ix_clear'), `data-id="${escHtml(e.id)}"`) : ''}</span>`;
    }
  }
  return `<li class="cr-tl-item" data-ix="${escHtml(e.id)}">
      <span class="cr-tl-kind" data-kind="${escHtml(e.kind)}"><span class="cr-tl-ico" aria-hidden="true">${escHtml(IX_ICON[e.kind] || '•')}</span> ${escHtml(label)}</span>
      <span class="cr-tl-body">${countsHtml}${titleHtml}${textHtml}
      <span class="cr-tl-meta">${escHtml(day(h, e.date))} · ${escHtml(h.t(`tab.crm.pim_src_${e.source}`, null, e.source))}</span>${actsHtml}</span></li>`;
}

/** `v`: {view: timelineView(), kind, source, form, error, more, loading, editing}. The list is a box of fixed height that scrolls on its
 *  own (the page does not grow with it); older entries come with «load more». */
export function interactionsHtml(h, v) {
  const cur = v.kind || '';
  const chips = IX_FILTER.map((k) => `<button type="button" class="cr-chipbtn" data-pim="ix-kind" data-kind="${k}" aria-pressed="${cur === k}">${escHtml(k ? h.t(`tab.crm.heat_kind_${k}`) : h.t('tab.crm.pim_ix_all'))}</button>`).join('');
  const head = btnHtml('cr-btn', 'ix-add', h.t('tab.crm.pim_ix_add'), `aria-expanded="${v.form ? 'true' : 'false'}" aria-controls="cr-ix-form"`);
  let body = `<div class="cr-pim-filter" role="group" aria-label="${escHtml(h.t('tab.crm.pim_ix_filter'))}">${chips}
    <label class="cr-pim-sel"><span class="cr-vh">${escHtml(h.t('tab.crm.pim_ix_source'))}</span><select data-pim-select="ix-source" aria-label="${escHtml(h.t('tab.crm.pim_ix_source'))}">
      <option value="">${escHtml(h.t('tab.crm.pim_any_source'))}</option>${SOURCES.map((s) => `<option value="${s}"${v.source === s ? ' selected' : ''}>${escHtml(h.t(`tab.crm.pim_src_${s}`))}</option>`).join('')}</select></label></div>`;
  if (!v.view.total) body += `<p class="cr-none">${escHtml(h.t(v.loading ? 'tab.crm.pim_ix_loading' : 'tab.crm.pim_ix_empty'))}</p>`;
  else {
    let listHtml = '';
    for (const g of v.view.groups) {
      const rowsHtml = g.items.map((r) => ixEntryHtml(h, r, v.editing)).join('');
      listHtml += `<h4 class="cr-sub cr-tl-month">${escHtml(day(h, `${g.month}-01`, { month: 'long', year: 'numeric' }))}</h4><ol class="cr-tl">${rowsHtml}</ol>`;
    }
    body += `<div class="cr-tl-scroll" role="region" tabindex="0" aria-label="${escHtml(h.t('tab.crm.pim_timeline'))}">${listHtml}${v.more ? `<p class="cr-tl-more">${btnHtml('cr-btn cr-btn--sm', 'ix-more', h.t(v.loading ? 'tab.crm.pim_ix_loading' : 'tab.crm.pim_ix_more'), v.loading ? 'disabled' : '')}</p>` : ''}</div>`;
  }
  if (v.form) body += `<form class="cr-pim-form" id="cr-ix-form" data-pim-form="ix" aria-label="${escHtml(h.t('tab.crm.pim_ix_add'))}">
    <label>${escHtml(h.t('tab.crm.pim_ix_summary'))}<textarea name="summary" rows="2" maxlength="500" required></textarea></label>
    <label>${escHtml(h.t('tab.crm.pim_ix_kind'))}<select name="kind">${IX_KINDS.map((k) => `<option value="${k}"${k === 'note' ? ' selected' : ''}>${escHtml(h.t(`tab.crm.heat_kind_${k}`))}</option>`).join('')}</select></label>
    <label>${escHtml(h.t('tab.crm.pim_ix_date'))}<input type="date" name="date" value="${escHtml(v.today || '')}"></label>
    <div class="cr-pim-formacts">${btnHtml('cr-btn cr-btn--pri', 'ix-save', h.t('tab.crm.pim_save'), 'data-submit')}${btnHtml('cr-btn', 'ix-cancel', h.t('tab.crm.pim_cancel'))}</div></form>`;
  if (v.error) body += `<p class="cr-none" role="alert">${escHtml(v.error)}</p>`;
  return sectionHtml('cr-ix', h.t('tab.crm.pim_timeline'), head, body);
}

// ── commitments ──────────────────────────────────────────────────────────────

function dueChipHtml(h, c) {
  if (!c.due) return '';
  const cls = c.dueState === 'overdue' ? ' is-overdue' : c.dueState === 'soon' ? ' is-soon' : '';
  const label = c.dueState === 'overdue' ? h.t('tab.crm.pim_due_overdue', { date: day(h, c.due) }) : h.t('tab.crm.pim_due', { date: day(h, c.due) });
  return `<span class="cr-chip${cls}">${escHtml(label)}</span>`;
}

function cmItemHtml(h, c, acts) {
  return `<li class="cr-cm-item" data-cm="${escHtml(c.id)}"><span class="cr-cm-text">${escHtml(c.text)}</span> ${dueChipHtml(h, c)}
    <span class="cr-rel-acts">${acts}</span></li>`;
}

/** `v`: {view: commitmentsView(), form, error} */
export function commitmentsHtml(h, v) {
  const c = v.view;
  const a = (id, act, key, extra = '') => btnHtml(act === 'cm-open' ? 'cr-btn cr-btn--sm cr-btn--pri' : 'cr-btn cr-btn--sm', act, h.t(key), `data-id="${escHtml(id)}" ${extra}`);
  const head = btnHtml('cr-btn', 'cm-add', h.t('tab.crm.pim_cm_add'), `aria-expanded="${v.form ? 'true' : 'false'}" aria-controls="cr-cm-form"`);
  let body = '';
  if (c.proposed.length) {
    body += `<div class="cr-pim-prop" role="group" aria-label="${escHtml(h.t('tab.crm.pim_to_confirm'))}"><h4 class="cr-sub">${escHtml(h.t('tab.crm.pim_to_confirm'))}</h4>
      ${note(h, 'tab.crm.pim_cm_proposed_hint')}<ul class="cr-cm-list">${c.proposed.map((x) => cmItemHtml(h, x, a(x.id, 'cm-open', 'tab.crm.pim_confirm') + a(x.id, 'cm-dismiss', 'tab.crm.pim_dismiss'))).join('')}</ul></div>`;
  }
  const open = (list, title) => (list.length ? `<h4 class="cr-sub">${escHtml(title)}</h4><ul class="cr-cm-list">${list.map((x) => cmItemHtml(h, x, a(x.id, 'cm-done', 'tab.crm.pim_cm_done') + a(x.id, 'cm-dismiss', 'tab.crm.pim_dismiss'))).join('')}</ul>` : '');
  body += open(c.mine, h.t('tab.crm.pim_cm_mine')) + open(c.theirs, h.t('tab.crm.pim_cm_theirs'));
  if (!c.proposed.length && !c.openCount) body += `<p class="cr-none">${escHtml(h.t('tab.crm.pim_cm_empty'))}</p>`;
  if (c.closed.length) body += `<details class="cr-pim-more"><summary>${escHtml(h.t('tab.crm.pim_cm_closed', { count: c.closed.length }))}</summary><ul class="cr-cm-list is-closed">${c.closed.map((x) => `<li class="cr-cm-item">${escHtml(x.text)} <span class="cr-chip">${escHtml(h.t(`tab.crm.pim_cm_st_${x.status}`))}</span></li>`).join('')}</ul></details>`;
  if (v.form) body += `<form class="cr-pim-form" id="cr-cm-form" data-pim-form="cm" aria-label="${escHtml(h.t('tab.crm.pim_cm_add'))}">
    <label>${escHtml(h.t('tab.crm.pim_cm_text'))}<input name="text" maxlength="300" required></label>
    <label>${escHtml(h.t('tab.crm.pim_cm_dir'))}<select name="direction"><option value="owed_by_me">${escHtml(h.t('tab.crm.pim_cm_mine'))}</option><option value="owed_to_me">${escHtml(h.t('tab.crm.pim_cm_theirs'))}</option></select></label>
    <label>${escHtml(h.t('tab.crm.pim_cm_due'))}<input type="date" name="due"></label>
    <div class="cr-pim-formacts">${btnHtml('cr-btn cr-btn--pri', 'cm-save', h.t('tab.crm.pim_save'), 'data-submit')}${btnHtml('cr-btn', 'cm-cancel', h.t('tab.crm.pim_cancel'))}</div></form>`;
  if (v.error) body += `<p class="cr-none" role="alert">${escHtml(v.error)}</p>`;
  return sectionHtml('cr-cm', h.t('tab.crm.pim_commitments'), head, body);
}

// ── photos and dates ─────────────────────────────────────────────────────────

/**
 * `v`: {linked, links: [{id}], assets: [{id, taken_at}], more, picker: null | {query, busy, results: [{id, name}], searched, error}, error, busy}
 * — references only: the photos stay in the photo library. Linking is a person's choice, one click on a name of their own library.
 */
export function photosHtml(h, v) {
  const errHtml = v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : '';
  const pickBlockHtml = v.picker ? pickerHtml(h, v.picker) : '';
  if (!v.linked) {
    const head = v.picker ? '' : btnHtml('cr-btn cr-btn--sm', 'ph-pick', h.t('tab.crm.pim_photos_link'));
    return sectionHtml('cr-ph', h.t('tab.crm.pim_photos'), head, `${note(h, 'tab.crm.pim_photos_unlinked')}${pickBlockHtml}${errHtml}`);
  }
  const rows = v.assets.length
    ? `<ul class="cr-ph-list">${v.assets.map((a) => `<li><span class="cr-ph-ico" aria-hidden="true"></span>${escHtml(day(h, a.taken_at, { dateStyle: 'long' }))}</li>`).join('')}</ul>`
    : `<p class="cr-none">${escHtml(h.t('tab.crm.pim_photos_none'))}</p>`;
  const acts = btnHtml('cr-btn cr-btn--sm', 'ph-sync', h.t('tab.crm.pim_photos_sync'), v.busy ? 'disabled' : '')
    + (v.links || []).map((l) => btnHtml('cr-btn cr-btn--sm', 'ph-unlink', h.t('tab.crm.pim_photos_unlink'), `data-id="${escHtml(l.id)}" ${v.busy ? 'disabled' : ''}`)).join('')
    + btnHtml('cr-btn cr-btn--sm', 'ph-pick', h.t('tab.crm.pim_photos_link_another'));
  return sectionHtml('cr-ph', h.t('tab.crm.pim_photos'), acts, `${note(h, 'tab.crm.pim_photos_hint')}<p>${escHtml(h.t('tab.crm.pim_photos_count', { count: v.assets.length }))}${v.more ? '+' : ''}</p>${rows}${pickBlockHtml}${errHtml}`);
}

function pickerHtml(h, p) {
  const listHtml = p.results.length
    ? `<ul class="cr-ph-pick">${p.results.map((r) => `<li><span>${escHtml(r.name || '—')}</span> ${btnHtml('cr-btn cr-btn--sm', 'ph-link', h.t('tab.crm.pim_photos_link_this'), `data-id="${escHtml(r.id)}" aria-label="${escHtml(h.t('tab.crm.pim_photos_link_name', { name: r.name || '' }))}"`)}</li>`).join('')}</ul>`
    : (p.searched ? `<p class="cr-none" role="status">${escHtml(h.t('tab.crm.pim_photos_pick_none'))}</p>` : '');
  const searchHtml = btnHtml('cr-btn cr-btn--sm', 'ph-search', h.t('tab.crm.pim_photos_search'), p.busy ? 'disabled' : '');
  const cancelHtml = btnHtml('cr-btn cr-btn--sm', 'ph-pick-cancel', h.t('tab.crm.pim_cancel'));
  return `<div class="cr-pim-form" data-pim-form="ph"><label>${escHtml(h.t('tab.crm.pim_photos_pick_label'))}
    <input type="search" name="q" value="${escHtml(p.query || '')}" autocomplete="off"></label>
    ${searchHtml}
    ${cancelHtml}${listHtml}</div>`;
}

/**
 * The list of «to confirm» that the person decides: addresses the interactions ingest could not match with certainty.
 * `v`: {items: [{id, label, source, why, n, last_day, suggested: [{person_id, name}]}], error}. Nothing is ever linked by itself.
 */
export function toConfirmHtml(h, v) {
  if (!v.items.length && !v.error) return '';
  const liHtml = v.items.map((c) => {
    const suggestHtml = (c.suggested || []).map((s) => btnHtml('cr-btn cr-btn--sm', 'cand-confirm', h.t('tab.crm.pim_cand_is', { name: s.name || String(s.person_id) }), `data-id="${escHtml(c.id)}" data-person="${escHtml(s.person_id)}"`)).join('');
    const nobodyHtml = btnHtml('cr-btn cr-btn--sm', 'cand-dismiss', h.t('tab.crm.pim_cand_nobody'), `data-id="${escHtml(c.id)}"`);
    return `<li class="cr-cand">
    <div><strong>${escHtml(c.label)}</strong> <span class="cr-chip">${escHtml(h.t(`tab.crm.pim_src_${c.source}`, null, c.source))}</span>
      <span class="cr-hint">${escHtml(h.t('tab.crm.pim_cand_count', { count: c.n }))} · ${escHtml(day(h, c.last_day))}</span></div>
    <p class="cr-hint">${escHtml(h.t(c.why === 'near' ? 'tab.crm.pim_cand_no_prefix' : 'tab.crm.pim_cand_ambiguous'))}</p>
    <div class="cr-cand-acts">${suggestHtml}
      ${nobodyHtml}</div></li>`;
  }).join('');
  return `<section class="cr-block cr-pim" id="cr-cand" aria-labelledby="cr-cand-h"><h3 class="cr-label" id="cr-cand-h">${escHtml(h.t('tab.crm.pim_cand_title', { count: v.items.length }))}</h3>
    ${note(h, 'tab.crm.pim_cand_hint')}<ul class="cr-cand-list">${liHtml}</ul>${v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : ''}</section>`;
}

/** `v`: {dates: upcomingDates()} */
export function datesHtml(h, v) {
  if (!v.dates.length) return '';
  const li = v.dates.map((x) => {
    const what = x.type === 'birthday' ? h.t('tab.crm.heat_birthday') : (x.label || h.t('tab.crm.heat_reminder'));
    const when = x.inDays === 0 ? h.t('tab.crm.pim_today') : h.t('tab.crm.pim_in_days', { count: x.inDays });
    const age = x.type === 'birthday' && x.yearKnown ? ` · ${h.t('tab.crm.pim_turns', { count: x.turns })}` : '';
    return `<li><span class="cr-dt-what">${escHtml(what)}</span> <span class="cr-hint">${escHtml(day(h, x.day))} · ${escHtml(when)}${escHtml(age)}</span></li>`;
  }).join('');
  return sectionHtml('cr-dt', h.t('tab.crm.pim_dates'), '', `<ul class="cr-dt-list">${li}</ul>`);
}

// ── list filters and merge ───────────────────────────────────────────────────

/** `v`: {companies, company, only, sort, dupes: number} */
export function filtersHtml(h, v) {
  return `<div class="cr-pim-filters" role="group" aria-label="${escHtml(h.t('tab.crm.pim_filters'))}">
    <label><span class="cr-vh">${escHtml(h.t('tab.crm.pim_f_company'))}</span><select data-pim-select="company" aria-label="${escHtml(h.t('tab.crm.pim_f_company'))}"><option value="">${escHtml(h.t('tab.crm.pim_f_any_company'))}</option>${v.companies.map((c) => `<option value="${escHtml(c)}"${v.company === c ? ' selected' : ''}>${escHtml(c)}</option>`).join('')}</select></label>
    <label><span class="cr-vh">${escHtml(h.t('tab.crm.pim_f_only'))}</span><select data-pim-select="only" aria-label="${escHtml(h.t('tab.crm.pim_f_only'))}"><option value="">${escHtml(h.t('tab.crm.pim_f_all'))}</option><option value="open"${v.only === 'open' ? ' selected' : ''}>${escHtml(h.t('tab.crm.pim_f_open'))}</option><option value="confirm"${v.only === 'confirm' ? ' selected' : ''}>${escHtml(h.t('tab.crm.pim_f_confirm'))}</option></select></label>
    <label><span class="cr-vh">${escHtml(h.t('tab.crm.pim_f_sort'))}</span><select data-pim-select="sort" aria-label="${escHtml(h.t('tab.crm.pim_f_sort'))}"><option value="name">${escHtml(h.t('tab.crm.pim_f_sort_name'))}</option><option value="recent"${v.sort === 'recent' ? ' selected' : ''}>${escHtml(h.t('tab.crm.pim_f_sort_recent'))}</option></select></label>
    ${v.dupes ? btnHtml('cr-btn cr-btn--sm', 'dupes', h.t('tab.crm.pim_dupes', { count: v.dupes })) : ''}</div>`;
}

/** `v`: {groups: [[person, person]], supported, picked: {keepId, dropId}, plan, error} — a merge is never one click. */
export function mergeHtml(h, v) {
  const g = v.groups.map((grp, i) => `<fieldset class="cr-merge-grp"><legend>${escHtml(h.t('tab.crm.pim_merge_group', { n: i + 1 }))}</legend>${grp.map((p) => `<label class="cr-merge-opt">
    <input type="radio" name="keep-${i}" value="${escHtml(p.id)}" data-group="${i}"> <span><strong>${escHtml(p.name)}</strong> <span class="cr-hint">${escHtml([p.job, p.company].filter(Boolean).join(', '))}</span></span></label>`).join('')}
    <p class="cr-hint">${escHtml(h.t('tab.crm.pim_merge_pick'))}</p></fieldset>`).join('');
  return `<h2 id="cr-merge-title" class="cr-modal-title">${escHtml(h.t('tab.crm.pim_merge_title'))}</h2>
    <p class="cr-hint">${escHtml(h.t('tab.crm.pim_merge_hint'))}</p>
    ${v.supported ? '' : `<p class="cr-none" role="status">${escHtml(h.t('tab.crm.pim_merge_unavailable'))}</p>`}
    ${v.groups.length ? g : `<p class="cr-none">${escHtml(h.t('tab.crm.pim_merge_none'))}</p>`}
    ${v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : ''}
    <div class="cr-modal-actions">${btnHtml('cr-btn', 'merge-close', h.t('tab.crm.pim_close'))}${v.groups.length ? btnHtml('cr-btn cr-btn--pri', 'merge-go', h.t('tab.crm.pim_merge_go'), v.supported ? '' : 'disabled') : ''}</div>`;
}

export { SIDED };
