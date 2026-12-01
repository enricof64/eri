// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Roster — the «Roster» tab of the Agent Studio (docs/brain-assist/SPEC.md §425): your agents as a list of
 * contacts with a live state chip (working on X, waiting for you, idle, paused), what waits for you, the usage
 * meter and a way into each agent's home chat. The state is the server's (`GET /v1/agents/roster`, derived from
 * schedules, runs, proposals and approvals); this page only draws it and refreshes it while it is open.
 *
 * Mounted through js/chat/studio-panels.js. The tab exists only when the catalogue says `roster`; otherwise the
 * Studio is exactly as before. Every server string is escaped. Pure part: roster.js.
 */
import { t, d as fmtIn } from '../i18n.js';
import { escHtml, toast } from '../ui.js';
import { assist as rawAssist } from './client.js';
import * as RX from './roster.js';
import { boardPath } from '../work/handoff-chip-model.js';

const enc = encodeURIComponent;
const REFRESH_MS = 15000;
const RUN_STATUS = ['ok', 'failed', 'skipped', 'interrupted', 'missed'];
const S = { enabled: null, home: false, proposals: false, board: false, rows: null, waiting: 0, busy: false, timer: null };
let transport = rawAssist;
let redraw = () => {};
let errorText = e => String((e && e.message) || e);
let open = () => {};
let edit = () => {};
let openPanel = () => {};
const assist = (path, opts) => transport(path, opts);

function configure(c) {
  if (c.assist) transport = c.assist;
  if (c.render) redraw = c.render;
  if (c.errorText) errorText = c.errorText;
  if (c.openConversation) open = c.openConversation;
  if (c.openAgent) edit = c.openAgent;
  if (c.openPanel) openPanel = c.openPanel;
}

/** The flag is the server's (catalogue `autonomy.roster`); a panel never probes its own route. */
async function setCaps(caps) {
  S.enabled = !!(caps && caps.roster);
  S.home = !!(caps && caps.home_channel);
  S.board = !!(caps && caps.handoff_record);         // SPEC §434: the way to the agent's board, only with the record on
  S.proposals = !!(caps && caps.proposals_inbox);   // the Proposals tab exists only with its own flag
  if (S.enabled && S.rows === null) { try { await fetchRows(); } catch (_) { S.rows = null; } }   // feeds the tab's badge
}

const visible = () => S.enabled === true;

function stop() { if (S.timer) { clearInterval(S.timer); S.timer = null; } }

async function fetchRows() {
  S.rows = (await assist('/v1/agents/roster')).agents || [];
  S.waiting = RX.waitingCount(S.rows);
}

async function load() {
  stop();
  if (!S.enabled) { S.rows = []; redraw(); return; }
  try { await fetchRows(); } catch (e) { S.rows = S.rows || []; toast(errorText(e)); }
  redraw();
  // «live»: refresh while the page is on screen; the timer ends by itself when the list leaves the DOM
  S.timer = setInterval(async () => {
    if (!document.querySelector('[data-roster-root]')) { stop(); return; }
    try { await fetchRows(); redraw(); } catch (_) { /* the next tick tries again */ }
  }, REFRESH_MS);
}

function reset() { stop(); S.rows = null; }

const when = v => { try { return fmtIn(new Date(v * 1000), { dateStyle: 'short', timeStyle: 'short' }); } catch { return ''; } };

function usageHtml(u) {
  const bar = m => {
    const text = m.cap
      ? t(`tab.chat.roster.usage.${m.kind}`, { used: m.kind === 'tokens' ? RX.compact(m.used) : String(m.used), cap: m.kind === 'tokens' ? RX.compact(m.cap) : String(m.cap) })
      : t(`tab.chat.roster.usage.${m.kind}_nocap`, { used: m.kind === 'tokens' ? RX.compact(m.used) : String(m.used) });
    const meter = m.pct === null ? '' : `<span class="rs-meter" data-tone="${escHtml(RX.meterTone(u))}" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${Number(m.pct)}"><span style="width:${Number(m.pct)}%"></span></span>`;
    return `<div class="rs-use"><small class="chat-auto-dim">${escHtml(text)}</small>${meter ? meter : ''}</div>`;
  };
  const rows = RX.meters(u).filter(m => m.cap || m.used > 0);
  if (!rows.length) return '';
  return rows.map(bar).join('') + (u && u.blocked ? `<p class="chat-auto-note" data-tone="err">${escHtml(t('tab.chat.roster.usage.blocked'))}</p>`
    : u && u.warn ? `<p class="chat-auto-note" data-tone="warn">${escHtml(t('tab.chat.roster.usage.warn'))}</p>` : '');
}

function rowHtml(r) {
  const st = RX.stateOf(r.state);
  const p = RX.pendingOf(r);
  const detail = st === 'working' && r.detail ? t('tab.chat.roster.working_on', { what: r.detail }) : '';
  const waiting = p.approvals || p.proposals ? t('tab.chat.roster.waiting', { a: String(p.approvals), p: String(p.proposals) }) : '';
  const last = r.last_run ? t('tab.chat.roster.last_run', { status: RUN_STATUS.includes(r.last_run.status) ? t(`tab.chat.roster.run_status.${r.last_run.status}`) : String(r.last_run.status || ''), when: when(r.last_run.at) }) : t('tab.chat.roster.never');
  const lines = [detail, waiting, last, r.last_error ? t('tab.chat.roster.last_error', { error: r.last_error }) : '',
    r.next_run ? t('tab.chat.roster.next_run', { when: when(r.next_run) }) : ''].filter(Boolean);
  const canHome = r.home_conversation || S.home;
  return `<section class="st-card rs-row" data-focus="${escHtml(r.id)}">
      <div class="rs-head"><span class="rs-emoji" aria-hidden="true">${escHtml(r.emoji || '🤖')}</span>
        <strong>${escHtml(r.name)}</strong>
        <span class="chat-auto-badge" data-tone="${escHtml(RX.tone(st))}">${escHtml(t(`tab.chat.roster.state.${st}`))}</span></div>
      <small class="chat-auto-dim">${escHtml(t('tab.chat.roster.autonomy', { level: t(`tab.chat.studio.auto.${r.autonomy || 'off'}`) }))}</small>
      ` + lines.map(l => `<small class="rs-line">${escHtml(l)}</small>`).join('') + usageHtml(r.usage) + `
      <div class="st-row">
        ${canHome ? `<button type="button" class="btn btn--primary" data-rs="home" data-id="${escHtml(r.id)}" data-conv="${escHtml(r.home_conversation || '')}">${escHtml(t('tab.chat.roster.open_home'))}</button>` : ''}
        ${p.proposals && S.proposals ? `<button type="button" class="btn" data-rs="proposals">${escHtml(t('tab.chat.roster.review_proposals', { n: String(p.proposals) }))}</button>` : ''}
        ${S.board && r.space_id ? `<button type="button" class="btn" data-rs="board" data-id="${escHtml(r.id)}" data-sid="${escHtml(r.space_id)}">${escHtml(t('tab.chat.roster.board'))}</button>` : ''}
        <button type="button" class="btn" data-rs="edit" data-id="${escHtml(r.id)}">${escHtml(t('tab.chat.roster.settings'))}</button>
      </div></section>`;
}

function html() {
  if (S.rows === null) { load(); return `<p class="chat-auto-empty">${escHtml(t('tab.chat.loading'))}</p>`; }
  if (!S.enabled) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.roster.off'))}</p>`;
  const rows = RX.sortRoster(S.rows);
  if (!rows.length) return `<p class="chat-auto-empty">${escHtml(t('tab.chat.roster.empty'))}</p>`;
  return `<div data-roster-root><p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.roster.lead'))}</p>` + rows.map(rowHtml).join('') + '</div>';
}

function onClick(e) {
  const b = e.target.closest('[data-rs]');
  if (!b) return false;
  if (b.dataset.rs === 'edit') edit(b.dataset.id);
  else if (b.dataset.rs === 'proposals') openPanel('proposals');
  else if (b.dataset.rs === 'board') openBoardOf(b.dataset.sid, b.dataset.id);
  else openHome(b.dataset.id, b.dataset.conv);
  return true;
}

/** The agent's board: the dashboard opens on it (the chat page is a separate page, so through the address). */
function openBoardOf(sid, agent) {
  const path = boardPath(sid, agent);
  if (path) location.assign(path);
}

/** The home chat: the id the roster already knows, else the server creates and pins it (`POST …/home`). */
async function openHome(agentId, known) {
  if (S.busy) return;
  S.busy = true;
  try {
    const cid = known || (await assist(`/v1/agents/${enc(agentId)}/home`, { method: 'POST' })).conversation_id;
    if (cid) open(cid);
  } catch (err) {
    toast(t('tab.chat.roster.home_err', { error: errorText(err) }));
  } finally {
    S.busy = false;
  }
}

export const panel = { id: 'roster', labelKey: 'tab.chat.roster.tab', visible, configure, setCaps, load, reset, html, onClick,
  badge: () => (S.enabled ? S.waiting : 0) };
