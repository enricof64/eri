// SPDX-License-Identifier: MPL-2.0
/**
 * Proposals about people (roadmap C3), the pure part: what the service answers turned into what the screens draw, and the bodies of
 * the writes. No DOM, no fetch (tests/people-proactive.test.mjs). The service keeps ids, kinds, days and states only: a proposal
 * here is «a kind of nudge for a person on a day», and the draft text lives in the notification the person already got.
 */
export const KINDS = ['birthday', 'commitment', 'silence'];
export const CADENCE = { min: 7, max: 365, def: 60 };
export const SNOOZE_DAYS = 7;
/** A proposal still waiting for the person's answer is `sent`; `dismissed` and `snoozed` are answers. */
export const OPEN_STATE = 'sent';
/** Today lists what came in the last two weeks; older ones are in the contact's own page. */
export const TODAY_WINDOW_DAYS = 14;

const int = (v) => (typeof v === 'string' && v.trim() !== '' ? Number(v) : v);
const isInt = (v) => Number.isInteger(v);
const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** This person's entry in the opt-in list, or null when they did not opt this contact in. */
export function entryFor(prefs, id) {
  const e = prefs && prefs.people ? prefs.people[String(id)] : null;
  return e ? { cadence: e.cadence_days, kinds: e.kinds || [...KINDS] } : null;
}

/** Cadence bounds as the service sent them (they may change), falling back to the documented ones. */
export function cadenceLimits(prefs) {
  const c = (prefs && prefs.cadence) || {};
  return { min: c.min || CADENCE.min, max: c.max || CADENCE.max, def: c.default || CADENCE.def };
}

/** The write that opts one contact in (or changes the cadence/kinds): `{people: {id: {cadence_days, kinds}}}`; null when the form is not valid. */
export function optInBody(id, form, prefs) {
  const lim = cadenceLimits(prefs);
  const cadence = int(form.cadence);
  const kinds = KINDS.filter((k) => (Array.isArray(form.kinds) ? form.kinds.includes(k) : false));
  if (!isInt(cadence) || cadence < lim.min || cadence > lim.max || !kinds.length) return null;
  return { people: { [String(id)]: { cadence_days: cadence, kinds } } };
}

/** The write that takes one contact out of the list. */
export const optOutBody = (id) => ({ people: { [String(id)]: null } });

/** The settings form (quiet hours, daily ceiling, birthday lead) as a body; null when a value is outside what the service accepts. */
export function settingsBody(form, prefs) {
  const lim = (prefs && prefs.limits) || {};
  const range = (k, dflt) => ({ min: (lim[k] || dflt).min, max: (lim[k] || dflt).max });
  const mx = range('max_per_day', { min: 1, max: 2 });
  const ld = range('birthday_lead_days', { min: 1, max: 14 });
  const max = int(form.max_per_day);
  const lead = int(form.birthday_lead_days);
  if (!HHMM.test(String(form.quiet_start || '')) || !HHMM.test(String(form.quiet_end || ''))) return null;
  if (!isInt(max) || max < mx.min || max > mx.max || !isInt(lead) || lead < ld.min || lead > ld.max) return null;
  return { quiet_start: form.quiet_start, quiet_end: form.quiet_end, max_per_day: max, birthday_lead_days: lead };
}

/** Proposals of one person, newest first (the service already sends them that way). */
export const forPerson = (rows, id) => (rows || []).filter((r) => String(r.person_id) === String(id));

const ymd = (s) => { const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(s || '')); return m ? Date.UTC(+m[1], +m[2] - 1, +m[3]) : NaN; };

/** What Today shows: open proposals from the last `TODAY_WINDOW_DAYS`, each with the person's name (a person no longer in the list is left out). */
export function todayRows(rows, people, today) {
  const names = new Map((people || []).map((p) => [String(p.id), p.name || p.complete_name || '']));
  const t0 = ymd(today);
  return (rows || []).filter((r) => r.state === OPEN_STATE && names.get(String(r.person_id))
    && (Number.isNaN(t0) || (t0 - ymd(r.day)) / 86400000 <= TODAY_WINDOW_DAYS))
    .map((r) => ({ ...r, name: names.get(String(r.person_id)) }));
}

/** The refusals worth saying in words: the caller is not a person's own session, or the work space is open. */
const codeOf = (err) => String((err && (err.code || err.message)) || '');

export function errorKey(err) {
  const m = codeOf(err);
  if (/^people_proactive\.person_only$/.test(m)) return 'tab.crm.prop_err_person_only';
  if (/^people_proactive\.space_not_allowed$/.test(m)) return 'tab.crm.prop_err_space';
  if (/^people_proactive\.not_found$/.test(m)) return 'tab.crm.prop_err_gone';
  return '';
}

/** The whole feature may be absent (older server, no pim backend): the screens then say nothing. */
export const absent = (err) => !!err && (err.status === 404 || (err.status === 403 && /^people_proactive\.(person_only|space_not_allowed)$/.test(codeOf(err))));
