// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client) keyboard. Pure: `keyAction(ev, seq, enabled)` → `{ action, seq }`. Single-key shortcuts have an
 * OFF switch (`enabled`, WCAG 2.1.4) and are never active while typing in a field or with a modifier. Ctrl/Cmd+K is the
 * palette and is always on. Every key of the old Posta page is kept (j k Enter o Esc u / g i ? e # ! s I); `g r` or `R` is «Sync now».
 */
import { typing } from '../mail/shortcuts.js';

/** The sheet (`?`): three columns, i18n suffix `mail.app.keys.<action>`. */
export const KEY_SHEET = [
  { group: 'move', rows: [['j / k', 'next_prev'], ['Enter / o', 'open'], ['Esc', 'back'], ['u', 'list'], ['g i', 'go_inbox'], ['g n', 'go_new'], ['g a', 'go_agents'], ['x', 'select']] },
  { group: 'act', rows: [['e', 'archive'], ['#', 'trash'], ['!', 'spam'], ['s', 'star'], ['I', 'read'], ['h', 'snooze'], ['z', 'undo'], ['v', 'move_to'], ['l', 'label'], ['g r / R', 'sync']] },
  { group: 'write', rows: [['r', 'reply'], ['a', 'reply_all'], ['f', 'forward'], ['c', 'compose'], ['/', 'search'], ['Ctrl/Cmd K', 'palette'], ['?', 'help']] },
];

const SINGLE = { j: 'next', k: 'prev', Enter: 'open', o: 'open', Escape: 'back', u: 'list', '/': 'search', '?': 'help', x: 'select',
  e: 'archive', '#': 'trash', '!': 'spam', s: 'star', I: 'read', h: 'snooze', z: 'undo', v: 'move_to', l: 'label',
  R: 'sync', r: 'reply', a: 'reply_all', f: 'forward', c: 'compose' };
const AFTER_G = { i: 'go_inbox', n: 'go_new', a: 'go_agents', r: 'sync' };

export function keyAction(ev, seq = '', enabled = true) {
  if (!ev) return { action: null, seq: '' };
  if ((ev.ctrlKey || ev.metaKey) && String(ev.key).toLowerCase() === 'k') return { action: 'palette', seq: '' };   // also from a field, like every palette
  if (typing(ev.target)) return { action: null, seq: '' };
  if (ev.ctrlKey || ev.metaKey || ev.altKey) return { action: null, seq: '' };
  if (ev.key === 'Escape') return { action: 'back', seq: '' };      // Esc closes things: always on
  if (!enabled) return { action: null, seq: '' };
  if (seq === 'g') return { action: AFTER_G[ev.key] || null, seq: '' };
  if (ev.key === 'g') return { action: null, seq: 'g' };
  return { action: SINGLE[ev.key] || null, seq: '' };
}

/** Actions that change mail (blocked with a reason when the account is read-only). */
export const WRITE_ACTIONS = ['archive', 'trash', 'spam', 'move', 'star', 'read', 'snooze'];
