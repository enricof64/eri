// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Agent Studio, «Board» entry (SPEC §428): the door to the «Lavagna agente» section (js/tabs/lavagna-agente.js),
 * the board of hand-offs between agents (To do / In progress / In review / Blocked / Done). The tab exists only when
 * the catalogue says `autonomy.handoff_record`; with the flag off the Studio is exactly as before. «Done» on the
 * board means a person closed the ticket, and nothing on the board closes anything: it is read only.
 *
 * Mounted through js/chat/studio-panels.js (`registerPanel`). The board belongs to a work space, so without one the
 * entry says so instead of opening an empty page.
 */
import { t } from '../i18n.js';
import { escHtml } from '../ui.js';
import { workSpaces } from '../space-state.js';
import { boardOn, BOARD_TAB } from '../tabs/lavagna-agente-model.js';

const S = { on: false };

async function setCaps(caps) { S.on = boardOn(caps); }
const visible = () => S.on;

function html() {
  const has = workSpaces().length > 0;
  return `<p class="chat-auto-dim st-lead">${escHtml(t('tab.chat.board.lead'))}</p>
    <ul class="st-notes-journal">${['todo', 'in_progress', 'in_review', 'blocked', 'done'].map(c => `<li>${escHtml(t(`agentboard.col.${c}`))}</li>`).join('')}</ul>
    <p class="chat-auto-dim">${escHtml(t('agentboard.done_note'))}</p>
    ${has ? `<div class="st-row"><button type="button" class="btn btn--primary" data-bd="open">${escHtml(t('tab.chat.board.open'))}</button></div>`
      : `<p class="chat-auto-empty">${escHtml(t('agentboard.no_space'))}</p>`}`;
}

function onClick(e) {
  if (!(e.target.closest && e.target.closest('[data-bd="open"]'))) return false;
  // the dashboard reads the section to open from here at start-up (the chat page is a separate page)
  try { localStorage.setItem('sb-tab', BOARD_TAB); } catch { /* private mode: the dashboard opens on its landing */ }
  location.assign('/');
  return true;
}

export const panel = { id: 'board', labelKey: 'tab.chat.board.tab', visible, setCaps, html, onClick };
