// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Importa le chat (SPEC §234): the data export of ChatGPT, Claude or Google (Gemini activity,
 * Calendar), or an .ics file.
 *
 *   1. choose the source and the file: it is read ON THE SERVER, into a temporary file that is deleted
 *      at once; only what you wrote is kept for the job, until it ends;
 *   2. the local model reads it in the background, within a budget of calls and minutes; you can pause,
 *      resume or stop (stopping deletes everything);
 *   3. what it found waits for your «giusto / rivedi dopo / sbagliato / vecchio»: nothing is saved before.
 * Pure logic: ./import-chats-model.js. Every text from the export is data and goes through escHtml().
 */
import { assist } from '../chat/client.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import * as M from './import-chats-model.js';

const S = { source: 'chatgpt', file: null, job: null, cands: null, decisions: {}, busy: false, error: '',
  result: null, calls: 0, minutes: 0, timer: null };

const sect = (title, bodyHtml) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>${bodyHtml}</div>`;
const BASE = '/v1/onboarding/import';

function itemHtml(c) {
  const chosen = S.decisions[c.id] || '';
  const buttonsHtml = M.choicesFor(c).map(ch => `<button type="button" class="btn btn-sm${chosen === ch ? ' btn--primary' : ''}"
      data-ic-choice="${escHtml(ch)}" data-id="${escHtml(c.id)}" aria-pressed="${chosen === ch ? 'true' : 'false'}">${escHtml(t(`tab.sistema.importai.choice.${ch}`))}</button>`).join('');
  const whenHtml = c.last_seen && c.last_seen !== 'unknown'
    ? `<span class="badge">${escHtml(t('tab.sistema.importai.last_seen', { date: c.last_seen }))}</span>` : '';
  const collHtml = c.collides_with ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.collides', { text: c.collides_with.text || '' }))}</div>` : '';
  return `<div class="settings-row ai-item"><div class="settings-val"><div>${escHtml(c.text)}</div>${whenHtml}${collHtml}</div>
    <div class="ai-choices" role="group" aria-label="${escHtml(t('tab.sistema.importai.choose'))}">${buttonsHtml}</div></div>`;
}

function reviewHtml() {
  const list = S.cands;
  if (!list || !list.length) return '';
  const cardsHtml = M.cards(list).map((g, i) => sect(t('tab.sistema.importai.card', { n: i + 1 }), g.map(itemHtml).join(''))).join('');
  const tl = M.tally(list, S.decisions);
  return sect(t('tab.sistema.importchats.step3'), `<div class="settings-note">${escHtml(t('tab.sistema.importchats.step3_note'))}</div>`)
    + cardsHtml + `<div class="settings-row settings-row--center">
      <span class="settings-val">${escHtml(t('tab.sistema.importai.tally', { save: tl.save, right: tl.right, later: tl.later, skipped: tl.none + tl.wrong + tl.old }))}</span>
      <button type="button" class="btn btn--primary" data-ic="commit"${tl.save && !S.busy ? '' : ' disabled'}>${escHtml(t('tab.sistema.importai.save'))}</button></div>`;
}

function jobHtml() {
  const j = S.job;
  if (!j) return '';
  const m = M.statusMessage(j);
  const a = M.actions(j);
  const btn = (act, key, primary) => `<button type="button" class="btn${primary ? ' btn--primary' : ''}" data-ic="${escHtml(act)}"${S.busy ? ' disabled' : ''}>${escHtml(t(key))}</button>`;
  const startHtml = a.start ? btn('start', j.status === 'paused' ? 'tab.sistema.importchats.resume' : 'tab.sistema.importchats.start', true) : '';
  const pauseHtml = a.pause ? btn('pause', 'tab.sistema.importchats.pause', false) : '';
  const abortHtml = a.abort ? btn('abort', 'tab.sistema.importchats.abort', false) : '';
  const reviewBtnHtml = a.review ? btn('review', 'tab.sistema.importchats.review', false) : '';
  const budgetHtml = a.start ? `<div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="ic-calls">${escHtml(t('tab.sistema.importchats.max_calls'))}</label>
      <input id="ic-calls" type="number" min="1" max="400" class="search-input set-select" data-ic-input="calls" value="${Number(S.calls) || ''}" placeholder="${Number(j.budget?.max_calls) || 150}">
      <label class="settings-key settings-key--auto" for="ic-min">${escHtml(t('tab.sistema.importchats.max_minutes'))}</label>
      <input id="ic-min" type="number" min="1" max="240" class="search-input set-select" data-ic-input="minutes" value="${Number(S.minutes) || ''}" placeholder="${Number(j.budget?.max_minutes) || 60}"></div>` : '';
  return sect(t('tab.sistema.importchats.step2'), `<div class="settings-note" role="status">${escHtml(t(m.key, m.params))}</div>
    <progress max="100" value="${Number(M.percent(j))}" aria-label="${escHtml(t('tab.sistema.importchats.progress_aria'))}"></progress>
    <div class="settings-note">${escHtml(t('tab.sistema.importchats.found_line', { found: j.candidates || 0, errors: j.errors || 0 }))}</div>
    ${budgetHtml}<div class="settings-row">${startHtml}${pauseHtml}${reviewBtnHtml}${abortHtml}</div>`);
}

function draw(root) {
  const sourcesHtml = M.SOURCES.map(s => `<option value="${escHtml(s)}"${S.source === s ? ' selected' : ''}>${escHtml(t(`tab.sistema.importchats.source.${s}`))}</option>`).join('');
  const ok = S.file ? M.checkFile(S.file, S.source) : { ok: false };
  const errHtml = S.error ? `<div class="settings-note settings-err" role="alert">${escHtml(S.error)}</div>` : '';
  const fileErrHtml = S.file && !ok.ok && ok.key ? `<div class="settings-note settings-err">${escHtml(t(ok.key))}</div>` : '';
  const resultHtml = S.result ? `<div class="settings-note" role="status">${escHtml(t('tab.sistema.importai.done', {
    saved: S.result.saved || 0, confirmed: S.result.confirmed || 0, review: S.result.for_review || 0, discarded: S.result.discarded || 0 }))}</div>` : '';
  const intro = sect(t('tab.sistema.importchats.title'), `<div class="settings-note">${escHtml(t('tab.sistema.importchats.intro'))}</div>`);
  const step1 = sect(t('tab.sistema.importchats.step1'), `<div class="settings-row settings-row--center">
      <label class="settings-key settings-key--auto" for="ic-source">${escHtml(t('tab.sistema.importchats.source_label'))}</label>
      <select id="ic-source" data-ic="source" class="search-input set-select">${sourcesHtml}</select></div>
    <div class="settings-note">${escHtml(t(`tab.sistema.importchats.hint.${S.source}`))}</div>
    <div class="settings-row settings-row--center"><input type="file" id="ic-file" data-ic="file" accept=".zip,.json,.ics"
      aria-label="${escHtml(t('tab.sistema.importchats.file_label'))}">
      <button type="button" class="btn btn--primary" data-ic="upload"${ok.ok && !S.busy ? '' : ' disabled'}>${escHtml(t(S.busy ? 'tab.sistema.importchats.uploading' : 'tab.sistema.importchats.upload'))}</button></div>
    ${fileErrHtml}`);
  root.innerHTML = intro + step1 + jobHtml() + reviewHtml() + resultHtml + errHtml;
}

function stopPolling() { if (S.timer) { clearInterval(S.timer); S.timer = null; } }

async function refresh(root) {
  try { S.job = (await assist(`${BASE}/jobs`, { space: false })).job; } catch (e) { S.error = t(M.errorKey(e)); }
  if (S.job && M.actions(S.job).poll) {
    if (!S.timer) S.timer = setInterval(() => { if (!root.isConnected) return stopPolling(); refresh(root); }, M.POLL_MS);
  } else stopPolling();
  draw(root);
}

async function act(root, fn) {
  S.busy = true; S.error = '';
  draw(root);
  try { await fn(); } catch (e) { S.error = t(M.errorKey(e)); }
  S.busy = false;
  await refresh(root);
}

async function loadCandidates(root) {
  await act(root, async () => {
    const d = await assist(`${BASE}/jobs/${encodeURIComponent(S.job.id)}/candidates`, { space: false });
    S.cands = d.candidates || []; S.decisions = {};
  });
}

export async function renderImportChats(root) {
  root.innerHTML = '<div class="settings-note">…</div>';
  stopPolling();
  if (root.dataset.icBound !== '1') {
    root.dataset.icBound = '1';
    root.addEventListener('click', e => {
      const b = e.target.closest('[data-ic], [data-ic-choice]');
      if (!b) return;
      if (b.dataset.icChoice) {
        S.decisions[b.dataset.id] = S.decisions[b.dataset.id] === b.dataset.icChoice ? '' : b.dataset.icChoice;
        draw(root);
        return;
      }
      const a = b.dataset.ic;
      const id = S.job && encodeURIComponent(S.job.id);
      if (a === 'upload' && S.file && M.checkFile(S.file, S.source).ok) {
        act(root, async () => { S.cands = null; S.result = null; await assist(M.uploadPath(S.source), { method: 'POST', body: S.file, space: false }); S.file = null; });
      } else if (a === 'start') act(root, () => assist(`${BASE}/jobs/${id}/start`, { method: 'POST', body: M.startBody(S.calls, S.minutes), space: false }));
      else if (a === 'pause') act(root, () => assist(`${BASE}/jobs/${id}/pause`, { method: 'POST', body: {}, space: false }));
      else if (a === 'abort') act(root, async () => { await assist(`${BASE}/jobs/${id}/abort`, { method: 'POST', body: {}, space: false }); S.cands = null; toast(t('tab.sistema.importchats.aborted')); });
      else if (a === 'review') loadCandidates(root);
      else if (a === 'commit') {
        act(root, async () => {
          const res = await assist(`${BASE}/jobs/${id}/commit`, { method: 'POST', body: M.commitBody(S.cands, S.decisions), space: false });
          S.result = res.report; S.cands = null; S.decisions = {};
        });
      }
    });
    root.addEventListener('change', e => {
      if (e.target.dataset.ic === 'source') { S.source = M.SOURCES.includes(e.target.value) ? e.target.value : 'chatgpt'; draw(root); }
      if (e.target.dataset.ic === 'file') { S.file = e.target.files && e.target.files[0] ? e.target.files[0] : null; draw(root); }
    });
    root.addEventListener('input', e => {
      const k = e.target.dataset.icInput;
      if (k) S[k] = parseInt(e.target.value, 10) || 0;
    });
  }
  await refresh(root);
}
