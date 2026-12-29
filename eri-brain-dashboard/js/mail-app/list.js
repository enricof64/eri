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

/** The chip of an agent's mailbox row: what the agent did, in words (the tone is never the only signal). */
export function auditChipHtml(h, a) {
  if (!a) return '';
  const d = a.handled === false ? 'unseen' : a.decision;
  return `<span class="ma-tag${a.needs_you ? ' ma-tag-warn' : ''}">${escHtml(h.t(`mail.app.ag.audit.decision.${d}`))}</span>`;
}

/** The filter chips of an agent's mailbox: replied / not replied / needs you / ignored. */
export function auditFilterHtml(h, current) {
  const btnsHtml = ['', 'replied', 'not_replied', 'needs_you', 'ignored'].map(f => `<button type="button" class="ma-pill" data-audit-filter="${escHtml(f)}" aria-pressed="${String(f === current)}">${escHtml(h.t(`mail.app.ag.audit_filter.${f || 'all'}`))}</button>`).join('');
  return `<div class="ma-agb-chips" role="group" aria-label="${escHtml(h.t('mail.app.ag.audit_filter_label'))}">${btnsHtml}</div>`;
}

export function rowHtml(h, r, { account, active, open, selected, hidden, why, lang, now, audit }) {
  const from = hidden ? MASK : (senderLabel(r) || h.t('mail.app.no_sender'));
  const subject = hidden ? MASK : (cleanText(r.subject) || h.t('mail.app.no_subject'));
  const snippet = hidden ? '' : (r.snippet || '');
  const lbl = r.triage && r.triage.label && !['unknown', 'people'].includes(r.triage.label) ? r.triage.label : '';
  const triage = lbl ? `<span class="ma-tag">${escHtml(h.t(`mail.app.triage.${lbl}`))}</span>` : '';
  const auditHtml = auditChipHtml(h, audit);
  const star = `<button type="button" class="ma-star" data-row-act="star" aria-pressed="${String(!!r.starred)}" aria-label="${escHtml(h.t('mail.app.act.star'))}"${why ? ' aria-disabled="true"' : ''}>${r.starred ? '★' : '☆'}</button>`;
  const hoverHtml = [['archive', 'folder', 'mail.app.act.archive', why], ['trash', 'delete', 'mail.app.act.trash', why], ['read', 'mark_chat_unread', r.unread ? 'mail.app.act.read' : 'mail.app.act.unread', why], ['snooze', 'schedule', 'mail.app.act.snooze', 'soon']].map(a => actionBtn(h, ...a)).join('');
  return `<li class="ma-row${r.unread ? ' ma-unread' : ''}${active ? ' ma-active' : ''}${selected ? ' ma-selected' : ''}${hidden ? ' ma-hidden' : ''}" data-key="${escHtml(r.key)}">` +
    `<input type="checkbox" class="ma-check" data-select aria-label="${escHtml(h.t('mail.app.select_row'))}"${selected ? ' checked' : ''}>` +
    star + chipHtml(h, account) +
    `<button type="button" class="ma-row-main" data-open${open ? ' aria-current="true"' : ''}>` +
    `<span class="ma-from">${escHtml(from)}${r.count > 1 ? ` <i class="ma-n">${Number(r.count)}</i>` : ''}${account && account.kind === 'file' ? ` <span class="ma-tag ma-tag-file">${escHtml(h.t('mail.app.file_tag'))}</span>` : ''}</span>` +
    `<span class="ma-subject">${escHtml(subject)}</span>` +
    `<span class="ma-snippet">${escHtml(snippet)}</span>` +
    `<span class="ma-meta">${r.unread ? `<span class="ma-sr">${escHtml(h.t('mail.app.unread'))}</span>` : ''}${auditHtml}${triage}${r.has_att ? `<span class="ma-clip" title="${escHtml(h.t('mail.app.has_attachment'))}">${icon('attach_file')}</span>` : ''}<time datetime="${escHtml(r.date)}">${escHtml(dateLabel(r.date, now, lang))}</time></span>` +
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

/**
 * The selection toolbar: ONE row (count, icon buttons with names, clear). On a narrow screen the secondary actions move into a «…» menu
 * that opens over the list (it never pushes it down). When writes are off the buttons are disabled up front and say why in their tooltip.
 */
export function bulkHtml(h, count, why, { snooze = false, menu = false } = {}) {
  const tip = key => escHtml(why ? h.t(`mail.app.off.${String(why)}`) : h.t(key));
  const off = why ? ' aria-disabled="true"' : '';
  const ib = (act, ic, key, cls = '') => `<button type="button" class="ma-icon-btn ma-bulk-btn${String(cls)}" data-bulk="${escHtml(act)}" aria-label="${escHtml(h.t(key))}" title="${String(tip(key))}"${String(off)}>${String(icon(ic))}</button>`;
  const mi = (act, ic, key) => `<button type="button" class="ma-btn ma-bulk-item" data-bulk="${escHtml(act)}" title="${String(tip(key))}"${String(off)}>${String(icon(ic))}<span>${escHtml(h.t(key))}</span></button>`;
  const primary = ib('archive', 'folder', 'mail.app.act.archive') + ib('trash', 'delete', 'mail.app.act.trash');
  const second = [['spam', 'flag', 'mail.app.act.spam'], ['move', 'folder_open', 'mail.app.act.move'], ['read', 'mark_chat_unread', 'mail.app.act.read'], ['star', 'label', 'mail.app.act.star']];
  const wide = second.map(([a, i, k]) => ib(a, i, k, ' ma-bulk-wide')).join('') + (snooze ? ib('snooze', 'schedule', 'mail.app.act.snooze', ' ma-bulk-wide') : '');
  const items = second.map(([a, i, k]) => mi(a, i, k)).join('') + (snooze ? mi('snooze', 'schedule', 'mail.app.act.snooze') : '');
  const moreLabel = escHtml(h.t('mail.app.more_actions'));
  return `<div class="ma-bulk" role="toolbar" aria-label="${escHtml(h.t('mail.app.bulk'))}"><strong>${escHtml(h.t('mail.app.selected', { n: count }))}</strong>` +
    `${String(primary)}${String(wide)}` +
    `<button type="button" class="ma-icon-btn ma-bulk-btn ma-bulk-morebtn" data-bulk="more" aria-haspopup="true" aria-expanded="${String(!!menu)}" aria-label="${String(moreLabel)}" title="${String(moreLabel)}">${String(icon('more_horiz'))}</button>` +
    `<button type="button" class="ma-icon-btn ma-bulk-btn ma-bulk-clear" data-bulk="clear" aria-label="${escHtml(h.t('mail.app.clear'))}" title="${escHtml(h.t('mail.app.clear'))}">${String(icon('close'))}</button>` +
    (menu ? `<div class="ma-bulk-menu" role="group" aria-label="${String(moreLabel)}">${String(items)}</div>` : '') +
    (why ? `<span class="ma-sr" role="note">${escHtml(h.t(`mail.app.off.${String(why)}`))}</span>` : '') + `</div>`;
}

export { sizeLabel };
