// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the health banner of a mailbox. The server says `status.health = { level, code }` (never free text);
 * this maps each stable code to words and draws one line per mailbox that is not healthy. It clears by itself: the server derives
 * the health from the store's own state, so the first good sync turns it back to `ok` and the line is gone on the next poll.
 * Pure builder (strings in, markup out); the mailbox name goes through `escHtml` and is masked with «hide» on.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

const MASK = '••••••';
const KNOWN = new Set(['reauth', 'login_failed', 'stale', 'gaps']);
const HOUR_S = 3600;

/** The health of an account when it is worth a line: `{ level: 'info'|'warn'|'error', code, ... }`, else null. */
export function healthOf(a) {
  const hl = a && a.health;
  if (!hl || typeof hl !== 'object') return null;
  const level = String(hl.level || '');
  if (level !== 'info' && level !== 'warn' && level !== 'error') return null;
  return { level, code: String(hl.code || ''), since: Number(hl.since) || 0, count: Number(hl.count) || 0 };
}

/** The words of one health line, by stable code. An unknown code reads as the generic «last sync failed», never as the code itself. */
export function healthText(h, a, hl, { hidden = false, now = Date.now() } = {}) {
  const name = hidden ? MASK : (a.label || '');
  const code = KNOWN.has(hl.code) ? hl.code : 'other';
  const hours = hl.since ? Math.max(1, Math.floor((now / 1000 - hl.since) / HOUR_S)) : 0;
  return h.t(`mail.app.health.${code}`, { name, hours, n: hl.count });
}

/** One banner line for an account, or '' when it is healthy. `link`: where to fix it (Accounts settings), omitted inside the card itself. */
export function healthLineHtml(h, a, opts = {}) {
  const hl = healthOf(a);
  if (!hl) return '';
  const iconHtml = icon(hl.level === 'info' ? 'info' : 'warning');
  const fixHtml = opts.link && (hl.code === 'reauth' || hl.code === 'login_failed')
    ? `<a class="ma-btn" href="${escHtml(h.href('settings', 'accounts'))}">${escHtml(h.t('mail.app.open_accounts'))}</a>` : '';
  return `<p class="ma-banner ma-health ma-health-${escHtml(hl.level)}" role="status" data-health="${escHtml(hl.code)}" data-health-account="${escHtml(a.id)}">${iconHtml}<span>${escHtml(healthText(h, a, hl, opts))}</span>${fixHtml}</p>`;
}

/** The banner block above the list: one line per mailbox of the person that is not healthy (agent mailboxes are not theirs to fix). */
export function healthBarHtml(h, accounts, opts = {}) {
  const lines = accounts.filter(a => a.owner_kind !== 'agent').map(a => healthLineHtml(h, a, { ...opts, link: true })).filter(Boolean);
  const barHtml = lines.join('');
  return lines.length ? `<div class="ma-healthbar">${barHtml}</div>` : '';
}
