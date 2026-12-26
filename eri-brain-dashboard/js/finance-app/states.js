// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the states every screen shares: loading (skeleton), empty, error, "not available yet".
 * Each one says what happened and offers one action; none is a blank box. Pure: strings in, markup out.
 * `h` is the helper object of the page (`t`, `esc`, `href`).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';

/** A skeleton of `rows` lines (the shimmer is CSS and stops under prefers-reduced-motion). Announced as busy to assistive tech. */
export function skeletonHtml(h, { rows = 4, tall = false } = {}) {
  const linesHtml = Array.from({ length: rows }, (_, i) => `<span class="fa-sk-line" data-w="${Number(i % 3)}"></span>`).join('');
  return `<div class="fa-skeleton${tall ? ' fa-sk-tall' : ''}" role="status" aria-busy="true"><span class="fa-sr">${escHtml(h.t('finance.app.loading'))}</span>${linesHtml}</div>`;
}

function actionHtml(a) {
  if (!a) return '';
  return a.href
    ? `<a class="fa-btn" href="${escHtml(a.href)}">${escHtml(a.label)}</a>`
    : `<button type="button" class="fa-btn" data-act="${escHtml(a.act)}">${escHtml(a.label)}</button>`;
}

/** A framed message: `kind` is `empty` | `error` | `soon` | `info`, which only changes the icon and the role. */
export function messageHtml(h, { kind = 'info', title, body = '', action = null, second = null }) {
  const ic = kind === 'error' ? 'warning' : kind === 'soon' ? 'auto_awesome' : 'info';
  const bodyHtml = body ? `<p>${escHtml(body)}</p>` : '';
  const firstHtml = actionHtml(action);
  const secondHtml = actionHtml(second);
  return `<div class="fa-msg fa-msg-${escHtml(kind)}"${kind === 'error' ? ' role="alert"' : ''}>${icon(ic)}` +
    `<div><h2>${escHtml(title)}</h2>${bodyHtml}</div>${firstHtml}${secondHtml}</div>`;
}

/** The error of a contract call, by its class (`classifyError` of finance/contract.js), with the right action. */
export function errorHtml(h, kind) {
  const retry = { act: 'retry', label: h.t('finance.app.retry') };
  switch (kind) {
    case 'disabled': return messageHtml(h, { kind: 'empty', title: h.t('finance.app.err.disabled.title'), body: h.t('finance.app.err.disabled.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
    case 'not_linked': return messageHtml(h, { kind: 'empty', title: h.t('finance.app.err.not_linked.title'), body: h.t('finance.app.err.not_linked.body'), action: { href: './', label: h.t('finance.app.open_settings') } });
    case 'no_bank': return messageHtml(h, { kind: 'empty', title: h.t('finance.app.err.no_bank.title'), body: h.t('finance.app.err.no_bank.body'), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
    case 'unavailable': return messageHtml(h, { kind: 'soon', title: h.t('finance.app.err.unavailable.title'), body: h.t('finance.app.err.unavailable.body') });
    case 'not_found': return messageHtml(h, { kind: 'empty', title: h.t('finance.app.err.not_found.title'), body: h.t('finance.app.err.not_found.body'), action: { href: h.href('accounts'), label: h.t('finance.app.back_accounts') } });
    default: return messageHtml(h, { kind: 'error', title: h.t('finance.app.err.generic.title'), body: h.t(kind === 'timeout' || kind === 'provider' ? 'finance.app.err.provider.body' : 'finance.app.err.generic.body'), action: retry });
  }
}

/** A part of a screen the server does not provide yet (forecast, insights…): honest, never a zero or an empty chart. */
export function soonHtml(h, key) {
  return messageHtml(h, { kind: 'soon', title: h.t(`finance.app.soon.${key}.title`), body: h.t(`finance.app.soon.${key}.body`), action: { href: h.href('legacy'), label: h.t('finance.app.open_legacy') } });
}
