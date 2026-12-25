// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), «Sync now»: which accounts a click refreshes, what each answer means (done, failed, sign in
 * again), the «Updated 3 min ago» words, the touch pull-to-refresh thresholds and the one-line search-index banner.
 * Pure: values in, values or markup out. The click itself is the controller's (it calls `source.sync`).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

const SYNCED = new Set(['index', 'full']);       // a `live` mailbox has no copy to refresh: it is read from the provider every time
export const PULL_AT = 60;                       // px of (damped) pull that arms the refresh

const isMine = a => a.owner_kind !== 'agent' && a.kind !== 'file';

/** The accounts the list shows: the selected one, or every account of the person under «All accounts». */
export const syncTargets = (accounts, account = '') => accounts.filter(a => isMine(a) && (!account || a.id === account));

/** Of those, the ones that hold a copy and so have something to ask the provider for. */
export const syncIds = targets => targets.filter(a => SYNCED.has(a.mode)).map(a => a.id);

/** The account needs the person to sign in again (the list says it, or the last sync did). */
export function needsReauth(a) {
  const hl = a && a.health;
  return !!a && (a.state === 'needs_reauth' || a.state === 'reauth' || !!(hl && (hl.code === 'reauth' || hl.code === 'login_failed')));
}

/** One answer of `POST …/sync` (or a thrown error) → `ok | reauth | error`. Never free text from the server. */
export function outcomeOf(status, err) {
  if (err) return Number(err.status) === 409 || err.kind === 'needs_reauth' || /reauth/i.test(String(err.code || '')) ? 'reauth' : 'error';
  const code = String((status && status.error) || '');
  if (code === 'mail.needs_reauth' || code === 'mail.login_failed') return 'reauth';
  return (code || (status && status.state === 'error')) ? 'error' : 'ok';
}

/** The worst outcome of several accounts: reauth, then error, else ok. */
export const worst = outcomes => (outcomes.includes('reauth') ? 'reauth' : outcomes.includes('error') ? 'error' : 'ok');

/** The oldest last-sync (seconds) among accounts that keep a copy: «updated» is only as fresh as the stalest one. */
export function lastSyncOf(targets) {
  const ts = targets.filter(a => SYNCED.has(a.mode)).map(a => Number(a.lastSync) || 0);
  if (!ts.length || ts.some(x => !x)) return null;
  return Math.min(...ts);
}

/** «just now» / «N min ago» / «N h ago» / «N days ago», through the catalog (plural forms by `count`). */
export function agoText(h, secs) {
  const s = Math.max(0, Math.floor(secs));
  if (s < 45) return h.t('mail.app.sync.just_now');
  if (s < 3600) return h.t('mail.app.sync.ago_minutes', { count: Math.max(1, Math.round(s / 60)) });
  if (s < 86400) return h.t('mail.app.sync.ago_hours', { count: Math.floor(s / 3600) });
  return h.t('mail.app.sync.ago_days', { count: Math.floor(s / 86400) });
}

/** The words next to the button. `st`: `{ running, result: null|'ok'|'error'|'reauth', last: seconds|null, now: ms }`. */
export function syncStatusHtml(h, { running = false, result = null, last = null, now = Date.now() } = {}) {
  if (running) return { state: 'running', html: escHtml(h.t('mail.app.sync.running')) };
  if (result === 'reauth') return { state: 'reauth', html: `${escHtml(h.t('mail.app.sync.reauth_status'))} <a class="ma-link" href="${escHtml(h.href('settings', 'accounts'))}">${escHtml(h.t('mail.app.open_accounts'))}</a>` };
  if (result === 'error') return { state: 'error', html: escHtml(h.t('mail.app.sync.failed')) };
  if (last) return { state: 'ok', html: escHtml(h.t('mail.app.sync.updated', { when: agoText(h, now / 1000 - last) })) };
  return { state: 'idle', html: '' };
}

/** The label and the status of the list header: an icon+text button (never icon alone), disabled while it runs. */
export function syncBarHtml(h, st) {
  const v = syncStatusHtml(h, st);
  const busy = !!st.running;
  return `<div class="ma-syncbar" role="group" aria-label="${escHtml(h.t('mail.app.sync.group'))}">` +
    `<button type="button" class="ma-btn ma-syncbtn${busy ? ' ma-syncing' : ''}" data-act="sync" aria-disabled="${String(busy)}" aria-keyshortcuts="G R" title="${escHtml(h.t('mail.app.sync.now_title'))}">${icon('sync')}<span>${escHtml(h.t('mail.app.sync.now'))}</span></button>` +
    `<span class="ma-synctext" id="ma-synctext" role="status" aria-live="polite" data-state="${escHtml(v.state)}">${String(v.html)}</span></div>`;
}

/** Search-index progress over the accounts that are rebuilding it: `{ done, total }` or null when nothing is. */
export function indexProgress(targets) {
  let done = 0, total = 0;
  for (const a of targets) {
    const ix = a && a.index;
    if (ix && ix.state === 'rebuilding' && Number(ix.total) > 0) { done += Math.min(Number(ix.done) || 0, Number(ix.total)); total += Number(ix.total); }
  }
  return total > 0 ? { done, total } : null;
}

/** The one-line banner, empty once the index is complete. */
export function indexBannerHtml(h, targets, lang = 'en') {
  const p = indexProgress(targets);
  if (!p) return '';
  const nf = n => { try { return n.toLocaleString(lang); } catch { return String(n); } };
  return `<p class="ma-banner ma-banner-info ma-indexbar" role="status">${icon('search')}<span>${escHtml(h.t('mail.app.sync.index_progress', { done: nf(p.done), total: nf(p.total) }))}</span></p>`;
}

/** Pull-to-refresh: the damped distance for a finger travel, and what releasing now would do. */
export const pullDistance = dy => Math.max(0, Math.min(PULL_AT * 1.6, dy * 0.5));
export const pullState = dist => (dist >= PULL_AT ? 'release' : dist > 8 ? 'pull' : 'none');
