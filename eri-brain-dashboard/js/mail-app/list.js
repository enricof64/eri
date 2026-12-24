// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the list: account chips, smart-view strip, thread rows with hover actions, the bulk bar.
 * Pure builders (strings in, markup out). Every piece of mail text goes through `escHtml`; with «hide» on, the sender and
 * the subject are replaced by a mask BEFORE they reach the markup (the blur is only the look).
 */
import { escHtml } from '../finance/esc.js';
import { icon } from '../icons.js';
import { SMART, letterOf, viewAvailable } from './model.js';
import { dateLabel, senderLabel, sizeLabel } from '../mail/model.js';
import { cleanText } from '../mail/safe-text.js';

const MASK = '••••••';

/** The coloured letter of an account: letter AND colour, never colour alone. */
export function chipHtml(h, a, { small = false } = {}) {
  return `<span class="ma-chip ma-c${Number(a ? a.color : 0)}${small ? ' ma-chip-s' : ''}" title="${escHtml(a ? a.label : '')}" aria-hidden="true">${escHtml(letterOf(a))}</span>`;
}

export function accountBarHtml(h, accounts, current) {
  const allHtml = `<button type="button" class="ma-pill" data-account="" aria-pressed="${current === ''}">${escHtml(h.t('mail.app.all_accounts'))}</button>`;
  const eachHtml = accounts.filter(a => a.owner_kind !== 'agent').map(a => {
    const chipSmallHtml = chipHtml(h, a, { small: true });
    return `<button type="button" class="ma-pill" data-account="${escHtml(a.id)}" aria-pressed="${current === a.id}">${chipSmallHtml}<span>${escHtml(a.label)}</span>${a.kind === 'file' ? `<span class="ma-tag ma-tag-file">${escHtml(h.t('mail.app.file_tag'))}</span>` : ''}${a.unread ? `<b class="ma-count">${Number(a.unread)}</b>` : ''}</button>`;
  }).join('');
  return `<div class="ma-accountbar" role="group" aria-label="${escHtml(h.t('mail.app.accounts'))}">${allHtml}${eachHtml}</div>`;
}

export function viewStripHtml(h, view, accounts) {
  const tabsHtml = SMART.map(v => {
    const ok = viewAvailable(v.id, accounts);
    return `<button type="button" class="ma-tab" data-view="${escHtml(v.id)}" aria-pressed="${view === v.id}"${ok ? '' : ` aria-disabled="true" title="${escHtml(h.t('mail.app.view_needs_index'))}"`}>${escHtml(h.t(`mail.app.view.${v.id}`))}</button>`;
  }).join('');
  return `<div class="ma-viewstrip" role="group" aria-label="${escHtml(h.t('mail.app.views'))}">${tabsHtml}</div>`;
}

function actionBtn(h, act, ic, labelKey, why) {
  const label = h.t(labelKey);
  return `<button type="button" class="ma-act" data-row-act="${escHtml(act)}" aria-label="${escHtml(label)}" title="${escHtml(why ? h.t(`mail.app.off.${why}`) : label)}"${why ? ' aria-disabled="true"' : ''}>${icon(ic)}</button>`;
}

export function rowHtml(h, r, { account, active, open, selected, hidden, why, lang, now }) {
  const from = hidden ? MASK : (senderLabel(r) || h.t('mail.app.no_sender'));
  const subject = hidden ? MASK : (cleanText(r.subject) || h.t('mail.app.no_subject'));
  const snippet = hidden ? '' : (r.snippet || '');
  const lbl = r.triage && r.triage.label && !['unknown', 'people'].includes(r.triage.label) ? r.triage.label : '';
  const triage = lbl ? `<span class="ma-tag">${escHtml(h.t(`mail.app.triage.${lbl}`))}</span>` : '';
  const star = `<button type="button" class="ma-star" data-row-act="star" aria-pressed="${String(!!r.starred)}" aria-label="${escHtml(h.t('mail.app.act.star'))}"${why ? ' aria-disabled="true"' : ''}>${r.starred ? '★' : '☆'}</button>`;
  const hoverHtml = [['archive', 'folder', 'mail.app.act.archive', why], ['trash', 'delete', 'mail.app.act.trash', why], ['read', 'mark_chat_unread', r.unread ? 'mail.app.act.read' : 'mail.app.act.unread', why], ['snooze', 'schedule', 'mail.app.act.snooze', 'soon']].map(a => actionBtn(h, ...a)).join('');
  return `<li class="ma-row${r.unread ? ' ma-unread' : ''}${active ? ' ma-active' : ''}${selected ? ' ma-selected' : ''}${hidden ? ' ma-hidden' : ''}" data-key="${escHtml(r.key)}">` +
    `<input type="checkbox" class="ma-check" data-select aria-label="${escHtml(h.t('mail.app.select_row'))}"${selected ? ' checked' : ''}>` +
    star + chipHtml(h, account) +
    `<button type="button" class="ma-row-main" data-open${open ? ' aria-current="true"' : ''}>` +
    `<span class="ma-from">${escHtml(from)}${r.count > 1 ? ` <i class="ma-n">${Number(r.count)}</i>` : ''}${account && account.kind === 'file' ? ` <span class="ma-tag ma-tag-file">${escHtml(h.t('mail.app.file_tag'))}</span>` : ''}</span>` +
    `<span class="ma-subject">${escHtml(subject)}</span>` +
    `<span class="ma-snippet">${escHtml(snippet)}</span>` +
    `<span class="ma-meta">${r.unread ? `<span class="ma-sr">${escHtml(h.t('mail.app.unread'))}</span>` : ''}${triage}${r.has_att ? `<span class="ma-clip" title="${escHtml(h.t('mail.app.has_attachment'))}">${icon('attach_file')}</span>` : ''}<time datetime="${escHtml(r.date)}">${escHtml(dateLabel(r.date, now, lang))}</time></span>` +
    `</button>` +
    `<span class="ma-hover">${hoverHtml}</span>` +
    `</li>`;
}

export function groupsHtml(h, groups, ctx) {
  return groups.map(g => {
    const rowsHtml = g.rows.map(r => rowHtml(h, r, ctx.of(r))).join('');
    return `<section class="ma-group"><h2 class="ma-day">${escHtml(h.t(`mail.app.day.${g.id}`))}</h2><ul class="ma-rows">${rowsHtml}</ul></section>`;
  }).join('');
}

export function bulkHtml(h, count, why) {
  const b = (act, ic, key) => `<button type="button" class="ma-btn" data-bulk="${escHtml(act)}"${why ? ' aria-disabled="true"' : ''}>${icon(ic)}<span>${escHtml(h.t(key))}</span></button>`;
  return `<div class="ma-bulk" role="toolbar" aria-label="${escHtml(h.t('mail.app.bulk'))}"><strong>${escHtml(h.t('mail.app.selected', { n: count }))}</strong>` +
    `${b('archive', 'folder', 'mail.app.act.archive')}${b('trash', 'delete', 'mail.app.act.trash')}${b('spam', 'flag', 'mail.app.act.spam')}${b('read', 'mark_chat_unread', 'mail.app.act.read')}${b('star', 'label', 'mail.app.act.star')}` +
    `<button type="button" class="ma-btn ma-ghost" data-bulk="clear">${escHtml(h.t('mail.app.clear'))}</button>` +
    (why ? `<span class="ma-why" role="note">${escHtml(h.t(`mail.app.off.${why}`))}</span>` : '') + `</div>`;
}

export { sizeLabel };
