// SPDX-License-Identifier: MPL-2.0
/**
 * The «Possible duplicates» dialog of the contacts page: groups with the reason, a side-by-side preview of one merge (the
 * service runs it and rolls it back: what it says is what a real merge does), and a confirmation. Never automatic.
 *
 * `listHtml` and `previewHtml` are pure (tested with the real catalogs); `mountDuplicates` is the thin controller.
 */
import { escHtml } from './views.js';
import { compareDetails, looksLikePlaceholder } from './duplicates.js';

const btn = (cls, act, label, extra = '') => `<button type="button" class="${cls}" data-dup="${act}" ${extra}>${escHtml(label)}</button>`;
const FIELDS = ['name', 'nickname', 'birthday', 'job', 'phones', 'emails', 'addresses', 'notes', 'tags'];
const show = (v) => (Array.isArray(v) ? v.join(', ') : String(v == null ? '' : v));

/** The list: one block per group, a radio per card (the richest is pre-chosen), the reasons, the test-card hint. */
export function listHtml(h, v) {
  let groupsHtml = '';
  v.groups.forEach((g, i) => {
    const whyHtml = g.reasons.map((r) => `<span class="cr-chip">${escHtml(h.t(`tab.crm.dup_why_${r}`))}</span>`).join(' ');
    const compareHtml = btn('cr-btn cr-btn--sm', 'compare', h.t('tab.crm.dup_compare'), `data-group="${i}"`);
    let membersHtml = '';
    g.members.forEach((p, j) => {
      const testHtml = looksLikePlaceholder(p) ? `<span class="cr-chip cr-chip--warn">${escHtml(h.t('tab.crm.dup_test_hint'))}</span> ${btn('cr-btn cr-btn--sm', 'forget', h.t('tab.crm.dup_test_delete'), `data-id="${escHtml(p.id)}"`)}` : '';
      membersHtml += `<label class="cr-merge-opt"><input type="radio" name="keep-${i}" value="${escHtml(p.id)}" data-group="${i}"${j === 0 ? ' checked' : ''}>
        <span><strong>${escHtml(p.name)}</strong> <span class="cr-hint">${escHtml([p.nickname, p.job, p.company].filter(Boolean).join(' · '))}</span> ${testHtml}</span></label>`;
    });
    groupsHtml += `<fieldset class="cr-merge-grp"><legend>${escHtml(h.t('tab.crm.pim_merge_group', { n: i + 1 }))} <span class="cr-dup-why">${whyHtml}</span></legend>
      ${membersHtml}<div>${compareHtml}</div></fieldset>`;
  });
  const tests = (v.placeholders || []).filter((p) => !v.groups.some((g) => g.ids.includes(p.id)));
  const aloneHtml = tests.length ? `<fieldset class="cr-merge-grp"><legend>${escHtml(h.t('tab.crm.dup_test_alone'))}</legend>${tests.map((p) => `<div class="cr-merge-opt"><span><strong>${escHtml(p.name)}</strong> <span class="cr-chip cr-chip--warn">${escHtml(h.t('tab.crm.dup_test_hint'))}</span></span> ${btn('cr-btn cr-btn--sm', 'forget', h.t('tab.crm.dup_test_delete'), `data-id="${escHtml(p.id)}"`)}</div>`).join('')}</fieldset>` : '';
  const listBodyHtml = v.groups.length ? groupsHtml : `<p class="cr-none">${escHtml(h.t('tab.crm.pim_merge_none'))}</p>`;
  const closeHtml = btn('cr-btn', 'close', h.t('tab.crm.pim_close'));
  return `<h2 id="cr-merge-title" class="cr-modal-title">${escHtml(h.t('tab.crm.pim_merge_title'))}</h2>
    <p class="cr-hint">${escHtml(h.t('tab.crm.dup_hint'))}</p>
    ${listBodyHtml}${aloneHtml}
    ${v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : ''}
    <div class="cr-modal-actions">${closeHtml}</div>`;
}

/** The preview of ONE merge: two columns, what is the same, and the service's own counts. `report` is the dry-run answer. */
export function previewHtml(h, v) {
  const rows = compareDetails(v.keepDetail, v.dropDetail);
  const tableHtml = rows.filter((r) => r.keep || r.drop).map((r) => `<tr class="${r.same ? 'is-same' : ''}"><th scope="row">${escHtml(h.t(`tab.crm.dup_f_${r.key}`))}</th>
    <td>${escHtml(show(r.keep)) || '–'}</td><td>${escHtml(show(r.drop)) || '–'}</td></tr>`).join('');
  const m = (v.report && v.report.moved) || {};
  const c = (v.report && v.report.card) || {};
  const counts = v.report ? h.t('tab.crm.dup_counts', { notes: Number(m.notes) || 0, interactions: Number(m.interactions) || 0, commitments: Number(m.commitments) || 0,
    relations: Number(m.relations) || 0, tags: Number(m.tags) || 0, phones: Number(c.phones_added) || 0, emails: Number(c.emails_added) || 0 }) : '';
  const actionsHtml = btn('cr-btn', 'back', h.t('tab.crm.dup_back')) + btn('cr-btn cr-btn--pri', 'confirm', h.t('tab.crm.dup_confirm'), v.busy ? 'disabled' : '');
  return `<h2 id="cr-merge-title" class="cr-modal-title">${escHtml(h.t('tab.crm.dup_preview_title'))}</h2>
    <table class="cr-dup-table"><thead><tr><th scope="col"><span class="cr-vh">${escHtml(h.t('tab.crm.dup_field'))}</span></th>
      <th scope="col">${escHtml(h.t('tab.crm.dup_col_keep'))}</th><th scope="col">${escHtml(h.t('tab.crm.dup_col_drop'))}</th></tr></thead><tbody>${tableHtml}</tbody></table>
    <p class="cr-hint">${escHtml(h.t('tab.crm.dup_union'))}</p>
    ${counts ? `<p role="status">${escHtml(counts)}</p>` : ''}
    <p class="cr-hint">${escHtml(h.t('tab.crm.dup_no_undo'))}</p>
    ${v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : ''}
    <div class="cr-modal-actions">${actionsHtml}</div>`;
}

/** The confirmation before a card is deleted for good. */
export function forgetHtml(h, v) {
  const actionsHtml = btn('cr-btn', 'back', h.t('tab.crm.dup_back')) + btn('cr-btn cr-btn--pri', 'forget-go', h.t('tab.crm.dup_forget_go'), v.busy ? 'disabled' : '');
  return `<h2 id="cr-merge-title" class="cr-modal-title">${escHtml(h.t('tab.crm.dup_test_delete'))}</h2>
    <p>${escHtml(h.t('tab.crm.dup_forget_sure', { name: v.name }))}</p>
    ${v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : ''}
    <div class="cr-modal-actions">${actionsHtml}</div>`;
}

/**
 * @param bk   the modal backdrop element
 * @param o    {source, call, user, h, groups, people, getDetail(id), onChange()}
 */
export function mountDuplicates(bk, o) {
  const { source: src, h } = o;
  const body = () => bk.querySelector('.modal');
  const st = { groups: o.groups, view: 'list', error: '', busy: false, pick: null, keepDetail: null, dropDetail: null, report: null, forget: null };
  const draw = () => {
    const html = st.view === 'preview' ? previewHtml(h, st) : st.view === 'forget' ? forgetHtml(h, { name: st.forget.name, error: st.error, busy: st.busy })
      : listHtml(h, { groups: st.groups, placeholders: o.people.filter(looksLikePlaceholder), error: st.error });
    body().innerHTML = html;
    body().setAttribute('aria-labelledby', 'cr-merge-title');
    const first = body().querySelector('button:not([disabled]), input');
    if (first) first.focus();
  };
  const byId = (id) => o.people.find((p) => String(p.id) === String(id));
  bk.addEventListener('click', async (e) => {
    const b = e.target.closest('[data-dup]');
    if (!b) return;
    const a = b.dataset.dup;
    if (a === 'close') { bk.remove(); return; }
    if (a === 'back') { st.view = 'list'; st.error = ''; draw(); return; }
    if (a === 'compare') {
      const i = Number(b.dataset.group);
      const g = st.groups[i];
      const keepId = (bk.querySelector(`input[name="keep-${i}"]:checked`) || {}).value;
      const dropId = g.ids.map(String).find((x) => x !== String(keepId));
      if (!keepId || !dropId) return;
      st.pick = { keepId, dropId }; st.error = ''; st.busy = true;
      try {
        const [kd, dd, rep] = await Promise.all([o.getDetail(keepId), o.getDetail(dropId), src.merge(keepId, dropId, { confirm: false })]);
        st.keepDetail = kd; st.dropDetail = dd; st.report = rep; st.view = 'preview';
      } catch (err) { st.error = errText(err, h); }
      st.busy = false; draw(); return;
    }
    if (a === 'confirm' && st.pick) {
      st.busy = true; st.error = ''; draw();
      try {
        await src.merge(st.pick.keepId, st.pick.dropId, { confirm: true });
        st.busy = false;
        if (o.onChange) await o.onChange();
        st.groups = o.regroup ? o.regroup() : [];
        st.view = 'list'; st.pick = null; o.toast(h.t('tab.crm.pim_merged')); draw();
      } catch (err) { st.busy = false; st.error = errText(err, h); draw(); }
      return;
    }
    if (a === 'forget') { const p = byId(b.dataset.id); if (p) { st.forget = { id: p.id, name: p.name }; st.view = 'forget'; st.error = ''; draw(); } return; }
    if (a === 'forget-go' && st.forget) {
      st.busy = true; st.error = ''; draw();
      try {
        await o.call(`/v1/people/${encodeURIComponent(st.forget.id)}/forget`, { method: 'POST', body: { confirm: String(st.forget.id), user_id: o.user() } });
        st.busy = false;
        if (o.onChange) await o.onChange();
        st.groups = o.regroup ? o.regroup() : [];
        st.view = 'list'; st.forget = null; o.toast(h.t('tab.crm.dup_forgotten')); draw();
      } catch (err) { st.busy = false; st.error = errText(err, h); draw(); }
    }
  });
  draw();
  return { draw };
}

/** The refusals worth saying in words; the rest print the server's own message. */
function errText(err, h) {
  const m = String((err && err.message) || '');
  if (/^pim\.relations_disabled$/.test(m)) return h.t('tab.crm.dup_needs_relations');
  if (/^pim\.merge_protected$/.test(m)) return h.t('tab.crm.dup_protected');
  if (/^pim\.person_required$/.test(m) || /^forget\.person_only$/.test(m)) return h.t('tab.crm.dup_person_only');
  return h.err(err);
}
