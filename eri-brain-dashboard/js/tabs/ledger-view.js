// SPDX-License-Identifier: MPL-2.0
/**
 * Agent ledger view, inside the Sessions section: what agents tried on one project (failed / partly worked / worked), with
 * the proofs, the expiry and how often the same failure came back, and the person's last word on each entry (confirm,
 * correct, archive). Everything is a view of `/v1/ledger/*`; the text of an entry was written by an agent: it is shown as
 * escaped text, never as markup and never as an instruction.
 */
import { api } from '../api.js';
import { escHtml, toast, spinner, empty, modal, icon } from '../ui.js';
import { state } from '../app.js';
import { t, d } from '../i18n.js';
import * as M from './ledger-model.js';

let box = null;
let project = null;
let data = { entries: [], more: false };

/** Is the ledger on? Resolves true when the projects route answers, false when the server has it off. */
export async function available() {
  try {
    await api(`/v1/ledger/projects?user_id=${encodeURIComponent(state.user)}`);
    return true;
  } catch (e) {
    if (M.isOff(e) || e.status === 403) return false;
    return false;
  }
}

export async function show(el, slug) {
  box = el;
  project = slug || null;
  if (!project) { box.innerHTML = empty(t('tab.sessioni.ledger.pick_project')); return; }
  box.innerHTML = spinner();
  try {
    const raw = await api(`/v1/ledger/entries?project=${encodeURIComponent(project)}&user_id=${encodeURIComponent(state.user)}&limit=100`);
    data = M.normalize(raw);
    render();
  } catch (e) {
    box.innerHTML = empty(M.isOff(e) ? t('tab.sessioni.ledger.off') : t('tab.sessioni.error', { message: e.message }));
  }
}

const trustLabel = x => t(`tab.sessioni.ledger.trust.${x}`);

function card(e) {
  const days = M.daysLeft(e);
  const again = M.sameFailureAgain(e);
  const flagsHtml = [
    again ? `<span class="sbadge" data-tone="red">${escHtml(t('tab.sessioni.ledger.again', { count: again }))}</span>` : '',
    e.afterWarning ? `<span class="sbadge" data-tone="red">${escHtml(t('tab.sessioni.ledger.after_warning', { count: e.afterWarning }))}</span>` : '',
    e.stale ? `<span class="sbadge" data-tone="amber">${escHtml(t('tab.sessioni.ledger.stale'))}</span>` : '',
    e.contradicted ? `<span class="sbadge" data-tone="amber">${escHtml(t('tab.sessioni.ledger.contradicted'))}</span>` : '',
  ].join('');
  const btn = a => `<button type="button" class="btn" data-ledger="${escHtml(a)}" data-id="${escHtml(String(e.id))}">${escHtml(t(`tab.sessioni.ledger.action.${a}`))}</button>`;
  const actionsHtml = M.actionsFor(e).map(btn).join('');
  return `<article class="ss-card lg-card" data-outcome="${escHtml(e.outcome)}">
    <header class="ss-head">
      <span class="sbadge" data-tone="${e.outcome === 'failed' ? 'red' : e.outcome === 'worked' ? 'green' : 'amber'}">${escHtml(t(`tab.sessioni.ledger.outcome.${e.outcome}`))}</span>
      <span class="ss-project">${icon('description', { size: 16 })}${escHtml(e.subject)}</span>
      <span class="ss-when">${escHtml(d(e.lastSeen, { dateStyle: 'medium' }))}</span>
    </header>
    <p class="ss-summary">${escHtml(e.approach)}</p>
    ${e.reason ? `<p class="ss-modal-hint">${escHtml(e.reason)}</p>` : ''}
    <div class="lg-meta">${flagsHtml}
      <span class="ss-tag">${escHtml(trustLabel(e.trust))} · ${escHtml(String(Math.round(e.confidence * 100)))}%</span>
      ${days === null ? '' : `<span class="ss-tag">${escHtml(t('tab.sessioni.ledger.expires', { days }))}</span>`}
      ${e.agent ? `<span class="ss-tag">${escHtml(e.agent)}</span>` : ''}</div>
    ${e.evidence.length ? `<div class="lg-proofs">${e.evidence.map(x => `<span class="ss-tag">${escHtml(x)}</span>`).join('')}</div>` : ''}
    <footer class="ss-foot">${actionsHtml}</footer>
  </article>`;
}

function render() {
  if (!box) return;
  if (!data.entries.length) { box.innerHTML = empty(t('tab.sessioni.ledger.empty')); return; }
  const tot = M.totals(data.entries);
  const g = M.group(data.entries);
  const sum = `<p class="ss-modal-hint">${escHtml(t('tab.sessioni.ledger.summary', { failed: tot.failed, partial: tot.partial, worked: tot.worked, again: tot.again }))}</p>`;
  box.innerHTML = sum + M.OUTCOMES.flatMap(o => g[o]).map(card).join('') +
    (data.more ? `<p class="ss-modal-hint">${escHtml(t('tab.sessioni.ledger.more'))}</p>` : '');
}

async function review(id, action, extra = {}) {
  const e = data.entries.find(x => x.id === id);
  if (!e) return;
  let body;
  try { body = M.reviewBody(project, action, { ...extra, current: e }); } catch { toast(t('tab.sessioni.ledger.reason_needed')); return false; }
  try {
    await api(`/v1/ledger/entries/${id}/review?user_id=${encodeURIComponent(state.user)}`, { method: 'POST', body: { ...body, user_id: state.user } });
    toast(t(`tab.sessioni.ledger.done.${action}`));
    await show(box, project);
    return true;
  } catch (err) {
    toast(t('tab.sessioni.error', { message: err.message }));
    return false;
  }
}

function correctDialog(e) {
  const opt = o => `<option value="${escHtml(o)}"${o === e.outcome ? ' selected' : ''}>${escHtml(t(`tab.sessioni.ledger.outcome.${o}`))}</option>`;
  const optionsHtml = M.OUTCOMES.map(opt).join('');
  const bk = modal(`
    <h2 id="lg-title" class="ss-modal-title">${escHtml(t('tab.sessioni.ledger.correct_title'))}</h2>
    <p class="ss-modal-hint">${escHtml(e.approach.slice(0, 140))}</p>
    <select id="lg-outcome" class="ss-modal-input" aria-label="${escHtml(t('tab.sessioni.ledger.outcome_label'))}">${optionsHtml}</select>
    <input id="lg-reason" type="text" class="ss-modal-input" maxlength="200" value="${escHtml(e.reason)}"
      placeholder="${escHtml(t('tab.sessioni.ledger.reason_placeholder'))}" aria-label="${escHtml(t('tab.sessioni.ledger.reason_label'))}">
    <div class="ss-modal-actions">
      <button type="button" class="btn" data-lg="cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-lg="save">${escHtml(t('common.save'))}</button>
    </div>`);
  bk.querySelector('.modal').setAttribute('aria-labelledby', 'lg-title');
  bk.addEventListener('click', async ev => {
    const a = ev.target.dataset.lg;
    if (a === 'cancel') bk.remove();
    if (a === 'save') {
      const ok = await review(e.id, 'correct', { outcome: bk.querySelector('#lg-outcome').value, reason: bk.querySelector('#lg-reason').value });
      if (ok) bk.remove();
    }
  });
}

/** Click delegation for the ledger's buttons; returns true when the click was one of them. */
export function onClick(ev) {
  const b = ev.target.closest('[data-ledger]');
  if (!b) return false;
  const id = Number(b.dataset.id);
  const e = data.entries.find(x => x.id === id);
  if (!e) return true;
  const a = b.dataset.ledger;
  if (a === 'correct') correctDialog(e);
  else if (a === 'archive') {
    const bk = modal(`<h2 class="ss-modal-title">${escHtml(t('tab.sessioni.ledger.archive_title'))}</h2>
      <p class="ss-modal-hint">${escHtml(t('tab.sessioni.ledger.archive_hint'))}</p>
      <div class="ss-modal-actions"><button type="button" class="btn" data-lg="cancel">${escHtml(t('common.cancel'))}</button>
      <button type="button" class="btn btn--primary" data-lg="ok">${escHtml(t('tab.sessioni.ledger.action.archive'))}</button></div>`);
    bk.addEventListener('click', async ev2 => {
      if (ev2.target.dataset.lg === 'cancel') bk.remove();
      if (ev2.target.dataset.lg === 'ok') { bk.remove(); await review(id, 'archive'); }
    });
  } else review(id, a);
  return true;
}
