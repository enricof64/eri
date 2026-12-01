// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Hand-off chip on Work ticket rows (SPEC §434). Shown only when the server says the hand-off record is on
 * (`autonomy.handoff_record`); with it off nothing is read and every row is exactly as before. A space whose record
 * cannot be read simply has no chips: a chip never makes a list fail.
 */
import { t } from '../i18n.js';
import { escHtml } from '../ui.js';
import { assist } from '../chat/client.js';
import * as C from './handoff-chip-model.js';

let flag = null;   // one answer per page load
async function enabled() {
  if (flag === null) {
    flag = assist('/v1/agents/tools').then(d => C.chipsOn(d && d.autonomy)).catch(() => false);
  }
  return flag;
}

async function mem(path, sid) {
  const res = await fetch('/api' + path, { headers: { 'X-Brain-Space': sid }, credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

/** sid → `{ byTicket, names }`, for the spaces listed; `{}` when the feature is off or unreadable. */
export async function loadChips(sids) {
  if (!sids || !sids.length || !(await enabled())) return {};
  const got = await Promise.all(sids.map(async sid => {
    try {
      const [list, agents] = await Promise.all([
        mem(`/v1/spaces/${encodeURIComponent(sid)}/assignments?limit=300`, sid),
        assist('/v1/agents', { spaceId: sid }).catch(() => ({ results: [] })),
      ]);
      const names = Object.fromEntries(((agents && (agents.results || agents.agents)) || []).map(a => [a.id, a.name]));
      return [sid, { byTicket: C.indexByTicket(list.assignments), names }];
    } catch { return [sid, null]; }
  }));
  return Object.fromEntries(got.filter(([, v]) => v));
}

/** The chip of a ticket, or '' (no record, feature off, space unreadable). A span, not a button: it sits in a row button. */
export function chipHtml(chips, sid, ticketId) {
  const sp = chips && chips[sid];
  const chip = sp && C.chipOf(sp.byTicket[ticketId], sp.names);
  if (!chip) return '';
  const agent = chip.name || t('work.handoff.agent_unknown');
  const status = t(`work.handoff.status.${chip.status}`);
  return `<span class="sbadge wk-agent-chip" role="link" tabindex="0" data-board-agent="${escHtml(chip.agent)}" data-board-sid="${escHtml(sid)}"
    data-tone="${escHtml(C.TONES[chip.status])}" title="${escHtml(t('work.handoff.chip_label', { agent, status }))}"
    aria-label="${escHtml(t('work.handoff.chip_label', { agent, status }))}">${escHtml(t('work.handoff.chip', { agent, status }))}</span>`;
}

/** A click, or Enter/Space, on a chip → `{sid, agent}`; else null. */
export function chipTarget(e) {
  if (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') return null;
  const b = e.target && e.target.closest && e.target.closest('[data-board-agent]');
  const k = b && C.boardKey(b.dataset.boardSid, b.dataset.boardAgent);
  return k || null;
}

/** Open that agent's board (the section reads the remembered space and agent). */
export async function openBoard(k) {
  try { localStorage.setItem('sb-agent-board', JSON.stringify(k)); } catch { /* private mode: the board opens on its first agent */ }
  const { showTab } = await import('../app.js');
  return showTab(C.BOARD_TAB);
}
