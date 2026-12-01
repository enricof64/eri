// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio, «Notes» panel (SPEC §422): what an agent keeps between runs. The person sees the lines, the
 * gauge («N lines not loaded»), the change journal with Undo, edits the text, and switches the notes on or off
 * for this agent. Every server string is escaped. The text is the agent's own working notes: it is shown and
 * edited here, never executed. Pure logic: js/chat/studio-notes-model.js (tests/studio-notes.test.mjs).
 *
 * Mounted by the Studio's panel registry (js/chat/studio-panels.js): the `panel` below is the «Notes» tab (an
 * agent picker, then `mountNotes(box, { assist, agent, errorText })`). The tab exists only when the server says
 * the notes are on (catalogue `autonomy.agent_notes`).
 */
import { t, d as fmtIn } from '../i18n.js';
import { assist as rawAssist } from './client.js';
import { escHtml, toast } from '../ui.js';
import * as M from './studio-notes-model.js';

const enc = encodeURIComponent;

export async function mountNotes(box, { assist, agent, errorText = e => (e && e.message) || String(e) }) {
  if (!box || !agent) return;
  let st = { available: false };
  let text = '';

  async function load() {
    try {
      st = M.panelState(await assist(`/v1/agents/${enc(agent.id)}/notes`));
    } catch (e) {
      st = { available: false };   // 404: the install has the notes off. Nothing is shown, nothing is broken.
    }
    text = st.available ? M.linesToText(st.lines) : '';
    render();
  }

  function render() {
    if (!st.available) { box.innerHTML = ''; return; }
    const editable = agent.editable !== false;
    const over = st.notLoaded > 0;
    const journal = st.journal.map(j => M.journalRow(j, ms => fmtIn(ms))).map(r =>
      `<li><span class="st-notes-who">${escHtml(r.who)}</span> ${escHtml(r.summary)} <small>${escHtml(r.at)}</small></li>`).join('');
    box.innerHTML = `<fieldset class="st-card st-notes"${editable ? '' : ' disabled'}>
      <legend>${escHtml(t('tab.chat.studio.notes.title'))}</legend>
      <p class="chat-auto-dim">${escHtml(t('tab.chat.studio.notes.intro'))}</p>
      <label class="chat-check"><input type="checkbox" data-st-notes="switch"${st.enabled ? ' checked' : ''}>
        ${escHtml(t('tab.chat.studio.notes.switch'))}</label>
      ${st.tampered ? `<p class="chat-auto-note" role="alert">${escHtml(t('tab.chat.studio.notes.tampered'))}</p>` : ''}
      <label class="chat-field"><span class="st-sr">${escHtml(t('tab.chat.studio.notes.title'))}</span>
        <textarea data-st-notes="text" rows="8" spellcheck="false">${escHtml(text)}</textarea></label>
      <p class="chat-auto-dim" data-st-notes="gauge"${over ? ' role="status"' : ''}>${escHtml(M.gaugeText(st, t))}
        · ${escHtml(t('tab.chat.studio.notes.bytes', { n: st.bytes, max: st.maxBytes }))}</p>
      <small class="chat-auto-dim">${escHtml(t('tab.chat.studio.notes.secrets'))}</small>
      <div class="chat-form-actions st-actions">
        <button type="button" class="btn" data-st-notes="undo"${st.canUndo ? '' : ' disabled'}>${escHtml(t('tab.chat.studio.notes.undo'))}</button>
        <span class="chat-grow"></span>
        <button type="button" class="btn btn--primary" data-st-notes="save">${escHtml(t('common.save'))}</button>
      </div>
      ${journal ? `<h4>${escHtml(t('tab.chat.studio.notes.journal'))}</h4><ul class="st-notes-journal">${journal}</ul>` : ''}
    </fieldset>`;
  }

  async function act(fn, okKey) {
    try {
      const r = await fn();
      if (r) { st = M.panelState(r); text = M.linesToText(st.lines); }
      if (okKey) toast(t(okKey));
    } catch (e) {
      // 409: the agent or another tab changed the notes; show them again instead of overwriting
      toast(errorText(e));
      if (e && e.status === 409) await load(); else render();
      return;
    }
    render();
  }

  box.addEventListener('input', e => {
    if (e.target && e.target.dataset && e.target.dataset.stNotes === 'text') text = e.target.value;
  });
  box.addEventListener('change', e => {
    if (e.target && e.target.dataset && e.target.dataset.stNotes === 'switch') {
      const on = e.target.checked;
      act(async () => {
        await assist(`/v1/agents/${enc(agent.id)}`, { method: 'PATCH', body: { notes: { enabled: on } } });
        return await assist(`/v1/agents/${enc(agent.id)}/notes`);
      }, on ? 'tab.chat.studio.notes.on' : 'tab.chat.studio.notes.off');
    }
  });
  box.addEventListener('click', e => {
    const b = e.target && e.target.closest && e.target.closest('[data-st-notes]');
    if (!b) return;
    if (b.dataset.stNotes === 'save') {
      act(() => assist(`/v1/agents/${enc(agent.id)}/notes`, { method: 'PUT', body: M.saveBody(st, text) }), 'tab.chat.studio.notes.saved');
    } else if (b.dataset.stNotes === 'undo') {
      act(() => assist(`/v1/agents/${enc(agent.id)}/notes/undo`, { method: 'POST', body: { expected_version: st.version } }), 'tab.chat.studio.notes.undone');
    }
  });
  await load();
}

// ── the Studio tab ──────────────────────────────────────────────────────────────────────────────────────
const S = { enabled: false, agents: null, open: null };
let transport = rawAssist;
let redraw = () => {};
let errText = e => (e && e.message) || String(e);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.render) redraw = c.render;
  if (c.errorText) errText = c.errorText;
}
async function setCaps(caps) { S.enabled = !!(caps && caps.agent_notes); }
function reset() { S.agents = null; S.open = null; }
async function load() {
  if (!S.enabled) { S.agents = []; redraw(); return; }
  try { S.agents = M.editableAgents((await transport('/v1/agents')).results); } catch (e) { S.agents = []; toast(errText(e)); }
  redraw();
}
function html() {
  if (S.agents === null) { load(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (!S.agents.length) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.studio.notes.none'))}</p>`;
  const picksHtml = S.agents.map(a => `<button type="button" class="btn${S.open === a.id ? ' btn--primary' : ''}" data-nt="open" data-id="${escHtml(a.id)}">${escHtml(`${a.emoji || ''} ${a.name}`.trim())}</button>`).join(' ');
  if (S.open) setTimeout(() => {
    const box = typeof document !== 'undefined' && document.querySelector('[data-nt-box]');
    const agent = S.agents.find(a => a.id === S.open);
    if (box && agent && !box.dataset.mounted) { box.dataset.mounted = '1'; mountNotes(box, { assist: transport, agent, errorText: errText }); }
  }, 0);
  return `<p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.studio.notes.pick'))}</p><div class="st-row st-row--wrap">${picksHtml}</div><div data-nt-box></div>`;
}
function onClick(e) {
  const b = e.target.closest && e.target.closest('[data-nt="open"]');
  if (!b) return false;
  S.open = b.dataset.id;
  redraw();
  return true;
}

export const panel = { id: 'notes', labelKey: 'tab.chat.studio.notes.tab', visible: () => S.enabled, configure, setCaps, load, reset, html, onClick };
