// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Proposals inbox — the «Proposals» tab of the Agent Studio (docs/brain-assist/SPEC.md §423): what unattended
 * agents wanted to do and a person has not decided yet, across all agents, grouped by agent. Approve / Reject
 * call the existing endpoints (`POST /v1/agents/proposals/{id}/approve|reject`); the server decides who may
 * (the owner's app or web login, the person the run acted for) and shows its refusal as text. Nothing is ever
 * run from here without that click. The tab exists only when the server has the inbox on
 * (catalogue `autonomy.proposals_inbox`); otherwise the Studio is exactly as before.
 *
 * Mounted through js/chat/studio-panels.js. Every server string is escaped. Pure part: proposals.js.
 */
import { t } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as PX from './proposals.js';

const enc = encodeURIComponent;
const S = { enabled: null, summary: null, rows: null, busy: false };
let transport = rawAssist;
let redraw = () => {};
let errorText = e => String((e && e.message) || e);
const assist = (path, opts) => transport(path, opts);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.render) redraw = c.render;
  if (c.errorText) errorText = c.errorText;
}

/** The flag is the server's (catalogue `autonomy.proposals_inbox`); the summary only feeds the tab's badge. */
async function setCaps(caps) {
  S.enabled = !!(caps && caps.proposals_inbox);
  S.summary = null;
  if (!S.enabled) return;
  try { S.summary = await assist('/v1/agents/proposals/summary'); } catch (_) { S.summary = null; }
}

async function load() {
  if (!S.enabled) { S.rows = []; redraw(); return; }
  try { S.summary = await assist('/v1/agents/proposals/summary'); } catch (_) { /* the badge stays as it was */ }
  try { S.rows = (await assist('/v1/agents/proposals')).results || []; } catch (e) { S.rows = S.rows || []; toast(errorText(e)); }
  redraw();
}

function reset() { S.rows = null; }

const visible = () => S.enabled === true;

function ageText(r) {
  const a = PX.ageParts(PX.rowAge(r));
  return t(`tab.chat.proposals.age.${a.unit}`, { n: String(a.n) });
}

function rowHtml(r) {
  const lines = PX.paramLines(r.params).map(l => `<li><span class="st-prop-k">${escHtml(l.name)}</span> <code>${escHtml(l.value)}</code></li>`).join('');
  const st = PX.stateOf(r.status);
  const buttons = PX.canDecide(r) ? `<div class="st-row">
      <button type="button" class="btn btn--primary" data-px="approve" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.auto.approve'))}</button>
      <button type="button" class="btn" data-px="reject" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.studio.auto.reject'))}</button></div>` : '';
  return `<div class="st-prop" data-focus="${escHtml(r.id)}">
      <div><strong>${escHtml(r.label || r.tool || '')}</strong>
        <small class="chat-auto-dim">${escHtml(ageText(r))} · ${escHtml(t(`tab.chat.proposals.state.${st}`))}</small></div>
      <ul class="st-prop-params">` + lines + '</ul>' + buttons + '</div>';
}

function html() {
  if (S.rows === null) { load(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (!S.enabled) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.proposals.off'))}</p>`;
  const groups = PX.groupByAgent(S.rows);
  if (!groups.length) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.proposals.empty'))}</p>`;
  return `<p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.proposals.lead'))}</p>` + groups.map(g => `
    <section class="st-card"><h4>${escHtml(g.name || t('tab.chat.proposals.agent'))}
      <small class="chat-auto-dim">${escHtml(t('tab.chat.proposals.count', { n: String(g.rows.length) }))}</small></h4>
      ` + g.rows.map(rowHtml).join('') + '</section>').join('');
}

function onClick(e) {
  const b = e.target.closest('[data-px]');
  if (!b) return false;
  decide(b.dataset.px === 'approve', b.dataset.id);
  return true;
}

async function decide(approve, id) {
  if (S.busy) return;
  S.busy = true;
  try {
    if (approve) await assist(`/v1/agents/proposals/${enc(id)}/approve`, { method: 'POST' });
    else await assist(`/v1/agents/proposals/${enc(id)}/reject`, { method: 'POST' });
    toast(t(approve ? 'tab.chat.studio.auto.approved' : 'tab.chat.studio.auto.rejected'));
  } catch (err) {
    const k = PX.decideErrorKey(err);
    toast(k ? t(`tab.chat.proposals.err.${k}`) : errorText(err));
  } finally {
    S.busy = false;
  }
  load();
}

export const panel = { id: 'proposals', labelKey: 'tab.chat.proposals.tab', visible, configure, setCaps, load, reset, html, onClick,
  badge: () => (S.enabled ? PX.badgeCount(S.summary) : 0) };
