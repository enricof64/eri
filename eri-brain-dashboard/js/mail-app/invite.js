// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail M9, slice 1a: the card of a calendar invitation in the reading pane. Display only: it shows what the server read from the
 * message's calendar part and answers nothing (the answer is a person-approved action of the next slice). Pure builders, no DOM.
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { failText } from './invite-answer.js';

/** Does this message carry a calendar part? (the server names an inline one `invite.ics`) */
export function hasInvite(m) {
  return (m.attachments || []).some(a => /^(text\/calendar|application\/ics)$/i.test(a.mime || '') || /\.ics$/i.test(a.name || ''));
}

const HAS_ZONE = /(Z|[+-]\d{2}:\d{2})$/;

/** `when`: the start (and end) as text in the person's zone. A time with no usable zone is shown as written, and says so. */
export function whenText(inv, lang, tz) {
  const opt = { timeZone: tz || undefined };
  if (inv.all_day) {
    const f = new Intl.DateTimeFormat(lang, { ...opt, dateStyle: 'full', timeZone: 'UTC' });
    return { text: f.format(new Date(inv.start + 'T00:00:00Z')), exact: true };
  }
  if (!HAS_ZONE.test(inv.start)) return { text: inv.start.replace('T', ' ').slice(0, 16), exact: false };
  const day = new Intl.DateTimeFormat(lang, { ...opt, dateStyle: 'full' });
  const hm = new Intl.DateTimeFormat(lang, { ...opt, timeStyle: 'short' });
  const s = new Date(inv.start);
  const e = inv.end && HAS_ZONE.test(inv.end) ? new Date(inv.end) : null;
  const same = e && day.format(s) === day.format(e);
  const text = `${day.format(s)}, ${hm.format(s)}${e ? (same ? ` – ${hm.format(e)}` : ` – ${day.format(e)}, ${hm.format(e)}`) : ''}`;
  return { text, exact: true };
}

const ME = { ACCEPTED: 'accepted', DECLINED: 'declined', TENTATIVE: 'tentative', 'NEEDS-ACTION': 'needs_action', DELEGATED: 'needs_action' };

export function inviteHtml(h, inv, ctx = {}) {
  if (!inv) return '';
  const when = whenText(inv, ctx.lang || 'en', ctx.tz);
  const cancelled = inv.cancelled === true;
  const note = [];
  if (cancelled) note.push(h.t('mail.app.invite.cancelled'));
  if (!when.exact) note.push(h.t(inv.tz_unknown ? 'mail.app.invite.tz_unknown' : 'mail.app.invite.floating', { tz: inv.tz || '' }));
  if (inv.recurring) note.push(h.t('mail.app.invite.recurring'));
  const org = inv.organizer ? (inv.organizer.name ? `${inv.organizer.name} <${inv.organizer.addr}>` : inv.organizer.addr) : '';
  const rows = [
    [h.t('mail.app.invite.when'), when.text],
    inv.place ? [h.t('mail.app.invite.where'), inv.place] : null,
    org ? [h.t('mail.app.invite.organizer'), org] : null,
    (inv.attendees || []).length ? [h.t('mail.app.invite.invited'), h.t('mail.app.invite.invited_n', { count: inv.attendees.length })] : null,
    inv.me && ME[inv.me] ? [h.t('mail.app.invite.you'), h.t(`mail.app.invite.you_${ME[inv.me]}`)] : null,
  ].filter(Boolean);
  const dlHtml = rows.map(([k, v]) => `<dt>${escHtml(k)}</dt><dd>${escHtml(v)}</dd>`).join('');
  const notesHtml = note.map(n => `<p class="ma-muted">${escHtml(n)}</p>`).join('');
  const answerHtml = ctx.answerOn ? answerBlockHtml(h, inv, ctx) : `<p class="ma-muted">${escHtml(h.t('mail.app.invite.answer_soon'))}</p>`;
  return `<section class="ma-invite${cancelled ? ' ma-invite-off' : ''}" aria-label="${escHtml(h.t('mail.app.invite.title'))}">` +
    `<div class="ma-invite-head">${icon('event')}<div><span class="ma-muted">${escHtml(h.t('mail.app.invite.title'))}</span><h3>${escHtml(inv.title || h.t('mail.app.invite.untitled'))}</h3></div></div>` +
    `<dl class="ma-invite-dl">${dlHtml}</dl>${notesHtml}${answerHtml}</section>`;
}

const RESP = ['accept', 'tentative', 'decline'];

/** The answer controls (M9 1b). Only a plain request can be answered; the draft is read by the person before anything is sent. */
export function answerBlockHtml(h, inv, ctx) {
  const midHtml = escHtml(ctx.mid || '');
  const a = ctx.answer;
  if (inv.cancelled || (inv.method && inv.method !== 'REQUEST')) return '';
  if (!a || a.phase === 'error') {
    const errHtml = a && a.phase === 'error' ? `<p class="ma-banner" role="alert">${icon('warning')}<span>${escHtml(failText(h, a.error))}</span></p>` : '';
    const btnsHtml = RESP.map(r => `<button type="button" class="ma-btn" data-inv="answer" data-resp="${escHtml(r)}" data-mid="${midHtml}">${escHtml(h.t(`mail.app.invite.do_${r}`))}</button>`).join('');
    return `${errHtml}<div class="ma-invite-answer" role="group" aria-label="${escHtml(h.t('mail.app.invite.answer_label'))}">${btnsHtml}</div>`;
  }
  if (a.phase === 'making') return `<p class="ma-muted" role="status">${escHtml(h.t('mail.app.invite.making'))}</p>`;
  const c = a.card || {};
  const to = (c.to || []).join(', ');
  if (a.phase === 'review' || a.phase === 'sending') {
    const busyHtml = a.phase === 'sending' ? ' aria-disabled="true"' : '';
    return `<div class="ma-invite-review" role="group" aria-label="${escHtml(h.t('mail.app.invite.review'))}">` +
      `<p><b>${escHtml(h.t(`mail.app.invite.do_${a.response}`))}</b></p>` +
      `<p class="ma-muted">${escHtml(h.t('mail.app.invite.review_to', { to }))}</p>` +
      `<p class="ma-muted">${escHtml(c.subject || '')}</p>` +
      `<p><button type="button" class="ma-btn ma-primary" data-inv="send" data-mid="${midHtml}"${busyHtml}>${escHtml(h.t('mail.app.invite.send'))}</button> ` +
      `<button type="button" class="ma-btn" data-inv="cancel" data-mid="${midHtml}"${busyHtml}>${escHtml(h.t('mail.app.invite.cancel'))}</button></p></div>`;
  }
  return `<p role="status">${escHtml(h.t('mail.app.invite.sent', { to }))} ` +
    `<button type="button" class="ma-btn" data-inv="undo" data-mid="${midHtml}">${escHtml(h.t('mail.app.invite.undo'))}</button> ` +
    `<button type="button" class="ma-btn" data-inv="dismiss" data-mid="${midHtml}">${escHtml(h.t('mail.app.invite.done'))}</button></p>`;
}
