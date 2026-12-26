// SPDX-License-Identifier: MPL-2.0
/**
 * Pure model of the calendar screens: dates, the agenda, recurrence, drag and resize, the invitation safeguard, the invitation
 * inbox, the tasks pane. No DOM, no fetch, no i18n. Event shapes are the ones of `/v1/calendar/events` (docs/dev/eri-pim-roadmap.md).
 */
export const DAY_MS = 86400e3;
export const isoDate = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;

/** A CalDAV date, a LOCAL date when it carries no time (`new Date('2026-07-30')` is midnight UTC: a day early west of Greenwich). */
export function parseCalDate(value) {
  const s = String(value || '');
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (m) return new Date(+m[1], +m[2] - 1, +m[3]);
  const dt = new Date(s);
  return Number.isNaN(dt.getTime()) ? null : dt;
}

/** The days (ISO) an event covers. An all-day DTEND is exclusive (RFC 5545), so «30/07 → 04/08» ends on the 3rd. */
export function daySpan(ev) {
  const start = parseCalDate(ev.start);
  if (!start) return [];
  let last = parseCalDate(ev.end) || start;
  if (ev.all_day) last = new Date(last.getTime() - DAY_MS);
  if (last < start) last = start;
  const days = [];
  for (let x = new Date(start); x <= last && days.length < 400; x.setDate(x.getDate() + 1)) days.push(isoDate(x));
  return days;
}

export const VIEWS = ['day', 'week', 'month', 'agenda'];

/** Calendars as the list route says them: `writable`, and `read_only_reason: 'derived'` for the birthdays one. */
export const isDerived = (cal) => !!cal && cal.read_only_reason === 'derived';
export const isWritable = (cal) => !!cal && cal.writable !== false;
export const calendarOf = (calendars, name) => (calendars || []).find((c) => c.name === name) || null;

/** Every calendar the person can see (not only the ones with events in the range), with the hidden ones marked. */
export function legendItems(calendars, events, off) {
  const names = new Map();
  for (const c of calendars || []) names.set(c.name, { name: c.name, writable: isWritable(c), derived: isDerived(c), owner: c.owner || '' });
  for (const e of events || []) if (e.calendar && !names.has(e.calendar)) names.set(e.calendar, { name: e.calendar, writable: true, derived: false, owner: e.owner || '' });
  for (const n of off || []) if (!names.has(n)) names.set(n, { name: n, writable: true, derived: false, owner: '' });
  return [...names.values()].sort((a, b) => Number(b.derived) - Number(a.derived) || a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }))
    .map((x) => ({ ...x, on: !(off && off.has(x.name)) }));
}

/** Agenda: the next `days` days from `startIso`, only the days that have something, events in time order (all-day first). */
export function agendaView(events, startIso, days, off = new Set()) {
  const start = parseCalDate(startIso);
  const endIso = isoDate(new Date(start.getTime() + days * DAY_MS));
  const by = new Map();
  for (const ev of events || []) {
    if (off.has(ev.calendar)) continue;
    for (const day of daySpan(ev)) {
      if (day < startIso || day >= endIso) continue;
      if (!by.has(day)) by.set(day, []);
      by.get(day).push(ev);
    }
  }
  const key = (e) => (e.all_day ? '' : String(e.start || ''));
  return [...by.entries()].sort(([a], [b]) => a.localeCompare(b))
    .map(([day, items]) => ({ day, items: items.sort((a, b) => Number(!!b.all_day) - Number(!!a.all_day) || key(a).localeCompare(key(b)) || String(a.summary).localeCompare(String(b.summary))) }));
}

// ── recurrence ───────────────────────────────────────────────────────────────

export const FREQS = ['', 'DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'];
export const WEEKDAYS = ['MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'];

/** An RRULE from the editor's fields: `{freq, interval, days: ['MO'], until: 'YYYY-MM-DD', count}`; '' for no repeat. A count wins over an end date. */
export function buildRrule(f) {
  if (!f || !FREQS.includes(f.freq) || !f.freq) return '';
  const parts = [`FREQ=${f.freq}`];
  const interval = Math.floor(Number(f.interval));
  if (interval > 1 && interval <= 99) parts.push(`INTERVAL=${interval}`);
  if (f.freq === 'WEEKLY') {
    const days = WEEKDAYS.filter((d) => (f.days || []).includes(d));
    if (days.length) parts.push(`BYDAY=${days.join(',')}`);
  }
  const count = Math.floor(Number(f.count));
  if (count >= 1 && count <= 999) parts.push(`COUNT=${count}`);
  else if (/^\d{4}-\d{2}-\d{2}$/.test(String(f.until || ''))) parts.push(`UNTIL=${String(f.until).replace(/-/g, '')}`);
  return parts.join(';');
}

/** The default end of a repeat: none. The weekday that goes with a start date, for a weekly repeat with no day picked. */
export const weekdayOf = (iso) => { const d = parseCalDate(iso); return d ? WEEKDAYS[(d.getDay() + 6) % 7] : 'MO'; };

// ── drag and resize ──────────────────────────────────────────────────────────

const pad = (n) => String(n).padStart(2, '0');
const localIso = (dt) => `${isoDate(dt)}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;

/** Pixels → minutes, snapped to `step` (15 by default). */
export const snapMinutes = (px, hourPx, step = 15) => Math.round((px * 60 / hourPx) / step) * step;

/**
 * An event moved or resized. `move`: the whole event shifts by `minutes` and `days`. `resize`: the end moves by `minutes` (never
 * above the start + `step`). Returns local `YYYY-MM-DDTHH:MM` strings, or null when nothing changed.
 */
export function dragApply(ev, { mode, minutes = 0, days = 0 }, step = 15) {
  const s = parseCalDate(ev.start);
  const e = parseCalDate(ev.end) || new Date(s.getTime() + 30 * 60000);
  if (!s) return null;
  let ns = new Date(s), ne = new Date(e);
  if (mode === 'move') {
    ns = new Date(s.getTime() + minutes * 60000); ns.setDate(ns.getDate() + days);
    ne = new Date(e.getTime() + minutes * 60000); ne.setDate(ne.getDate() + days);
  } else {
    ne = new Date(e.getTime() + minutes * 60000);
    if (ne.getTime() < s.getTime() + step * 60000) ne = new Date(s.getTime() + step * 60000);
  }
  const out = { start: localIso(ns), end: localIso(ne) };
  return out.start === localIso(s) && out.end === localIso(e) ? null : out;
}

/**
 * Is this event one occurrence of a repeating event? The server says so (`recurring`), or the same uid shows more than once in what
 * is loaded (an older server).
 */
export function isOccurrence(ev, events) {
  return !!ev && (ev.recurring === true || (events || []).filter((x) => x.uid === ev.uid).length > 1);
}

/**
 * What the server declared it can do (`capabilities` of `GET /v1/calendar/calendars`). Nothing declared (an older server, the suite
 * backend, a failed read) means nothing is offered: a feature appears only when it is read there.
 */
export function canEditOccurrence(caps) {
  return !!(caps && caps.occurrence_edit === true && Array.isArray(caps.series_scopes) && caps.series_scopes.includes('this'));
}

/**
 * May this event be dragged? Timed, in a writable calendar, and not derived. One occurrence of a repeating event only when the server
 * declared it edits one occurrence by itself AND the occurrence carries the id to name it by; otherwise the change would hit them all.
 */
export function canDrag(ev, calendars, events, caps) {
  if (!ev || ev.all_day || !ev.uid) return false;
  const cal = calendarOf(calendars, ev.calendar);
  if (cal && !isWritable(cal)) return false;
  if (String(ev.uid).startsWith('birthday-')) return false;
  if (!isOccurrence(ev, events)) return true;
  return canEditOccurrence(caps) && !!ev.recurrence_id;
}

/**
 * The PATCH body of a moved or resized event. One occurrence of a repeating event is written as THAT occurrence (`scope: "this"` and
 * its `recurrence_id`), never as the series. `guestsTold` is true when the person agreed to the update their guests get (the server
 * invites or updates only when asked).
 */
export function moveBody(ev, change, { user = '', events = [], guestsTold = false } = {}) {
  const body = { ...change, all_day: false, user_id: user };
  if (isOccurrence(ev, events)) { body.scope = 'this'; body.recurrence_id = ev.recurrence_id; }
  if (guestsTold) body.send_invitations = true;
  return body;
}

/** Saving an event the person has just been told will send invitations or updates must ask the server to send them (and only then). */
export function sendsOnSave(summary) {
  return !!summary && (summary.mode === 'send' || summary.mode === 'update' || summary.mode === 'removed');
}

// ── attendees, linked person, the invitation safeguard ───────────────────────

export const EMAIL = /^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$/;

/** Splits what was typed in the guests box into valid addresses (lower case, once each) and the pieces that are not addresses. */
export function parseGuests(text) {
  const ok = [], bad = [];
  for (const raw of String(text || '').split(/[\s,;]+/).map((x) => x.trim()).filter(Boolean)) {
    const a = raw.toLowerCase();
    if (EMAIL.test(a)) { if (!ok.includes(a)) ok.push(a); } else bad.push(raw);
  }
  return { ok, bad };
}

/**
 * What saving will do about invitations, said before it happens. A guest with an address gets an invitation (or an update, on an
 * existing event); a linked person is a note on the event and never a message. Nothing here sends anything.
 * `removed` are guests who were on the event and no longer are: they are told. Returns `{send, removed, update, linked, mode, count}`;
 * `mode` (none, linked_only, send, update, removed) picks the sentence and the button.
 */
export function inviteSummary({ guests = [], linked = [], existing = false, had = [] }) {
  const send = guests.slice();
  const removed = existing ? had.filter((x) => !guests.includes(x)) : [];
  const mode = send.length ? (existing && had.length ? 'update' : 'send') : removed.length ? 'removed' : linked.length ? 'linked_only' : 'none';
  return { send, removed, linked: linked.slice(), update: mode === 'update', mode, count: send.length };
}

// ── the invitation inbox ─────────────────────────────────────────────────────

/** `GET /v1/pim/sched/inbox` items as the inbox shows them: new first, then by arrival. A cancellation and an update say so. */
export function inboxView(items) {
  const rows = (Array.isArray(items) ? items : []).map((i) => ({ ...i, kind: i.method === 'CANCEL' ? 'cancel' : i.method === 'REQUEST' ? (i.uid ? 'invite' : 'invite') : String(i.method || '').toLowerCase() || 'other' }));
  return rows.filter((i) => i.status === 'new' || !i.status).sort((a, b) => String(b.received_at || '').localeCompare(String(a.received_at || '')));
}

/** An iCalendar start (`20261230T150000Z` or `20261230`) as the ISO the screens use, or ''. */
export function icsStart(v) {
  const m = /^(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2}))?/.exec(String(v || ''));
  if (!m) return '';
  return m[4] ? `${m[1]}-${m[2]}-${m[3]}T${m[4]}:${m[5]}` : `${m[1]}-${m[2]}-${m[3]}`;
}

// ── tasks pane ───────────────────────────────────────────────────────────────

/** Open tasks for the pane: overdue and due inside the shown days first (by date), then the ones with no date. `rangeEnd` exclusive. */
export function tasksView(tasks, todayIso, rangeStartIso, rangeEndIso) {
  const rows = (Array.isArray(tasks) ? tasks : []).filter((t) => !t.done);
  const due = (t) => String(t.due || '').slice(0, 10);
  const dated = rows.filter((t) => due(t) && (due(t) < todayIso || (due(t) >= rangeStartIso && due(t) < rangeEndIso)));
  return {
    dated: dated.map((t) => ({ ...t, overdue: due(t) < todayIso })).sort((a, b) => due(a).localeCompare(due(b)) || String(a.title).localeCompare(String(b.title))),
    undated: rows.filter((t) => !due(t)).slice(0, 8),
    total: rows.length,
  };
}

/** The change a pointer made: vertical distance → minutes (snapped), horizontal distance → whole day columns (move only). */
export function dragDelta({ dx = 0, dy = 0, hourPx, colW, mode, step = 15 }) {
  return { mode, minutes: snapMinutes(dy, hourPx, step), days: mode === 'move' && colW > 0 ? Math.round(dx / colW) : 0 };
}

/** A key with Alt held, as a change: ↑↓ move by one step, ←→ by a day, Shift + ↑↓ resizes. Null for anything else. */
export function keyDelta(e, step = 15) {
  if (!e.altKey) return null;
  const dir = { ArrowUp: -1, ArrowDown: 1 }[e.key];
  if (dir) return { mode: e.shiftKey ? 'resize' : 'move', minutes: dir * step, days: 0 };
  const dd = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  return dd && !e.shiftKey ? { mode: 'move', minutes: 0, days: dd } : null;
}
