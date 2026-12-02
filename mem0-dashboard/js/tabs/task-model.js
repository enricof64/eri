// SPDX-License-Identifier: AGPL-3.0-only
/**
 * Task — the pure rules of the redesign (DESIGN.md §4 «Task»), tested in
 * tests/task-model.test.mjs. No imports, no DOM.
 *
 * Quick add reads a line typed in plain words and shows what it understood
 * as chips before anything is saved:
 *   «Chiamare il commercialista domani alle 15 #lavoro !»
 *   → title «Chiamare il commercialista», due tomorrow 15:00, list «Lavoro»,
 *     priority high.
 * Recognised (Italian and English): oggi/today, domani/tomorrow,
 * dopodomani, a weekday name (the next one), «alle 15», «alle 9:30»,
 * «15:30», «at 3pm»; `#name` picks a list whose name starts with it (an
 * unknown #name stays in the title); a word of `!` marks it important (high
 * priority). Anything else stays in the title: nothing is guessed.
 */

const WEEKDAYS = {
  domenica: 0, lunedi: 1, lunedì: 1, martedi: 2, martedì: 2, mercoledi: 3, mercoledì: 3,
  giovedi: 4, giovedì: 4, venerdi: 5, venerdì: 5, sabato: 6,
  sunday: 0, monday: 1, tuesday: 2, wednesday: 3, thursday: 4, friday: 5, saturday: 6,
};

const pad = n => String(n).padStart(2, '0');
export const isoDate = x => `${x.getFullYear()}-${pad(x.getMonth() + 1)}-${pad(x.getDate())}`;

function addDays(today, n) {
  const x = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  x.setDate(x.getDate() + n);
  return x;
}

/**
 * `{title, date, time, listId, listName, priority}` from a typed line.
 * `lists`: [{id, name}] (writable lists). `today`: a Date.
 */
export function parseQuick(text, lists, today) {
  let s = ` ${String(text || '').replace(/\s+/g, ' ')} `;
  const out = { title: '', date: '', time: '', listId: '', listName: '', priority: 0 };
  const take = re => {
    const m = s.match(re);
    if (m) s = s.replace(m[0], ' ');
    return m;
  };
  // priority: a word made of «!» marks the task as important (high)
  let m = take(/\s(!{1,3})(?=\s)/);
  if (m) out.priority = 3;
  // #list (prefix match, case-insensitive)
  m = take(/\s#([\p{L}\p{N}_-]+)(?=\s)/u);
  if (m) {
    const q = m[1].toLowerCase();
    const hit = (lists || []).find(l => String(l.name || '').toLowerCase() === q)
      || (lists || []).find(l => String(l.name || '').toLowerCase().startsWith(q));
    if (hit) { out.listId = String(hit.id); out.listName = hit.name; } else s = s + ` #${m[1]} `;
  }
  // time: «alle 15», «alle 9:30», «at 3pm», «15:30»
  m = take(/\s(?:alle|at|ore)\s+(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?(?=\s)/i);
  if (!m) m = take(/\s(\d{1,2})[:.](\d{2})(?=\s)/);
  if (m) {
    let h = Number(m[1]);
    const min = Number(m[2] || 0);
    const ap = (m[3] || '').toLowerCase();
    if (ap === 'pm' && h < 12) h += 12;
    if (ap === 'am' && h === 12) h = 0;
    if (h <= 23 && min <= 59) out.time = `${pad(h)}:${pad(min)}`;
  }
  // date
  if ((m = take(/\s(dopodomani|day after tomorrow)(?=\s)/i))) out.date = isoDate(addDays(today, 2));
  else if ((m = take(/\s(domani|tomorrow)(?=\s)/i))) out.date = isoDate(addDays(today, 1));
  else if ((m = take(/\s(oggi|today|stasera|tonight)(?=\s)/i))) out.date = isoDate(today);
  else {
    const names = Object.keys(WEEKDAYS).join('|');
    m = take(new RegExp(`\\s(?:(?:on|di|il)\\s+)?(${names})(?=\\s)`, 'i'));
    if (m) {
      const want = WEEKDAYS[m[1].toLowerCase()];
      let delta = (want - today.getDay() + 7) % 7;
      if (delta === 0) delta = 7;               // «lunedì» said on a Monday = next week
      out.date = isoDate(addDays(today, delta));
    }
  }
  if (out.time && !out.date) out.date = isoDate(today);
  out.title = s.replace(/\s+/g, ' ').trim();
  return out;
}

/**
 * The `due` the task store takes: a day, or a local time with its offset
 * (SPEC §36.2: «all day» and «at a time» are kept apart).
 */
export function dueValue(date, time, offsetMinutes) {
  if (!date) return '';
  if (!time) return date;
  const off = -offsetMinutes;                    // getTimezoneOffset() is UTC − local
  const sign = off >= 0 ? '+' : '-';
  const a = Math.abs(off);
  return `${date}T${time}:00${sign}${pad(Math.floor(a / 60))}:${pad(a % 60)}`;
}

/**
 * The groups of the design, in reading order: IN RITARDO, OGGI, PROSSIMI,
 * SENZA DATA. Upcoming tasks — this week and later — are one group: a task
 * due in two months must never disappear from the page.
 */
export const GROUPS = ['overdue', 'today', 'next', 'none'];

export function groupOf(dueIso, todayIso) {
  if (!dueIso) return 'none';
  if (dueIso < todayIso) return 'overdue';
  if (dueIso === todayIso) return 'today';
  return 'next';
}

/** Open tasks per list id, for the lists column. */
export function countByList(tasks) {
  const out = {};
  for (const tk of tasks || []) {
    const k = String(tk.list_id ?? '');
    out[k] = (out[k] || 0) + 1;
  }
  return out;
}

/* ── «Tasks + tickets» (GET /api/v1/items): the same union as ERI Task's «All» ─────────────── */

export const ITEM_DUES = ['overdue', 'today', 'week', 'none'];
export const ITEM_WHO = ['me', 'none'];

/** The query string of the items list; empty filters are left out (the server defaults apply). */
export function itemsQuery(f, user) {
  const q = new URLSearchParams();
  if (user) q.set('user_id', user);
  if (f?.type === 'task' || f?.type === 'ticket') q.set('type', f.type);
  if (f?.project) q.set('project', f.project);
  if (ITEM_DUES.includes(f?.due)) q.set('due', f.due);
  if (ITEM_WHO.includes(f?.who)) q.set('assignee', f.who);
  return q.toString();
}

/** Whether a project can hold tickets (a base project has only tasks); unknown = yes (never hide on a guess). */
export function ticketsPossible(projects, projectId) {
  if (!projectId) return true;
  const p = (projects || []).find(x => x.id === projectId);
  return p ? p.capabilities?.tickets !== false : true;
}

/** A ticket opens in the work area; a task opens in the edit modal. Anything else is not clickable. */
export function itemTarget(it) {
  if (it?.type === 'task' && /^task:[0-9a-f]{6}$/.test(it.id || '')) return { kind: 'task', ref: it.id.slice(5) };
  const m = /^ticket:([A-Za-z0-9_-]{1,64})$/.exec(it?.id || '');
  if (it?.type === 'ticket' && m && it.space_id) return { kind: 'ticket', ref: m[1], sid: it.space_id };
  return null;
}
