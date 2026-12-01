// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Lavoro's building blocks, in the redesign's language (DESIGN.md §2): cards
 * with an icon header and mono meta, list rows with a dot, status badges,
 * chips and segmented controls. Every interpolation is escaped here.
 */
import { escHtml, icon, orb } from '../ui.js';
import { t, d as fmtDate } from '../i18n.js';
import * as M from './model.js';

export const today = () => {
  const n = new Date();
  return `${n.getFullYear()}-${String(n.getMonth() + 1).padStart(2, '0')}-${String(n.getDate()).padStart(2, '0')}`;
};

/** A card: icon + title + mono meta on the right, then the body. */
export function card(ic, title, meta, body, { cls = '', action = '' } = {}) {
  return `<section class="wk-card${cls ? ` ${escHtml(cls)}` : ''}">
    <header class="wk-card-head">${icon(ic, { size: 19, cls: 'wk-card-icon' })}
      <h2 class="wk-card-title">${escHtml(title)}</h2>
      ${meta ? `<span class="wk-meta">${escHtml(meta)}</span>` : ''}${action}</header>`
    + body + '</section>';
}

export const empty = text => `<div class="wk-empty">${escHtml(text)}</div>`;
export const note = text => `<p class="wk-note">${escHtml(text)}</p>`;
export const loading = () => `<div class="wk-loading">${orb(56, { mode: 'thinking', nohalo: true })}</div>`;
export const failed = (e, what) => `<div class="wk-empty wk-failed">${escHtml(t('work.err.load', { what, message: errText(e) }))}</div>`;

/** An error in the person's language: the server's code when known. */
export function errText(e) {
  if (!e) return '';
  if (e.code) {
    const k = `work.err.code.${e.code.replace(/[^a-z0-9_]/gi, '_')}`;
    const tr = t(k, null, '');
    if (tr) return tr;
  }
  return e.message || e.code || (e.status ? `HTTP ${e.status}` : '');
}

export const dot = (tone, cls = '') => `<span class="tdot${cls ? ` ${escHtml(cls)}` : ''}"${tone ? ` data-tone="${escHtml(tone)}"` : ''} aria-hidden="true"></span>`;
export const badge = (text, tone) => `<span class="sbadge"${tone ? ` data-tone="${escHtml(tone)}"` : ''}>${escHtml(text)}</span>`;

/** A status by its workflow name when known, else by its id. */
export function statusName(status, workflow) {
  const s = (workflow || M.DEFAULT_WORKFLOW).find(x => x.id === status);
  if (s && workflow) return s.name;
  return t(`work.status.${status}`, null, (s && s.name) || status || '');
}

/** «oggi», «domani», «tra 3 giorni», «in ritardo di 2 giorni», a date. */
export function dueText(due) {
  const info = M.dueInfo(due, today());
  if (!info) return null;
  const text = info.key === 'date'
    ? fmtDate(new Date(String(due).slice(0, 10) + 'T12:00:00'), { day: 'numeric', month: 'short' })
    : t(`work.due.${info.key}`, { count: info.days });
  return { text, tone: info.tone };
}

/** A ticket as a list row (button: opens the detail). */
export function ticketRow(tk, { project = '', workflow = null, showProject = false, sid = '', chipHtml = '' } = {}) {
  const due = tk.due ? dueText(tk.due) : null;
  const meta = [tk.key, showProject && project ? project : '', statusName(tk.status, workflow)].filter(Boolean).join(' · ');
  const extHtml = tk.trust && tk.trust !== 'member' ? badge(t('work.ticket.external'), '') : '';
  const pr = M.priorityTone(tk.priority) ? `<span class="visually-hidden">${escHtml(t(`work.priority.${tk.priority}`))}</span>` : '';
  // `sid`: the ticket's space, on a view that lists several (SPEC §131)
  return `<button type="button" class="wk-row" data-ticket="${escHtml(tk.id)}"${sid ? ` data-sid="${escHtml(sid)}"` : ''}>
      ${dot(M.categoryTone(tk.status_category))}
      <span class="wk-row-main"><span class="wk-row-title">${escHtml(tk.title || '')}</span>
        <span class="wk-row-meta">${escHtml(meta)}</span></span>
      ${chipHtml}${extHtml}${M.priorityTone(tk.priority) ? badge(t(`work.priority.${tk.priority}`), M.priorityTone(tk.priority)) : ''}${pr}
      ${due ? `<span class="wk-due"${due.tone ? ` data-tone="${escHtml(due.tone)}"` : ''}>${escHtml(due.text)}</span>` : ''}
    </button>`;
}

/** Filter chips (DESIGN.md §2): a group of toggle buttons. */
export function chips(name, items, active, label) {
  return `<div class="wk-chips" role="group" aria-label="${escHtml(label)}">` + items.map(([v, text, n]) =>
    `<button type="button" class="wk-chip${v === active ? ' active' : ''}" data-${escHtml(name)}="${escHtml(v)}"
      aria-pressed="${v === active ? 'true' : 'false'}">${escHtml(text)}${n !== undefined && n !== null
        ? `<span class="wk-chip-n">${escHtml(String(n))}</span>` : ''}</button>`).join('') + '</div>';
}

/** A segmented control (tabs of a page): real tabs for assistive tech. */
export function tabs(name, items, active, label) {
  return `<div class="wk-tabs" role="tablist" aria-label="${escHtml(label)}">` + items.map(([v, text]) =>
    `<button type="button" role="tab" class="wk-tab${v === active ? ' active' : ''}" data-${escHtml(name)}="${escHtml(v)}"
      aria-selected="${v === active ? 'true' : 'false'}" id="wk-${escHtml(name)}-${escHtml(v)}">${escHtml(text)}</button>`).join('')
    + '</div>';
}

/** «2 h fa», «ieri», a date — from an ISO instant. */
export function ago(iso) {
  if (!iso) return '';
  // ISO strings from mem0-api, epoch seconds from brain-assist's stores.
  const at = typeof iso === 'number' ? (iso < 1e12 ? iso * 1000 : iso) : Date.parse(iso);
  const ms = Date.now() - at;
  if (!Number.isFinite(ms)) return '';
  const min = Math.round(ms / 60000);
  if (min < 1) return t('work.ago.now');
  if (min < 60) return t('work.ago.min', { count: min });
  const h = Math.round(min / 60);
  if (h < 24) return t('work.ago.hour', { count: h });
  const days = Math.round(h / 24);
  if (days === 1) return t('work.ago.yesterday');
  if (days < 7) return t('work.ago.day', { count: days });
  return fmtDate(new Date(at), { day: 'numeric', month: 'short' });
}

/** The display name of a member id (falls back to the id). */
export function who(id, people) {
  if (!id) return '';
  if (String(id).startsWith('sync:')) return t('work.ticket.from_tracker');
  const m = (people || []).find(p => p.user_id === id);
  return (m && (m.display_name || m.user_id)) || id;
}
