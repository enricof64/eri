// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Mail (new web client), the pure list model: smart views, account chips, day groups, multi-selection, bulk ops,
 * keyboard stepping. No DOM, no imports of the app: the node tests drive it directly. Mail text is DATA, never markup.
 */
import { opFor, canOrganise, organiseWhy } from '../mail/organise-model.js';

/** The strip above the list. `triage` = the §820 labels each one shows. `agg` = needs the index (as the old VIEWS). */
export const SMART = [
  { id: 'all', triage: null, agg: false },
  { id: 'important', triage: ['people'], agg: false },
  { id: 'needs_reply', triage: ['needs_reply'], agg: true },
  { id: 'fyi', triage: ['transactional', 'notification'], agg: false },
  { id: 'newsletter', triage: ['newsletter'], agg: false },
  { id: 'promo', triage: ['promo'], agg: false },
  { id: 'unknown', triage: ['unknown'], agg: false },
];

export const isUnread = it => !(it.flags || []).includes('seen');
export const isStarred = it => (it.flags || []).includes('flagged');
/** The key of a conversation row across mailboxes. */
export const rowKey = it => `${it.mailbox}/${it.thread_id || it.id}`;

/** A smart view is available when it does not need the index, or the account is indexed. */
export function viewAvailable(view, accounts) {
  const v = SMART.find(x => x.id === view);
  if (!v) return false;
  return !v.agg || (accounts || []).some(a => a.mode === 'index' || a.mode === 'full');
}

/** One row per conversation (newest message wins), with a message count and an unread flag; newest first. */
export function toRows(items) {
  const by = new Map();
  for (const it of items) {
    const k = rowKey(it);
    const cur = by.get(k);
    if (!cur) by.set(k, { ...it, key: k, count: it.count || 1, unread: isUnread(it), starred: isStarred(it) });
    else {
      cur.count += 1;
      cur.unread = cur.unread || isUnread(it);
      cur.starred = cur.starred || isStarred(it);
      if (Date.parse(it.date) > Date.parse(cur.date)) Object.assign(cur, it, { key: k, count: cur.count, unread: cur.unread, starred: cur.starred });
    }
  }
  return [...by.values()].sort((a, b) => Date.parse(b.date) - Date.parse(a.date));
}

/** Filter the rows: account chip, smart view, unread only. */
export function filterRows(rows, { account = '', view = 'all', unread = false } = {}) {
  const v = SMART.find(x => x.id === view);
  return rows.filter(r =>
    (!account || r.mailbox === account) &&
    (!unread || r.unread) &&
    (!v || !v.triage || v.triage.includes((r.triage && r.triage.label) || 'unknown')));
}

/** Day buckets for the list: today, yesterday, earlier this week, older (the label is an i18n suffix). */
export function groupByDay(rows, now = new Date()) {
  const day = d => Math.floor((new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime()) / 86400000);
  const today = day(now);
  const out = [];
  for (const r of rows) {
    const d = new Date(r.date);
    const age = Number.isNaN(d.getTime()) ? 99 : today - day(d);
    const id = age <= 0 ? 'today' : age === 1 ? 'yesterday' : age < 7 ? 'week' : 'older';
    const last = out[out.length - 1];
    if (last && last.id === id) last.rows.push(r); else out.push({ id, rows: [r] });
  }
  return out;
}

/** Selection as a plain object so it is easy to test: `{ keys: Set, anchor }`. */
export const emptySel = () => ({ keys: new Set(), anchor: '' });
export function selToggle(sel, key) {
  const keys = new Set(sel.keys);
  if (keys.has(key)) keys.delete(key); else keys.add(key);
  return { keys, anchor: key };
}
/** Shift-click: everything between the anchor and `key` (inclusive) in the visible order. */
export function selRange(sel, order, key) {
  const a = order.indexOf(sel.anchor), b = order.indexOf(key);
  if (a < 0 || b < 0) return selToggle(sel, key);
  const [lo, hi] = a < b ? [a, b] : [b, a];
  const keys = new Set(sel.keys);
  for (const k of order.slice(lo, hi + 1)) keys.add(k);
  return { keys, anchor: sel.anchor };
}
export const selAll = order => ({ keys: new Set(order), anchor: order[0] || '' });

/** Index of the next or previous row (j / k), clamped; -1 when the list is empty. */
export function step(order, current, dir) {
  if (!order.length) return -1;
  const i = order.indexOf(current);
  if (i < 0) return dir > 0 ? 0 : order.length - 1;
  return Math.max(0, Math.min(order.length - 1, i + dir));
}

/**
 * The server ops of an action on rows, grouped by mailbox (one `POST …/actions` each). Read/star toggle by state:
 * with a mixed selection «read» marks everything read, «star» stars everything.
 */
export function bulkOps(action, rows, target = '') {
  const read = rows.some(r => r.unread) ? 'read' : 'unread';
  const star = rows.every(r => r.starred) ? 'unstar' : 'star';
  const by = new Map();
  for (const r of rows) {
    const op = action === 'read' ? read : action === 'star' ? star : action === 'move' ? 'move' : action === 'label' ? 'label_add' : opFor(action, r);
    if (!by.has(r.mailbox)) by.set(r.mailbox, new Map());
    const m = by.get(r.mailbox);
    if (!m.has(op)) m.set(op, []);
    m.get(op).push(r.id);
  }
  return [...by].map(([mailbox, ops]) => ({ mailbox, ops: [...ops].map(([op, message_ids]) => (target && (op === 'move' || op === 'label_add') ? { op, message_ids, target } : { op, message_ids })) }));
}

/** May this action be shown as available for these rows? Returns '' or the reason (an i18n suffix of `organise.off.*`). */
export function whyNot(accounts, rows) {
  for (const r of rows) {
    const a = accounts.find(x => x.id === r.mailbox);
    if (!canOrganise(a)) return organiseWhy(a) || 'unsupported';
  }
  return '';
}

/** Optimistic local effect of an action on the rows (so the list moves before the answer). */
export function applyLocal(rows, action, keys) {
  const hit = new Set(keys);
  if (['archive', 'trash', 'spam', 'move'].includes(action)) return rows.filter(r => !hit.has(r.key));
  return rows.map(r => {
    if (!hit.has(r.key)) return r;
    if (action === 'read') return { ...r, unread: !rows.filter(x => hit.has(x.key)).some(x => x.unread) };
    if (action === 'star') return { ...r, starred: !rows.filter(x => hit.has(x.key)).every(x => x.starred) };
    return r;
  });
}

/** Two-letter-safe initial of an account for the chip (the letter is shown with the colour: never colour alone). */
export const letterOf = a => String((a && (a.letter || a.label)) || '?').trim().slice(0, 1).toUpperCase() || '?';
