// SPDX-License-Identifier: MPL-2.0
/**
 * «Summary» on a contact's page (roadmap C6): the short text about the person, who wrote it, and the four things a person may do with
 * it: regenerate, edit (the text is then the owner's own and stays), give it back to the job, delete. A text the model wrote says so.
 * The block is not drawn while the server has the feature off.
 *
 * `summaryHtml` is pure (tested with the real catalogs); `mountSummary` is the thin controller.
 */
import { escHtml } from './views.js';
import * as S from './summary.js';

// `extra` is attributes the callers built from escaped values: concatenated, never interpolated into markup.
const btn = (cls, act, label, extra = '') => '<button type="button" class="' + escHtml(cls) + '" data-sum="' + escHtml(act) + '" ' + extra + '>' + escHtml(label) + '</button>';

function whenText(h, iso) {
  const dt = new Date(String(iso || ''));
  return Number.isNaN(dt.getTime()) ? '' : h.d(dt, { dateStyle: 'medium' });
}

/** `v`: {row (the service's answer), editing, confirmDelete, busy, notice, error}. */
export function summaryHtml(h, v) {
  const s = S.view(v.row);
  const dis = v.busy ? 'disabled' : '';
  const noticeHtml = v.notice ? `<p class="cr-hint" role="status">${escHtml(v.notice)}</p>` : '';
  const errHtml = v.error ? `<p class="cr-none" role="alert">${escHtml(v.error)}</p>` : '';
  const wrap = (headHtml, bodyHtml) => `<section class="cr-block cr-pim" id="cr-sum" aria-labelledby="cr-sum-h"><div class="cr-pim-head"><h3 class="cr-label" id="cr-sum-h">${escHtml(h.t('tab.crm.sum_title'))}</h3>
    <div class="cr-pim-acts">${headHtml}</div></div>${bodyHtml}${noticeHtml}${errHtml}</section>`;
  if (v.editing) {
    const saveHtml = btn('cr-btn cr-btn--pri', 'save', h.t('tab.crm.pim_save'), 'data-submit ' + dis);
    const cancelHtml = btn('cr-btn', 'cancel', h.t('tab.crm.pim_cancel'));
    return wrap('', `<form class="cr-pim-form" data-sum-form="edit" aria-label="${escHtml(h.t('tab.crm.sum_edit'))}">
      <label>${escHtml(h.t('tab.crm.sum_edit_label'))}<textarea name="text" rows="5" maxlength="${escHtml(S.MAX_TEXT)}" required>${escHtml(s.text)}</textarea></label>
      <p class="cr-hint">${escHtml(h.t('tab.crm.sum_edit_hint'))}</p><div class="cr-pim-formacts">${saveHtml} ${cancelHtml}</div></form>`);
  }
  if (!s.has) {
    const genHtml = btn('cr-btn', 'regen', h.t('tab.crm.sum_generate'), dis);
    const writeHtml = btn('cr-btn', 'edit', h.t('tab.crm.sum_write'), dis);
    return wrap(`${genHtml} ${writeHtml}`, `<p class="cr-none">${escHtml(h.t('tab.crm.sum_none'))}</p>`);
  }
  const whoHtml = s.owner ? `<span class="cr-chip">${escHtml(h.t('tab.crm.sum_by_you'))}</span>`
    : `<span class="cr-chip cr-chip--warn">${escHtml(h.t('tab.crm.sum_by_model'))}</span>`;
  const pinHtml = s.pinned && !s.owner ? `<span class="cr-chip">${escHtml(h.t('tab.crm.sum_kept'))}</span>` : '';
  const dateText = whenText(h, s.editedAt || s.generatedAt);
  const metaHtml = `<p class="cr-hint">${whoHtml} ${pinHtml} ${escHtml(dateText)}</p>`;
  const hintHtml = s.owner ? '' : `<p class="cr-hint">${escHtml(h.t('tab.crm.sum_model_hint'))}</p>`;
  const regenHtml = btn('cr-btn cr-btn--sm', 'regen', h.t('tab.crm.sum_regen'), dis);
  const editHtml = btn('cr-btn cr-btn--sm', 'edit', h.t('tab.crm.sum_edit'), dis);
  const giveHtml = s.pinned ? btn('cr-btn cr-btn--sm', 'unpin', h.t('tab.crm.sum_give_back'), dis) : '';
  const goHtml = btn('cr-btn cr-btn--sm cr-btn--pri', 'delete-go', h.t('tab.crm.sum_delete'), dis);
  const noHtml = btn('cr-btn cr-btn--sm', 'delete-no', h.t('tab.crm.pim_cancel'));
  const askHtml = `<span role="group" aria-label="${escHtml(h.t('tab.crm.sum_delete'))}">${escHtml(h.t('tab.crm.sum_delete_sure'))} ${goHtml} ${noHtml}</span>`;
  const delHtml = v.confirmDelete ? askHtml : btn('cr-btn cr-btn--sm', 'delete', h.t('tab.crm.sum_delete'), dis);
  return wrap('', `<p class="cr-sum-text">${escHtml(s.text)}</p>${metaHtml}${hintHtml}<div class="cr-pim-acts">${regenHtml} ${editHtml} ${giveHtml} ${delHtml}</div>`);
}

const errText = (h, err) => { const k = S.errorKey(err); return k ? h.t(k) : h.err(err); };

/**
 * @param host  the element that holds the block (hidden while the feature is off)
 * @param o     {source, h, id, lang, isCurrent}
 */
export function mountSummary(host, o) {
  const { source: src, h, id } = o;
  const st = { row: null, loaded: false, editing: false, confirmDelete: false, busy: false, notice: '', error: '' };
  const alive = () => (o.isCurrent ? o.isCurrent() : true);
  const draw = () => {
    host.hidden = !st.loaded;
    host.innerHTML = st.loaded ? summaryHtml(h, st) : '';
    const ta = host.querySelector('textarea');
    if (ta && st.editing) ta.focus();
  };
  async function load() {
    try { const r = await src.summary(id); if (!alive()) return; st.row = r; st.loaded = true; st.error = ''; } catch (e) {
      if (!alive()) return;
      if (S.off(e)) { st.loaded = false; } else { st.loaded = true; st.error = errText(h, e); }
    }
    draw();
  }
  /** One write: run it, show the refusal in the block, keep what the person typed when it fails. */
  async function act(fn, { keepEditing = false, notice = () => '' } = {}) {
    st.busy = true; st.notice = ''; st.error = ''; draw();
    try {
      const r = await fn();
      if (!alive()) return;
      if (r && 'text' in r) st.row = r;
      st.editing = false; st.confirmDelete = false; st.notice = notice(r) || '';
      if (!r || !('text' in r)) { try { st.row = await src.summary(id); } catch { /* the old text stays on screen */ } }
    } catch (e) { st.error = errText(h, e); if (keepEditing) st.editing = true; }
    st.busy = false; draw();
  }
  const onClick = async (e) => {
    const b = e.target.closest('[data-sum]');
    if (!b || !host.contains(b)) return;
    const a = b.dataset.sum;
    if (a === 'edit') { st.editing = true; st.error = ''; st.notice = ''; draw(); return; }
    if (a === 'cancel') { st.editing = false; st.error = ''; draw(); return; }
    if (a === 'save') {
      e.preventDefault();
      const f = host.querySelector('[data-sum-form="edit"] textarea');
      const body = S.writeBody(f ? f.value : '');
      if (!body) { st.error = h.t('tab.crm.sum_bad_text', { max: S.MAX_TEXT }); st.editing = true; draw(); return; }
      await act(() => src.putSummary(id, body), { keepEditing: true, notice: () => h.t('tab.crm.sum_saved') }); return;
    }
    if (a === 'unpin') { await act(() => src.putSummary(id, S.unpinBody()), { notice: () => h.t('tab.crm.sum_given_back') }); return; }
    if (a === 'regen') {
      await act(() => src.regenerateSummary(id, S.regenBody(o.lang)), { notice: (r) => { const k = S.regenKey(r); return k ? h.t(k) : ''; } }); return;
    }
    if (a === 'delete') { st.confirmDelete = true; draw(); return; }
    if (a === 'delete-no') { st.confirmDelete = false; draw(); return; }
    if (a === 'delete-go') { await act(() => src.deleteSummary(id).then(() => ({ text: null, pinned: false })), { notice: () => h.t('tab.crm.sum_deleted') }); }
  };
  const onSubmit = (e) => { const f = e.target.closest('[data-sum-form]'); if (f) { e.preventDefault(); const sub = f.querySelector('[data-submit]'); if (sub) sub.click(); } };
  host.hidden = true;
  host.addEventListener('click', onClick);
  host.addEventListener('submit', onSubmit);
  load();
  return { reload: load, destroy() { host.removeEventListener('click', onClick); host.removeEventListener('submit', onSubmit); } };
}
