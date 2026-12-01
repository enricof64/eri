// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Lavagna agente (SPEC §427) — one agent's board of hand-offs: To do / In progress / In review / Blocked / Done.
 * The data is mem0-api's hand-off record (`/api/v1/spaces/{sid}/…`), the space named in the path. «Done» is a ticket
 * a person closed; a finished hand-off on an open ticket waits «In review». Read only: nothing here closes anything.
 * With the server's feature off the page says so (the server's precise code), it never guesses.
 */
import { escHtml } from '../ui.js';
import { t } from '../i18n.js';
import { workSpaces } from '../space-state.js';
import { assist } from '../chat/client.js';
import { empty, loading, failed, note, dot, chips } from '../work/ui.js';
import * as M from './lavagna-agente-model.js';
import { agentPath } from '../work/handoff-chip-model.js';

const KEY = 'sb-agent-board';
let root = null;
let S = { sid: '', agent: '', agents: [], names: {}, board: null, off: false };

const load = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } };
const save = () => { try { localStorage.setItem(KEY, JSON.stringify({ sid: S.sid, agent: S.agent })); } catch { /* private mode */ } };
const enc = encodeURIComponent;

async function mem(path, sid) {
  const res = await fetch('/api' + path, { headers: { 'X-Brain-Space': sid }, credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) {
    let d = null;
    try { d = await res.json(); } catch { /* not JSON */ }
    const e = new Error((d && typeof d.detail === 'string' && d.detail) || `HTTP ${res.status}`);
    e.status = res.status; e.code = res.headers.get('X-Error-Code') || '';
    throw e;
  }
  return res.json();
}

const nameOf = id => S.names[id] || (id.length > 12 ? id.slice(0, 8) : id);

export async function init(el) {
  root = el;
  const saved = load();
  const spaces = workSpaces();
  S = { sid: spaces.some(s => s.id === saved.sid) ? saved.sid : (spaces[0] || {}).id || '', agent: saved.agent || '',
    agents: [], names: {}, board: null, off: false };
  root.onclick = onClick;
  await refresh();
}

export async function refresh() {
  if (!root) return;
  // A link to a board (an agent's chip, the Roster, `/?board=`) remembers its space and agent before the section opens.
  const want = load();
  if (workSpaces().some(s => s.id === want.sid)) S.sid = want.sid;
  if (want.agent) S.agent = want.agent;
  if (!S.sid) { root.innerHTML = `<div class="wk-page">${empty(t('agentboard.no_space'))}</div>`; return; }
  root.innerHTML = `<div class="wk-page">${loading()}</div>`;
  try {
    const [list, agents] = await Promise.all([
      mem(`/v1/spaces/${enc(S.sid)}/assignments?limit=300`, S.sid),
      assist('/v1/agents', { spaceId: S.sid }).catch(() => ({ results: [] })),
    ]);
    S.names = Object.fromEntries(((agents && (agents.results || agents.agents)) || []).map(a => [a.id, a.name]));
    S.agents = M.agentsOf(list.assignments);
    // the agent a link names is shown even with no hand-off yet (an empty board), never swapped for another one
    S.agents = M.withAgent(S.agents, S.agent, S.names);
    if (!S.agents.some(a => a.id === S.agent)) S.agent = (S.agents[0] || {}).id || '';
    S.off = false;
    S.board = S.agent ? M.normalizeBoard(await mem(`/v1/spaces/${enc(S.sid)}/agents/${enc(S.agent)}/board`, S.sid)) : null;
  } catch (e) {
    if (!root.isConnected) return;
    if (M.isOff(e)) { S.off = true; S.board = null; } else {
      root.innerHTML = `<div class="wk-page">${failed(e, t('agentboard.title'))}</div>`;
      return;
    }
  }
  if (!root.isConnected) return;
  save();
  paint();
}

function cardHtml(c) {
  const meta = [t(`agentboard.mode.${c.mode}`), t(`agentboard.origin.${c.origin}`), c.depth > 1 ? t('agentboard.depth', { n: c.depth }) : '']
    .filter(Boolean).join(' · ');
  const extraHtml = [
    c.reason ? '<span class="wk-note">' + escHtml(c.reason) + '</span>' : '',
    c.excerpt ? '<span class="wk-meta">' + escHtml(c.excerpt) + '</span>' : '',
    c.restarts ? '<span class="wk-meta">' + escHtml(t('agentboard.restarted')) + '</span>' : '',
    c.proposedDone ? '<span class="sbadge" data-tone="warn">' + escHtml(t('agentboard.proposed_done')) + '</span>' : '',
  ].join('');
  return `<div class="wk-bcard" data-as="${escHtml(c.id)}">
    <span class="wk-mono wk-meta">${escHtml(c.ticket)}</span>
    <span class="wk-bcard-title">${escHtml(c.doneWhen || t('agentboard.no_goal'))}</span>
    <span class="wk-meta">${escHtml(t('agentboard.from', { who: nameOf(c.requester) }))} · ${escHtml(meta)}</span>${extraHtml}</div>`;
}

function columnHtml(c) {
  const label = t(`agentboard.col.${c.id}`);
  const cardsHtml = c.cards.map(cardHtml).join('') || '<div class="wk-empty wk-empty--small">' + escHtml(t('work.board.empty')) + '</div>';
  return `<section class="wk-col-board" aria-label="${escHtml(label)}">
    <header class="wk-col-head">${dot(c.tone)}<h3>${escHtml(label)}</h3><span class="wk-meta">${escHtml(String(c.cards.length))}</span></header>${cardsHtml}</section>`;
}

function paint() {
  let bodyHtml;
  if (S.off) bodyHtml = empty(t('agentboard.off'));
  else if (!S.agents.length) bodyHtml = empty(t('agentboard.none'));
  else {
    const pickerHtml = chips('abagent', S.agents.map(a => [a.id, nameOf(a.id), a.open]), S.agent, t('agentboard.agent'));
    const colsHtml = S.board.columns.map(columnHtml).join('');
    const link = agentPath(S.agent);
    const openHtml = link ? `<p><a class="wk-btn wk-btn--ghost" href="${escHtml(link)}" data-open-agent>${escHtml(t('agentboard.open_agent'))}: ${escHtml(nameOf(S.agent))}</a></p>` : '';
    bodyHtml = pickerHtml + openHtml + '<div class="wk-board">' + colsHtml + '</div>' + note(t('agentboard.done_note'));
  }
  root.innerHTML = `<div class="wk-page"><header class="wk-hero"><div><div class="wk-kicker">${escHtml(t('agentboard.kicker'))}</div>
    <h1 class="wk-hero-title">${escHtml(t('agentboard.title'))}</h1></div></header>${bodyHtml}</div>`;
}

function onClick(e) {
  const b = e.target.closest('[data-abagent]');
  if (b && b.dataset.abagent !== S.agent) { S.agent = b.dataset.abagent; save(); refresh(); }
}
