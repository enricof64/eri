// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the reading pane. Pure builders. Message text is DATA: it only goes through `escHtml`.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { dateLabel, senderLabel } from '../mail/model.js';

export function emptyReadingHtml(h) {
  return `<div class="ma-read-empty">${icon('mail')}<p>${escHtml(h.t('mail.app.read.none'))}</p></div>`;
}

function messageHtml(h, m, open, ctx) {
  const from = ctx.hidden ? '••••••' : (senderLabel(m) || h.t('mail.app.no_sender'));
  const headHtml = `<button type="button" class="ma-mhead" data-expand="${escHtml(m.id)}" aria-expanded="${String(open)}"><span class="ma-mfrom">${escHtml(from)}</span><time>${escHtml(dateLabel(m.date, ctx.now, ctx.lang))}</time>${open ? '' : `<span class="ma-msnip">${escHtml(ctx.hidden ? '' : (m.snippet || ''))}</span>`}</button>`;
  const bodyHtml = open ? `<div class="ma-mbody"><pre class="ma-text">${escHtml(ctx.hidden ? '' : (m.text || ''))}</pre></div>` : '';
  return `<article class="ma-msg-item${open ? ' ma-open' : ''}" data-mid="${escHtml(m.id)}">${headHtml}${bodyHtml}</article>`;
}

export function readingHtml(h, thread, ctx) {
  const msgs = thread.messages || [];
  const last = msgs.length - 1;
  const msgsHtml = msgs.map((m, i) => messageHtml(h, m, i === last || ctx.open.has(m.id), ctx)).join('');
  const subject = ctx.hidden ? '••••••' : (thread.subject || h.t('mail.app.no_subject'));
  return `<div class="ma-read-head"><button type="button" class="ma-icon-btn ma-back" data-act="back" aria-label="${escHtml(h.t('mail.app.back'))}">${icon('arrow_back')}</button><h2 id="ma-read-title">${escHtml(subject)}</h2></div>` +
    `<div class="ma-thread">${msgsHtml}</div>`;
}
