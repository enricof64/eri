// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Impostazioni → Importa da un altro assistente (SPEC §220).
 *
 * Three steps, nothing saved before the third:
 *   1. copy the prompt, paste it into the other assistant (ChatGPT, Claude,
 *      Gemini…), which answers with one JSON block;
 *   2. paste that answer here: «Controlla» parses and checks it on the server
 *      (no model is called) and WRITES NOTHING;
 *   3. cards of 6 facts, each marked giusto / rivedi dopo / sbagliato / vecchio;
 *      only the marked ones are saved, as memories with provenance «imported».
 *
 * The pasted text is untrusted data: it only ever reaches the page through
 * escHtml(), and the server rejects anything that talks to an assistant.
 * Pure logic: ./import-ai-model.js.
 */
import { assist } from '../chat/client.js';
import { api, errMessage } from '../api.js';
import { escHtml, toast } from '../ui.js';
import { t } from '../i18n.js';
import { copyText } from './collega-app-tokens.js';
import * as M from './import-ai-model.js';

const S = { lang: 'en', assistant: 'chatgpt', prompt: null, status: null, preview: null,
  paste: '', decisions: {}, busy: false, result: null, error: '' };

function legacyCopy(text) {
  const ta = document.createElement('textarea');
  ta.value = text;
  ta.setAttribute('readonly', '');
  ta.style.position = 'fixed';
  ta.style.opacity = '0';
  document.body.appendChild(ta);
  ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch { ok = false; }
  ta.remove();
  return ok;
}

const sect = (title, bodyHtml) =>
  `<div class="settings-section"><div class="settings-title">${escHtml(title)}</div>${bodyHtml}</div>`;

function warningHtml() {
  const key = M.warningKey(S.status);
  return key ? `<div class="settings-note settings-err" role="alert">${escHtml(t(key))}</div>` : '';
}

function problemsHtml() {
  const list = [...(S.preview?.problems || []), ...(S.preview?.warnings || [])];
  if (!list.length) return '';
  const rowsHtml = list.map(p => {
    const m = M.problemMessage(p);
    return `<li>${escHtml(t(m.key, m.params))}</li>`;
  }).join('');
  return `<ul class="settings-note" role="alert">${rowsHtml}</ul>`;
}

function itemHtml(c) {
  const chosen = S.decisions[c.id] || '';
  const buttonsHtml = M.choicesFor(c).map(ch => `
    <button type="button" class="btn btn-sm${chosen === ch ? ' btn--primary' : ''}" data-ai-choice="${escHtml(ch)}"
            data-id="${escHtml(c.id)}" aria-pressed="${chosen === ch ? 'true' : 'false'}">${escHtml(t(`tab.sistema.importai.choice.${ch}`))}</button>`).join('');
  const flagsHtml = (c.flags || []).filter(f => /^[a-z_]+$/.test(f))
    .map(f => `<span class="badge">${escHtml(t(`tab.sistema.importai.flag.${f}`))}</span>`).join(' ');
  const basisHtml = `<span class="badge">${escHtml(t(`tab.sistema.importai.basis.${c.basis === 'unknown' ? 'unknown' : c.basis}`))}</span>`;
  const confHtml = `<span class="badge">${escHtml(t(`tab.sistema.importai.confidence.${c.confidence}`))}</span>`;
  const evHtml = c.evidence ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.evidence', { text: c.evidence }))}</div>` : '';
  const collHtml = c.collides_with ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.collides', { text: c.collides_with.text || '' }))}</div>` : '';
  const whenHtml = c.last_seen && c.last_seen !== 'unknown'
    ? `<span class="badge">${escHtml(t('tab.sistema.importai.last_seen', { date: c.last_seen }))}</span>` : '';
  return `<div class="settings-row ai-item" data-ai-item="${escHtml(c.id)}">
      <div class="settings-val">
        <div>${escHtml(c.text)}</div>
        <div>${basisHtml} ${confHtml} ${whenHtml} ${flagsHtml}</div>
        ${evHtml}${collHtml}
      </div>
      <div class="ai-choices" role="group" aria-label="${escHtml(t('tab.sistema.importai.choose'))}">${buttonsHtml}</div>
    </div>`;
}

function reviewHtml() {
  const p = S.preview;
  if (!p || !p.ok) return '';
  const cardsHtml = M.cards(p.candidates).map((group, i) => sect(
    t('tab.sistema.importai.card', { n: i + 1 }), group.map(itemHtml).join(''))).join('');
  const tl = M.tally(p.candidates, S.decisions);
  const rejectedRowsHtml = (p.rejected || []).map(r => {
    const m = M.reasonMessage(r.reason);
    const cat = String(r.reason || '').startsWith('sensitive:') ? { ...m.params, category: t(M.categoryKey(m.params.category)) } : m.params;
    return `<li>${escHtml(t(m.key, cat))}: ${escHtml(r.text || '')}</li>`;
  }).join('');
  const rejected = (p.rejected || []).length ? `<details class="settings-note"><summary>${escHtml(
    t('tab.sistema.importai.rejected', { count: p.rejected.length }))}</summary><ul>${rejectedRowsHtml}</ul></details>` : '';
  const forgetRowsHtml = (p.forget || []).map(f => `<li>${escHtml(f.text)}</li>`).join('');
  const forget = (p.forget || []).length ? `<details class="settings-note"><summary>${escHtml(
    t('tab.sistema.importai.forget', { count: p.forget.length }))}</summary><p>${escHtml(t('tab.sistema.importai.forget_note'))}</p><ul>${forgetRowsHtml}</ul></details>` : '';
  const empties = (p.gaps || []).length ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.gaps', { list: p.gaps.join(', ') }))}</div>` : '';
  const omitted = (p.omitted || []).length ? `<div class="settings-note">${escHtml(t('tab.sistema.importai.omitted', { list: p.omitted.join(', ') }))}</div>` : '';
  const bar = `<div class="settings-row settings-row--center">
      <span class="settings-val">${escHtml(t('tab.sistema.importai.tally', { save: tl.save, right: tl.right, later: tl.later, skipped: tl.none + tl.wrong + tl.old }))}</span>
      <button type="button" class="btn btn--primary" data-ai="commit"${tl.save && !S.busy ? '' : ' disabled'}>${escHtml(t('tab.sistema.importai.save'))}</button>
    </div>`;
  return sect(t('tab.sistema.importai.step3'), `<div class="settings-note">${escHtml(t('tab.sistema.importai.step3_note'))}</div>`)
    + cardsHtml + rejected + forget + empties + omitted + bar;
}

function resultHtml() {
  const m = M.reportMessage(S.result);
  if (!m) return '';
  return `<div class="settings-note" role="status">${escHtml(t(m.key, m.params))}</div>`;
}

function draw(root) {
  const langsHtml = M.LANGS.map(l => `<option value="${escHtml(l)}"${S.lang === l ? ' selected' : ''}>${escHtml(t(`tab.sistema.importai.lang.${l}`))}</option>`).join('');
  const assistantsHtml = M.ASSISTANTS.map(a => `<option value="${escHtml(a)}"${S.assistant === a ? ' selected' : ''}>${escHtml(t(`tab.sistema.importai.assistant.${a}`))}</option>`).join('');
  const intro = sect(t('tab.sistema.importai.title'),
    `<div class="settings-note">${escHtml(t('tab.sistema.importai.intro'))}</div>${warningHtml()}`);
  const step1 = sect(t('tab.sistema.importai.step1'),
    `<div class="settings-row settings-row--center">
       <label class="settings-key settings-key--auto" for="ai-lang">${escHtml(t('tab.sistema.importai.lang_label'))}</label>
       <select id="ai-lang" data-ai="lang" class="search-input set-select">${langsHtml}</select>
       <label class="settings-key settings-key--auto" for="ai-assistant">${escHtml(t('tab.sistema.importai.assistant_label'))}</label>
       <select id="ai-assistant" data-ai="assistant" class="search-input set-select">${assistantsHtml}</select>
     </div>
     <div class="settings-note">${escHtml(t(`tab.sistema.importai.hint.${S.assistant}`))}</div>
     <div class="settings-row"><button type="button" class="btn btn--primary" data-ai="copy"${S.prompt ? '' : ' disabled'}>${escHtml(t('tab.sistema.importai.copy'))}</button>
       <button type="button" class="btn" data-ai="copy2"${S.prompt ? '' : ' disabled'}>${escHtml(t('tab.sistema.importai.copy2'))}</button></div>
     <details class="settings-note"><summary>${escHtml(t('tab.sistema.importai.show_prompt'))}</summary>
       <textarea class="search-input" rows="10" readonly aria-label="${escHtml(t('tab.sistema.importai.show_prompt'))}">${escHtml(S.prompt?.prompt || '')}</textarea></details>`);
  const state = M.pasteState(S.paste);
  const step2 = sect(t('tab.sistema.importai.step2'),
    `<div class="settings-note">${escHtml(t('tab.sistema.importai.step2_note'))}</div>
     <textarea id="ai-paste" class="search-input" rows="8" data-ai="paste" maxlength="${Number(M.PASTE_MAX) * 2}"
       placeholder="${escHtml(t('tab.sistema.importai.paste_placeholder'))}" aria-label="${escHtml(t('tab.sistema.importai.step2'))}">${escHtml(S.paste)}</textarea>
     <div class="settings-row"><button type="button" class="btn btn--primary" data-ai="check"${state === 'ok' && !S.busy ? '' : ' disabled'}>${escHtml(t(S.busy ? 'tab.sistema.importai.checking' : 'tab.sistema.importai.check'))}</button>
       ${state === 'too_large' ? `<span class="settings-note">${escHtml(t('tab.sistema.importai.problem.too_large', { limit: M.PASTE_MAX }))}</span>` : ''}</div>
     ${S.error ? `<div class="settings-note settings-err" role="alert">${escHtml(S.error)}</div>` : ''}${problemsHtml()}`);
  root.innerHTML = intro + step1 + step2 + reviewHtml() + resultHtml();
}

async function loadAssets(root) {
  try { S.status = await assist('/v1/onboarding/status', { space: false }); } catch { S.status = null; }
  try { S.prompt = await assist(`/v1/onboarding/export-prompt?lang=${encodeURIComponent(S.lang)}`, { space: false }); } catch { S.prompt = null; }
  draw(root);
}

async function check(root) {
  S.busy = true; S.error = ''; S.preview = null; S.result = null; S.decisions = {};
  draw(root);
  try {
    S.preview = await assist('/v1/onboarding/import/preview', { method: 'POST', body: { paste: S.paste }, space: false });
  } catch (e) { S.error = errMessage(e); }
  S.busy = false;
  draw(root);
}

async function commit(root) {
  S.busy = true; S.error = '';
  draw(root);
  try {
    S.result = await assist('/v1/onboarding/import/commit', { method: 'POST',
      body: M.commitBody(S.paste, S.preview?.candidates, S.decisions), space: false });
    if (S.result?.report?.saved) {
      try { await api('/v1/me/onboarding', { method: 'PUT', body: { status: 'done' }, space: false }); } catch { /* the state is a convenience */ }
    }
    S.preview = null; S.paste = ''; S.decisions = {};
  } catch (e) { S.error = errMessage(e); }
  S.busy = false;
  draw(root);
}

export async function renderImportAi(root) {
  root.innerHTML = '<div class="settings-note">…</div>';
  if (root.dataset.aiBound !== '1') {
    root.dataset.aiBound = '1';
    root.addEventListener('click', async e => {
      const b = e.target.closest('[data-ai], [data-ai-choice]');
      if (!b) return;
      if (b.dataset.aiChoice) {
        S.decisions[b.dataset.id] = S.decisions[b.dataset.id] === b.dataset.aiChoice ? '' : b.dataset.aiChoice;
        draw(root);
        return;
      }
      const act = b.dataset.ai;
      if (act === 'copy' || act === 'copy2') {
        const text = act === 'copy' ? S.prompt?.prompt : S.prompt?.pass2;
        const res = await copyText(text || '', { clipboard: navigator.clipboard,
          isSecureContext: window.isSecureContext, fallback: legacyCopy });
        toast(t(res === 'ok' ? 'common.copied' : 'tab.sistema.importai.copy_unavailable'));
      } else if (act === 'check') check(root);
      else if (act === 'commit') commit(root);
    });
    root.addEventListener('input', e => {
      if (e.target.dataset.ai === 'paste') {
        S.paste = e.target.value;
        const btn = root.querySelector('[data-ai="check"]');
        if (btn) btn.disabled = M.pasteState(S.paste) !== 'ok' || S.busy;
      }
    });
    root.addEventListener('change', e => {
      if (e.target.dataset.ai === 'lang') { S.lang = M.LANGS.includes(e.target.value) ? e.target.value : 'en'; loadAssets(root); }
      if (e.target.dataset.ai === 'assistant') {
        S.assistant = M.ASSISTANTS.includes(e.target.value) ? e.target.value : 'other';
        draw(root);
      }
    });
  }
  await loadAssets(root);
}
