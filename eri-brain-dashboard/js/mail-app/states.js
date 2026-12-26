// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the states every screen shares: loading (skeleton), empty, error, offline, «coming soon».
 * Each says what happened and offers one action; none is a blank box. Pure: strings in, markup out. `h` = `{ t, href }`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

export function skeletonHtml(h, rows = 6) {
  const linesHtml = Array.from({ length: rows }, (_, i) => `<span class="ma-sk-row" data-w="${Number(i % 3)}"></span>`).join('');
  return `<div class="ma-skeleton" role="status" aria-busy="true"><span class="ma-sr">${escHtml(h.t('mail.app.loading'))}</span>${linesHtml}</div>`;
}

function actionHtml(a) {
  if (!a) return '';
  return a.href
    ? `<a class="ma-btn" href="${escHtml(a.href)}">${escHtml(a.label)}</a>`
    : `<button type="button" class="ma-btn" data-act="${escHtml(a.act)}">${escHtml(a.label)}</button>`;
}

/** `kind`: empty | error | soon | info | warn. */
export function messageHtml(h, { kind = 'info', title, body = '', action = null, second = null }) {
  const ic = kind === 'error' || kind === 'warn' ? 'warning' : kind === 'soon' ? 'auto_awesome' : 'info';
  const bodyHtml = body ? `<p>${escHtml(body)}</p>` : '';
  const firstHtml = actionHtml(action);
  const secondHtml = actionHtml(second);
  return `<div class="ma-msg ma-msg-${escHtml(kind)}"${kind === 'error' ? ' role="alert"' : ''}>${icon(ic)}<div><h2>${escHtml(title)}</h2>${bodyHtml}</div>${firstHtml}${secondHtml}</div>`;
}

/** The error of a call, by class (`kind` of the thrown error, else its HTTP status). */
export function errorKind(e) {
  if (!e) return 'generic';
  if (e.kind) return e.kind;
  const s = Number(e.status);
  if (s === 401 || s === 403) return /reauth|token/i.test(String(e.code || e.message || '')) ? 'needs_reauth' : 'forbidden';
  if (s === 404) return /disabled/i.test(String(e.code || e.message || '')) ? 'disabled' : 'not_found';
  if (e.name === 'TypeError' || s === 0) return 'offline';
  return 'generic';
}

export function errorHtml(h, kind) {
  const retry = { act: 'retry', label: h.t('mail.app.retry') };
  switch (kind) {
    case 'offline': return messageHtml(h, { kind: 'warn', title: h.t('mail.app.err.offline.title'), body: h.t('mail.app.err.offline.body'), action: retry });
    case 'needs_reauth': return messageHtml(h, { kind: 'warn', title: h.t('mail.app.err.reauth.title'), body: h.t('mail.app.err.reauth.body'), action: { href: h.href('settings', 'accounts'), label: h.t('mail.app.open_accounts') } });
    case 'disabled': return messageHtml(h, { kind: 'empty', title: h.t('mail.app.err.disabled.title'), body: h.t('mail.app.err.disabled.body'), action: { href: './', label: h.t('mail.app.open_dashboard') } });
    case 'not_found': return messageHtml(h, { kind: 'empty', title: h.t('mail.app.err.not_found.title'), body: h.t('mail.app.err.not_found.body'), action: { href: h.href('inbox'), label: h.t('mail.app.back_inbox') } });
    case 'forbidden': return messageHtml(h, { kind: 'error', title: h.t('mail.app.err.forbidden.title'), body: h.t('mail.app.err.forbidden.body') });
    default: return messageHtml(h, { kind: 'error', title: h.t('mail.app.err.generic.title'), body: h.t('mail.app.err.generic.body'), action: retry });
  }
}

/** A part the server does not provide yet: honest, with a way to the classic Posta where it exists. */
export function soonHtml(h, key, { legacy = true } = {}) {
  return messageHtml(h, { kind: 'soon', title: h.t(`mail.app.soon.${key}.title`), body: h.t(`mail.app.soon.${key}.body`),
    action: legacy ? { href: h.href('legacy'), label: h.t('mail.app.open_legacy') } : null });
}
