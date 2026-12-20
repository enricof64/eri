// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Booking, the pure part of the dashboard view (tested in tests/booking.test.mjs): hours text <-> windows,
 * the booking type form -> the API body, small formatters. No DOM, no network.
 */

export const DAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'];
const HHMM = /^([01]\d|2[0-3]):([0-5]\d)$/;

/** «09:00-12:00, 14:00-17:00» -> [['09:00','12:00'],['14:00','17:00']]; null when anything is malformed or overlaps. */
export function parseWindows(text) {
  const s = String(text ?? '').trim();
  if (!s) return [];
  const out = [];
  for (const part of s.split(',')) {
    const m = /^\s*(\d{1,2}):(\d{2})\s*[-–]\s*(\d{1,2}):(\d{2})\s*$/.exec(part);
    if (!m) return null;
    const a = `${m[1].padStart(2, '0')}:${m[2]}`;
    const b = `${m[3].padStart(2, '0')}:${m[4]}`;
    if (!HHMM.test(a) || !HHMM.test(b)) return null;
    if (b !== '00:00' && b <= a) return null;
    out.push([a, b]);
  }
  out.sort((x, y) => (x[0] < y[0] ? -1 : 1));
  for (let i = 1; i < out.length; i++) {
    const prevEnd = out[i - 1][1] === '00:00' ? '23:59' : out[i - 1][1];
    if (out[i][0] < prevEnd) return null;
  }
  return out.length > 6 ? null : out;
}

export const formatWindows = w => (w || []).map(([a, b]) => `${a}-${b}`).join(', ');

/** {mon: '09:00-12:00', ...} (text per day) -> {weekly} for the API, or {error: day}. */
export function weeklyFromText(texts) {
  const weekly = {};
  for (const d of DAYS) {
    const w = parseWindows(texts?.[d] ?? '');
    if (w === null) return { error: d };
    weekly[d] = w;
  }
  return { weekly };
}

export const weeklyToText = weekly => Object.fromEntries(DAYS.map(d => [d, formatWindows(weekly?.[d])]));

const int = (v, lo, hi) => {
  if (v === '' || v === null || v === undefined) return undefined;
  const n = Number(v);
  return Number.isInteger(n) && n >= lo && n <= hi ? n : NaN;
};

/**
 * The type form -> the body for POST/PATCH /v1/booking/types. `form` holds strings and booleans as the inputs give them.
 * Returns {body} or {error: field}. Fields left empty are left out, so the server's defaults (manual confirmation!) apply.
 */
export function typeBody(form) {
  const title = String(form.title ?? '').trim();
  if (!title || title.length > 80) return { error: 'title' };
  const body = { title };
  const nums = [['duration_min', 5, 480], ['buffer_before', 0, 240], ['buffer_after', 0, 240], ['min_notice_min', 0, 86400],
    ['horizon_days', 1, 180], ['step_min', 5, 480], ['max_per_day', 1, 50]];
  for (const [k, lo, hi] of nums) {
    const v = int(form[k], lo, hi);
    if (Number.isNaN(v)) return { error: k };
    if (v !== undefined) body[k] = v;
  }
  for (const k of ['description', 'location_text', 'slug', 'schedule_id']) {
    const v = String(form[k] ?? '').trim();
    if (v) body[k] = v;
  }
  if (form.slug && !/^[a-z0-9][a-z0-9-]{1,38}[a-z0-9]$/.test(String(form.slug).trim())) return { error: 'slug' };
  body.visibility = form.visibility === 'secret' ? 'secret' : 'public';
  body.confirm_mode = form.confirm_mode === 'auto' ? 'auto' : 'manual';          // manual unless the owner chose auto
  body.include_shared = !!form.include_shared;
  body.active = form.active !== false;
  body.title_mode = form.title_mode === 'generic' ? 'generic' : 'named';
  body.sender_account = String(form.sender_account ?? '');                         // '' = no mail
  if (form.write_calendar !== undefined) body.write_calendar = form.write_calendar || null;
  if (form.busy_calendars !== undefined) body.busy_calendars = form.busy_calendars?.length ? form.busy_calendars : null;   // none ticked = the default set, never «nothing blocks»
  const qs = (form.questions ?? []).map(q => ({ label: String(q.label ?? '').trim(), required: !!q.required })).filter(q => q.label);
  if (qs.length > 5) return { error: 'questions' };
  body.questions = qs;
  return { body };
}

/** «owner|name» <-> {owner, name}. */
export const calKey = c => `${c.owner || ''}|${c.name}`;
export const calFromKey = k => {
  const i = k.indexOf('|');
  return { owner: k.slice(0, i), name: k.slice(i + 1) };
};

export const STATUS_TONE = { pending: 'warn', confirming: 'warn', confirmed: 'ok', declined: 'off', cancelled: 'off', expired: 'off', failed: 'bad' };
export const statusTone = s => STATUS_TONE[s] || 'off';

/** «Mon 2026-12-21 09:00» in a zone, without depending on the browser locale for the numbers. */
export function whenText(epoch, tz) {
  try {
    const f = new Intl.DateTimeFormat('en-CA', { timeZone: tz || 'UTC', weekday: 'short', year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' });
    const p = Object.fromEntries(f.formatToParts(new Date(epoch * 1000)).map(x => [x.type, x.value]));
    return `${p.weekday} ${p.year}-${p.month}-${p.day} ${p.hour}:${p.minute}`;
  } catch {
    return new Date(epoch * 1000).toISOString().slice(0, 16).replace('T', ' ');
  }
}

/** Day -> hours text as a short summary line («Mon-Fri 09:00-12:00»). */
export function weeklySummary(weekly) {
  const rows = DAYS.map(d => [d, formatWindows(weekly?.[d])]).filter(([, w]) => w);
  if (!rows.length) return '';
  const groups = [];
  for (const [d, w] of rows) {
    const g = groups[groups.length - 1];
    if (g && g.w === w && DAYS.indexOf(g.to) === DAYS.indexOf(d) - 1) g.to = d;
    else groups.push({ from: d, to: d, w });
  }
  return groups.map(g => `${g.from === g.to ? g.from : `${g.from}-${g.to}`} ${g.w}`).join('; ');
}
