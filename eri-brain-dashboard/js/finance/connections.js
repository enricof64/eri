// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), «Bank connections»: the state of each bank feed and its accounts, and the three things a person can do
 * about it (sync now, renew the consent, remove the connection). Pure markup; the flow (cards, polling) lives in `data-tab.js`.
 *
 * The server sends CODES (an error class, a pause, a reason a sync cannot run); the words are the catalog's, so Italian and English
 * read the same facts. An unknown code falls back to the server's own English sentence, never to an empty line.
 * Account numbers never reach this page: only the masked tail the server already holds.
 */
import { escHtml } from './esc.js';

const DIS = ' disabled aria-disabled="true"';
const PROVIDERS = { enable_banking: 'Enable Banking', powens: 'Powens' };

/** A date and time in the person's language; `-` when it is missing or unreadable. */
export function whenText(iso, h) {
  if (!iso) return '-';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '-';
  try { return new Intl.DateTimeFormat(h.loc, { dateStyle: 'medium', timeStyle: 'short' }).format(d); } catch { return '-'; }
}

const word = (h, group, code, fallback) => (code && h.has(`finance.conn.${group}.${code}`)) ? h.t(`finance.conn.${group}.${code}`) : (fallback || h.t(`finance.conn.${group}.other`));
const day = (iso, h) => h.day(String(iso || '').slice(0, 10), 'medium');

/** The consent line: valid, ending soon (a warning), over (a clear «expired»), or unknown. */
function consentLine(c, h) {
  const k = c.consent || {};
  const vars = { date: day(k.expires_at, h), days: Math.max(0, Number(k.days_left) || 0) };
  if (k.state === 'expired') return { cls: 'fx-warn', text: h.t('finance.conn.consent.expired', vars), flag: 'expired' };
  if (k.state === 'expiring') return { cls: 'fx-warn', text: h.t('finance.conn.consent.expiring', vars), flag: 'expiring' };
  if (k.state === 'ok') return { cls: 'fx-muted', text: h.t('finance.conn.consent.ok', vars), flag: 'ok' };
  return { cls: 'fx-muted', text: h.t('finance.conn.consent.unknown'), flag: 'unknown' };
}

function accountRow(a, h) {
  const last = a.last_data_at ? h.t('finance.conn.acct.last', { date: day(a.last_data_at, h) }) : h.t('finance.conn.acct.none');
  const behind = a.stale && a.days_behind ? ` · ${h.t('finance.conn.acct.behind', { days: a.days_behind })}` : '';
  const calls = a.budget ? ` · ${h.t('finance.conn.acct.calls', { used: a.budget.used_today, allowed: a.budget.allowed_today })}` : '';
  const mask = a.mask ? ' <span class="fx-muted">' + escHtml(a.mask) + '</span>' : '';
  const cls = a.stale ? 'fx-warn' : 'fx-muted';
  return '<div class="fx-row"><div class="fx-l"><span>' + escHtml(a.name) + mask + '</span>' +
    '<span class="' + cls + '">' + escHtml(last + behind + calls) + '</span></div></div>';
}

function card(c, d, h, writes, busy) {
  const consent = consentLine(c, h);
  const bank = c.bank || c.institution_id || '-';
  const prov = PROVIDERS[c.provider] || c.provider;
  const out = [`<section class="fx-card" data-fx-conn="${escHtml(c.ref)}"><div class="fx-grp"><h2>${escHtml(bank)}</h2><span class="fx-muted">${escHtml(prov)}</span></div>`];
  out.push('<p class="' + consent.cls + '" data-fx-consent="' + consent.flag + '">' + escHtml(consent.text) + '</p>');
  out.push('<p class="' + (c.stale ? 'fx-warn' : 'fx-muted') + '" data-fx-stale="' + (c.stale ? 'yes' : 'no') + '">' +
    escHtml(c.stale ? h.t('finance.conn.stale', { days: d.stale_days }) : h.t('finance.conn.fresh')) + '</p>');
  out.push(`<p class="fx-muted">${escHtml(h.t('finance.conn.last_ok', { when: c.last_ok_at ? whenText(c.last_ok_at, h) : h.t('finance.conn.never') }))}<br>` +
    `${escHtml(c.next_run_at ? h.t('finance.conn.next', { when: whenText(c.next_run_at, h) }) : h.t('finance.conn.next_none'))}<br>` +
    `${escHtml(c.budget ? h.t('finance.conn.calls', { used: c.budget.used_today, allowed: c.budget.allowed_today, left: c.budget.remaining }) : h.t('finance.conn.calls_unknown'))}</p>`);
  if (c.paused) {
    const why = word(h, 'pause', c.paused.code, c.paused.message);
    out.push(`<p class="fx-warn" data-fx-paused="${escHtml(c.paused.code)}">${escHtml(c.paused.until ? h.t('finance.conn.paused_until', { why, when: c.paused.until }) : h.t('finance.conn.paused', { why }))}</p>`);
  }
  if (c.last_error && c.last_error.code && c.last_error.code !== 'consent_expired') {
    out.push(`<p class="fx-hint" role="note">${escHtml(h.t('finance.conn.err_line', { why: word(h, 'err', c.last_error.code, c.last_error.message) }))}</p>`);
  }
  if (c.sync && !c.sync.can && !c.paused) {
    out.push('<p class="fx-hint" role="note" data-fx-cannot="' + escHtml(c.sync.code) + '">' + escHtml(word(h, 'why', c.sync.code, c.sync.message)) +
      (c.sync.next_allowed ? ' ' + escHtml(c.sync.next_allowed) : '') + '</p>');
  }
  out.push((c.accounts || []).map(a => accountRow(a, h)).join(''));
  if (writes) {
    const can = !!(c.sync && c.sync.can);
    const renewable = c.consent && (c.consent.state === 'expiring' || c.consent.state === 'expired');
    const first = (c.accounts || [])[0];
    out.push('<div class="fx-actions">' +
      (first ? `<button type="button" class="fx-btn" data-fx-conn-sync="${escHtml(first.id)}"${can && !busy ? '' : DIS}>${escHtml(h.t('finance.conn.sync'))}</button>` : '') +
      (renewable && c.country ? `<button type="button" class="fx-btn" data-fx-conn-renew="${escHtml(c.ref)}"${busy ? DIS : ''}>${escHtml(h.t('finance.conn.renew'))}</button>` : '') +
      `<button type="button" class="fx-btn" data-fx-conn-remove="${escHtml(c.ref)}"${busy ? DIS : ''}>${escHtml(h.t('finance.conn.remove'))}</button></div>`);
    if (renewable) out.push(`<p class="fx-muted">${escHtml(c.country ? h.t('finance.conn.renew_note') : h.t('finance.conn.renew_manual'))}</p>`);
  }
  out.push('</section>');
  return out.join('');
}

/** `d` = the answer of `native/connections` (or null when it could not be read); `writes` = the server lets the page ask for a card. */
export function renderConnections(d, h, { writes = false, busy = false } = {}) {
  if (!d) return '';
  const list = d.connections || [];
  const allHtml = list.some(c => c.sync && c.sync.can) && !busy ? '' : DIS;
  const head = `<section class="fx-card"><div class="fx-grp"><h2>${escHtml(h.t('finance.conn.title'))}</h2></div>` +
    `<p class="fx-muted">${escHtml(h.t('finance.conn.body'))}</p><p class="fx-muted">${escHtml(h.t('finance.conn.note', { days: d.stale_days }))}</p>` +
    (list.length && writes ? `<button type="button" class="fx-btn" data-fx-conn-sync-all${allHtml}>${escHtml(h.t('finance.conn.sync_all'))}</button>` : '') +
    (list.length ? '' : `<p class="fx-hint">${escHtml(h.t('finance.conn.none'))}</p>`) +
    (d.without_feed ? `<p class="fx-muted">${escHtml(h.t('finance.conn.without_feed', { n: d.without_feed }))}</p>` : '') + '</section>';
  return head + list.map(c => card(c, d, h, writes, busy)).join('');
}
