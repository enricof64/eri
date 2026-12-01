// SPDX-License-Identifier: AGPL-3.0-only
/**
 * ERI Agenda panel — pure helpers (no DOM): the morning brief's preferences
 * between the API (`GET`/`PUT /v1/agenda/prefs`, SPEC brain-assist §35) and
 * the form. The DOM side is `openAgendaPanel` in js/chat/automation-ui.js.
 */
import { DAYS } from './automation.js';

// Same order as the server (assist/agenda/prefs.py SECTIONS).
export const SECTIONS = ['events', 'work', 'tasks', 'weather', 'dinner', 'shopping', 'mail', 'reminders', 'sleep'];
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** API prefs -> form values (days as mon…sun keys). */
export function formFromPrefs(p) {
  const d = p || {};
  return {
    enabled: d.enabled === true,
    time: d.time || '08:30',
    days: (Array.isArray(d.days) ? d.days : [0, 1, 2, 3, 4, 5, 6]).map(i => DAYS[i]).filter(Boolean),
    sections: Array.isArray(d.sections) ? SECTIONS.filter(s => d.sections.includes(s)) : [...SECTIONS],
    phone_calendar: d.phone_calendar === true,
  };
}

/**
 * Form values -> `{ body }` for PUT /v1/agenda/prefs, or `{ error }` naming
 * the faulty field (`time`, `days`, `sections`). `window` = {from, to}.
 */
export function bodyFromForm(f, window) {
  const time = String(f.time || '').trim();
  if (!HHMM.test(time)) return { error: 'time' };
  const w = window || { from: '06:00', to: '11:00' };
  if (time < w.from || time > w.to) return { error: 'time' };
  const days = DAYS.map((k, i) => ((f.days || []).includes(k) ? i : -1)).filter(i => i >= 0);
  if (f.enabled && !days.length) return { error: 'days' };
  const sections = SECTIONS.filter(s => (f.sections || []).includes(s));
  if (f.enabled && !sections.length) return { error: 'sections' };
  return { body: { enabled: !!f.enabled, time, days, sections, phone_calendar: !!f.phone_calendar } };
}

/**
 * What the server holds from the phone: `{ key, vars }` for t(). Never the
 * events themselves — the API does not return them.
 */
export function phoneStatus(phone, fmtTime) {
  if (!phone || !phone.present) return { key: 'tab.chat.agenda.phone_none', vars: {} };
  return { key: 'tab.chat.agenda.phone_held',
    vars: { n: phone.count || 0, until: fmtTime ? fmtTime(phone.expires_at) : String(phone.expires_at) } };
}
