// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Conosciamoci (SPEC §233): the short interview.
 *
 * One question at a time, from a fixed bank on the server. Every question says why it is asked and
 * can be skipped; the interview can be paused and resumed; after each block the server reads back
 * what it understood and NOTHING is saved until the person marks it «giusto». Sensitive items need an
 * explicit «giusto» and cannot wait. The pure logic is ./interview-model.js.
 */
import { assist } from '../chat/client.js';
import { escHtml } from '../ui.js';
import { t, lang } from '../i18n.js';
import * as M from './interview-model.js';

const S = { d: null, busy: false, error: '', draft: '', picks: {}, decisions: {}, edits: {}, opening: '' };

const sect = (title, bodyHtml) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>${bodyHtml}</div>`;
/** GET the state (no body) or POST an action. */
const call = (path, body) => assist(`/v1/onboarding/interview${path}`, { method: body === undefined ? 'GET' : 'POST', body, space: false });

function takeReply(d) {
  S.d = d;
  S.error = '';
  S.draft = '';
  S.picks = {};
  if (d.phase === 'reading_back') { S.decisions = {}; S.edits = {}; }
  if (d.opening) S.opening = d.opening;
}

function progressHtml() {
  const p = M.progress(S.d);
  return `<div class="settings-note" role="status">${escHtml(t('tab.sistema.interview.progress', { asked: p.asked, total: p.total }))}
    <progress max="100" value="${Number(Math.round(p.ratio * 100))}" aria-label="${escHtml(t('tab.sistema.interview.progress_aria'))}"></progress></div>`;
}

function pairHtml(p) {
  const optionsHtml = p.options.map(o => `<label><input type="radio" name="pair-${escHtml(p.id)}" data-iv-pick="${escHtml(p.id)}"
    value="${escHtml(o.id)}"${S.picks[p.id] === o.id ? ' checked' : ''}> ${escHtml(o.label)}</label>`).join(' ');
  return `<fieldset class="settings-row"><legend class="settings-key">${escHtml(t(`tab.sistema.interview.pair.${p.id}`))}</legend>${optionsHtml}</fieldset>`;
}

function questionHtml() {
  const q = S.d.question;
  if (!q) return '';
  const whyHtml = `<div class="settings-note">${escHtml(t('tab.sistema.interview.why', { why: q.why }))}</div>`;
  let inputHtml;
  if (M.isChoice(q)) {
    inputHtml = q.pairs.map(pairHtml).join('');
  } else {
    inputHtml = `<textarea id="iv-answer" class="search-input" rows="4" maxlength="${Number(M.ANSWER_MAX)}" data-iv="draft"
      aria-label="${escHtml(q.text)}">${escHtml(S.draft)}</textarea>`;
  }
  const ready = M.isChoice(q) ? !!M.choiceBody(S.d, q, S.picks) : !!M.answerBody(S.d, S.draft);
  return sect(q.text, `${whyHtml}${inputHtml}
    <div class="settings-row">
      <button type="button" class="btn btn--primary" data-iv="send"${ready && !S.busy ? '' : ' disabled'}>${escHtml(t(S.busy ? 'tab.sistema.interview.thinking' : 'tab.sistema.interview.send'))}</button>
      <button type="button" class="btn" data-iv="skip"${S.busy ? ' disabled' : ''}>${escHtml(t('tab.sistema.interview.skip'))}</button>
    </div>`);
}

function itemHtml(it) {
  const chosen = S.decisions[it.id] || '';
  const sensitiveHtml = (it.sensitive || []).length
    ? `<div class="settings-note settings-err" role="alert">${escHtml(t('tab.sistema.interview.sensitive', {
      category: (it.sensitive || []).map(c => t(`tab.sistema.importai.category.${String(c).replace(/[^a-z_]/g, '') || 'other'}`)).join(', ') }))}</div>` : '';
  const buttonsHtml = M.choicesFor(it).map(ch => `<button type="button" class="btn btn-sm${chosen === ch ? ' btn--primary' : ''}"
      data-iv-choice="${escHtml(ch)}" data-id="${escHtml(it.id)}" aria-pressed="${chosen === ch ? 'true' : 'false'}">${escHtml(t(`tab.sistema.interview.choice.${ch}`))}</button>`).join('');
  const collHtml = it.collides_with ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.collides', { text: it.collides_with.text || '' }))}</div>` : '';
  const inferredHtml = it.basis === 'inferred' ? `<span class="badge">${escHtml(t('tab.sistema.importai.basis.inferred'))}</span>` : '';
  const value = S.edits[it.id] ?? it.text;
  return `<div class="settings-row ai-item" data-iv-item="${escHtml(it.id)}">
    <div class="settings-val">
      <input type="text" class="search-input" data-iv-edit="${escHtml(it.id)}" maxlength="400" value="${escHtml(value)}"
        aria-label="${escHtml(t('tab.sistema.interview.edit_aria'))}">
      ${inferredHtml}${sensitiveHtml}${collHtml}
    </div>
    <div class="ai-choices" role="group" aria-label="${escHtml(t('tab.sistema.importai.choose'))}">${buttonsHtml}</div>
  </div>`;
}

function readbackHtml() {
  const rb = S.d.readback;
  if (!rb) return '';
  const tl = M.tally(rb, S.decisions);
  const notes = rb.notes || {};
  const noteHtml = (notes.dropped || notes.off_schema) ? `<div class="settings-note">${escHtml(t('tab.sistema.interview.dropped', { count: (notes.dropped || 0) + (notes.off_schema || 0) }))}</div>` : '';
  const itemsHtml = rb.items.map(itemHtml).join('');
  return sect(t('tab.sistema.interview.readback'), `<div class="settings-note">${escHtml(t('tab.sistema.interview.readback_note'))}</div>${itemsHtml}${noteHtml}
    <div class="settings-row settings-row--center">
      <span class="settings-val">${escHtml(t('tab.sistema.interview.tally', { save: tl.save, review: tl.review, drop: tl.drop }))}</span>
      <button type="button" class="btn btn--primary" data-iv="confirm"${S.busy ? ' disabled' : ''}>${escHtml(t('tab.sistema.interview.confirm'))}</button>
    </div>`);
}

function draw(root) {
  const d = S.d;
  const errHtml = S.error ? `<div class="settings-note settings-err" role="alert">${escHtml(S.error)}</div>` : '';
  let body;
  if (!d || d.status === 'none') {
    body = sect(t('tab.sistema.interview.title'), `<div class="settings-note">${escHtml(t('tab.sistema.interview.intro'))}</div>
      <div class="settings-row"><button type="button" class="btn btn--primary" data-iv="start"${S.busy ? ' disabled' : ''}>${escHtml(t('tab.sistema.interview.start'))}</button></div>`);
  } else if (d.status === 'paused') {
    body = sect(t('tab.sistema.interview.title'), `<div class="settings-note">${escHtml(t('tab.sistema.interview.paused', { asked: d.asked }))}</div>
      <div class="settings-row"><button type="button" class="btn btn--primary" data-iv="start"${S.busy ? ' disabled' : ''}>${escHtml(t('tab.sistema.interview.resume'))}</button>
      <button type="button" class="btn" data-iv="reset">${escHtml(t('tab.sistema.interview.reset'))}</button></div>`);
  } else if (d.status === 'done') {
    body = sect(t('tab.sistema.interview.title'), `<div class="settings-note" role="status">${escHtml(t('tab.sistema.interview.done', { saved: d.saved || 0 }))}</div>
      <div class="settings-row"><button type="button" class="btn" data-iv="restart">${escHtml(t('tab.sistema.interview.restart'))}</button></div>`);
  } else {
    const openingHtml = S.opening ? `<div class="settings-note">${escHtml(S.opening)}</div>` : '';
    const controlsHtml = `<div class="settings-row"><button type="button" class="btn btn-sm" data-iv="pause">${escHtml(t('tab.sistema.interview.pause'))}</button>
      <button type="button" class="btn btn-sm" data-iv="finish">${escHtml(t('tab.sistema.interview.finish'))}</button></div>`;
    body = openingHtml + progressHtml() + (d.phase === 'reading_back' ? readbackHtml() : questionHtml()) + controlsHtml;
  }
  root.innerHTML = body + errHtml;
}

async function run(root, fn) {
  S.busy = true; S.error = '';
  draw(root);
  try { takeReply(await fn()); } catch (e) { S.error = t(M.errorKey(e)); }
  S.busy = false;
  draw(root);
}

export async function renderInterview(root) {
  root.innerHTML = '<div class="settings-note">…</div>';
  if (root.dataset.ivBound !== '1') {
    root.dataset.ivBound = '1';
    root.addEventListener('click', e => {
      const b = e.target.closest('[data-iv], [data-iv-choice]');
      if (!b) return;
      if (b.dataset.ivChoice) {
        S.decisions[b.dataset.id] = S.decisions[b.dataset.id] === b.dataset.ivChoice ? '' : b.dataset.ivChoice;
        draw(root);
        return;
      }
      const act = b.dataset.iv;
      const q = S.d?.question;
      if (act === 'start') run(root, () => call('/start', { lang: lang === 'it' ? 'it' : 'en', mode: 'text' }));
      else if (act === 'restart') run(root, () => call('/start', { lang: lang === 'it' ? 'it' : 'en', mode: 'text', restart: true }));
      else if (act === 'send') {
        const body = M.isChoice(q) ? M.choiceBody(S.d, q, S.picks) : M.answerBody(S.d, S.draft);
        if (body) run(root, () => call('/answer', body));
      } else if (act === 'skip') run(root, () => call('/answer', M.skipBody(S.d)));
      else if (act === 'confirm') run(root, () => call('/confirm', M.confirmBody(S.d.readback, S.decisions, S.edits, S.d.seq)));
      else if (act === 'pause') run(root, () => call('/pause', {}));
      else if (act === 'finish') run(root, () => call('/finish', {}));
      else if (act === 'reset') run(root, () => call('/reset', {}));
    });
    root.addEventListener('input', e => {
      if (e.target.dataset.iv === 'draft') {
        S.draft = e.target.value;
        const btn = root.querySelector('[data-iv="send"]');
        if (btn) btn.disabled = !M.answerBody(S.d, S.draft) || S.busy;
      } else if (e.target.dataset.ivEdit) S.edits[e.target.dataset.ivEdit] = e.target.value;
    });
    root.addEventListener('change', e => {
      if (e.target.dataset.ivPick) { S.picks[e.target.dataset.ivPick] = e.target.value; draw(root); }
    });
  }
  try { S.d = await call(''); } catch (e) { S.d = null; S.error = t(M.errorKey(e)); }
  draw(root);
}
