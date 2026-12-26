// SPDX-License-Identifier: MPL-2.0
/**
 * Pure model of the person's heatmap and micro calendar (CRM C2 read API,
 * `GET /v1/pim/people/{id}/heatmap?year=&kind=`). No DOM, no fetch: the view
 * (crm-heat.js) only draws what this returns. The response carries counts per
 * day and kind and nothing else: no summary, no description, no pointer.
 *
 * All date arithmetic is on UTC calendar dates (the server counts a day by its
 * UTC date), weeks start on Monday.
 */

export const KINDS = ['call', 'message', 'mail', 'meeting', 'event', 'note', 'photo'];
/** The kinds the micro calendar draws as «event» (the rest are interactions). */
export const EVENT_KINDS = ['meeting', 'event'];
export const LEVELS = [0, 1, 2, 3, 4];

const DAY_MS = 86400000;
const pad = (n) => String(n).padStart(2, '0');

/** `YYYY-MM-DD` from a UTC date. */
export function isoOf(dt) {
  return `${dt.getUTCFullYear()}-${pad(dt.getUTCMonth() + 1)}-${pad(dt.getUTCDate())}`;
}

/** A UTC Date from `YYYY-MM-DD`, or null when it is not a real calendar date. */
export function parseIso(s) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(s || ''));
  if (!m) return null;
  const dt = new Date(Date.UTC(+m[1], +m[2] - 1, +m[3]));
  return isoOf(dt) === s ? dt : null;
}

/** 0 = Monday … 6 = Sunday. */
const dow = (dt) => (dt.getUTCDay() + 6) % 7;
const addDays = (dt, n) => new Date(dt.getTime() + n * DAY_MS);

/** Sum of the counts of one day. */
export function totalOf(counts) {
  return Object.values(counts || {}).reduce((a, b) => a + (Number(b) || 0), 0);
}

/** `kind=` query value for a selection (empty selection = every kind). */
export function kindQuery(selected) {
  return KINDS.filter((k) => selected && selected.has(k)).join(',');
}

/** Index a response's `days` by date; rows that are not valid days are dropped. */
export function indexDays(days) {
  const by = new Map();
  for (const r of Array.isArray(days) ? days : []) {
    if (r && parseIso(r.day)) by.set(r.day, r);
  }
  return by;
}

/**
 * The year as a GitHub-style grid: `weeks` is a list of columns, each 7 cells
 * Monday→Sunday; a cell is null outside the year. `months` tells the column in
 * which each month starts, for the labels above the grid.
 */
export function yearGrid(year, days) {
  const by = indexDays(days);
  const jan1 = new Date(Date.UTC(year, 0, 1));
  const dec31 = new Date(Date.UTC(year, 11, 31));
  const weeks = [];
  const months = [];
  let start = addDays(jan1, -dow(jan1));
  while (start <= dec31) {
    const col = [];
    for (let i = 0; i < 7; i++) {
      const dt = addDays(start, i);
      if (dt.getUTCFullYear() !== year) { col.push(null); continue; }
      const iso = isoOf(dt);
      const r = by.get(iso);
      const counts = (r && r.counts) || {};
      const level = r ? Math.max(0, Math.min(4, Number(r.level) || 0)) : 0;
      col.push({ day: iso, month: dt.getUTCMonth(), counts, total: totalOf(counts), level });
      if (dt.getUTCDate() === 1) months.push({ month: dt.getUTCMonth(), week: weeks.length });
    }
    weeks.push(col);
    start = addDays(start, 7);
  }
  return { year, weeks, months };
}

/**
 * Keyboard move on the year grid (columns are weeks): up/down = a day,
 * left/right = a week, Home/End = first/last day of the year. Returns the new
 * date, or the same one when the move would leave the year.
 */
export function moveFocus(iso, key, year) {
  const dt = parseIso(iso);
  if (!dt) return iso;
  let next = dt;
  if (key === 'ArrowUp') next = addDays(dt, -1);
  else if (key === 'ArrowDown') next = addDays(dt, 1);
  else if (key === 'ArrowLeft') next = addDays(dt, -7);
  else if (key === 'ArrowRight') next = addDays(dt, 7);
  else if (key === 'Home') next = new Date(Date.UTC(year, 0, 1));
  else if (key === 'End') next = new Date(Date.UTC(year, 11, 31));
  return next.getUTCFullYear() === year ? isoOf(next) : iso;
}

/** The day to put the tab stop on: the last day with contact, else today (if in the year), else Jan 1. */
export function startDay(year, days, today) {
  const ds = [...indexDays(days).keys()].sort();
  if (ds.length) return ds[ds.length - 1];
  const t = parseIso(today);
  if (t && t.getUTCFullYear() === year) return today;
  return `${year}-01-01`;
}

/** Counts of a day as an ordered list of `{kind, n}` (known kinds first, in the canonical order). */
export function countList(counts) {
  const out = [];
  for (const k of KINDS) if (counts && counts[k] > 0) out.push({ kind: k, n: counts[k] });
  for (const k of Object.keys(counts || {})) if (!KINDS.includes(k) && counts[k] > 0) out.push({ kind: k, n: counts[k] });
  return out;
}

/**
 * Special dates of a person for a year: the birthday (recurring, from the
 * contact card) and reminders (a full date). Returns `{day, type, label}`;
 * `label` is the reminder's title (content, to be escaped by the view) and
 * empty for the birthday.
 */
export function specialDates(detail, year) {
  const out = [];
  const bd = detail && detail.contact && detail.contact.information && detail.contact.information.dates
    && detail.contact.information.dates.birthdate && detail.contact.information.dates.birthdate.date;
  const m = /^\d{4}-(\d{2})-(\d{2})/.exec(String(bd || ''));
  if (m) {
    const day = `${year}-${m[1]}-${m[2]}`;
    if (parseIso(day)) out.push({ day, type: 'birthday', label: '' });
  }
  for (const r of (detail && detail.reminders) || []) {
    const raw = String(r.next_expected_date || r.initial_date || '').slice(0, 10);
    if (parseIso(raw) && raw.startsWith(`${year}-`)) out.push({ day: raw, type: 'reminder', label: r.title || '' });
  }
  return out;
}

/**
 * One month as rows of weeks (Monday first, 4 to 6 rows). A cell carries the
 * dots: `event` (meeting/event), `interaction` (anything else) and `special`.
 */
export function monthGrid(year, month, days, specials) {
  const by = indexDays(days);
  const sp = new Set((specials || []).map((s) => s.day));
  const first = new Date(Date.UTC(year, month, 1));
  const last = new Date(Date.UTC(year, month + 1, 0));
  const rows = [];
  let start = addDays(first, -dow(first));
  while (start <= last) {
    const row = [];
    for (let i = 0; i < 7; i++) {
      const dt = addDays(start, i);
      const iso = isoOf(dt);
      const inMonth = dt.getUTCMonth() === month;
      const counts = (inMonth && by.get(iso) && by.get(iso).counts) || {};
      const cl = countList(counts);
      row.push({
        day: iso, date: dt.getUTCDate(), inMonth,
        dots: {
          event: cl.some((c) => EVENT_KINDS.includes(c.kind)),
          interaction: cl.some((c) => !EVENT_KINDS.includes(c.kind)),
          special: inMonth && sp.has(iso),
        },
      });
    }
    rows.push(row);
    start = addDays(start, 7);
  }
  return rows;
}

/** `{year, month}` moved by `delta` months. */
export function shiftMonth(year, month, delta) {
  const dt = new Date(Date.UTC(year, month + delta, 1));
  return { year: dt.getUTCFullYear(), month: dt.getUTCMonth() };
}

/** What the click on a day lists: counts per kind and the special dates of that day. */
export function dayEntries(iso, days, specials) {
  const r = indexDays(days).get(iso);
  return {
    day: iso,
    counts: countList(r && r.counts),
    specials: (specials || []).filter((s) => s.day === iso),
  };
}
