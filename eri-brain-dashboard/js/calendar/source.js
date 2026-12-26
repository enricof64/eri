// SPDX-License-Identifier: MPL-2.0
/**
 * The data SOURCE of the calendar screens beside the events themselves (which the tab reads with its own calls): the invitation inbox,
 * the tasks pane, the people to link, and, for the demo, the whole calendar. Two backends, one interface:
 *
 *   · live: `/v1/pim/sched/inbox` (what arrived by mail), `/v1/tasks/`, `/v1/crm/contacts`. A call that is off answers a 404 and the
 *     pane does not appear.
 *   · demo: invented events, in memory, only on localhost with `?cal-demo=1`.
 *
 * `call(path, opts)` is injected so tests need no network.
 */
import { isoDate, parseCalDate } from './model.js';

export function demoAllowed(loc = (typeof location !== 'undefined' ? location : null)) {
  if (!loc) return false;
  return /^(localhost|127\.0\.0\.1|\[::1\])$/.test(loc.hostname) && /[?&]cal-demo=1\b/.test(loc.search || '');
}

const qs = (o) => { const p = new URLSearchParams(); for (const [k, v] of Object.entries(o)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v)); const s = p.toString(); return s ? `?${s}` : ''; };

export function liveSource({ call, user }) {
  return {
    mode: 'live',
    inbox: () => call(`/v1/pim/sched/inbox${qs({ user_id: user() })}`),
    accept: (id) => call(`/v1/pim/sched/inbox/${encodeURIComponent(id)}/accept${qs({ user_id: user() })}`, { method: 'POST', body: { user_id: user() } }),
    dismiss: (id) => call(`/v1/pim/sched/inbox/${encodeURIComponent(id)}/dismiss${qs({ user_id: user() })}`, { method: 'POST', body: { user_id: user() } }),
    tasks: () => call(`/v1/tasks/${qs({ done: 'false', user_id: user() })}`),
    completeTask: (ref) => call(`/v1/tasks/${encodeURIComponent(ref)}`, { method: 'PATCH', body: { done: true, user_id: user() } }),
    people: () => call(`/v1/crm/contacts${qs({ user_id: user() })}`),
  };
}

const at = (iso, day, hhmm) => `${iso(day)}T${hhmm}`;

export function demoSource({ today = isoDate(new Date()) } = {}) {
  const base = parseCalDate(today);
  const day = (n) => { const d = new Date(base); d.setDate(d.getDate() + n); return d; };
  const iso = isoDate;
  const monday = day(-((base.getDay() + 6) % 7));
  const wd = (n) => new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + n);
  const calendars = [
    { name: 'Personal', owner: 'ada', writable: true, read_only_reason: null },
    { name: 'Family', owner: 'ada', writable: true, read_only_reason: null },
    { name: 'Studio Fjord', owner: 'ada', writable: true, read_only_reason: null },
    { name: 'Town council (subscribed)', owner: 'ada', writable: false, read_only_reason: 'subscribed' },
    { name: 'Birthdays (from contacts)', owner: 'ada', writable: false, read_only_reason: 'derived' },
  ];
  let seq = 0;
  const ev = (calendar, summary, start, end, extra = {}) => ({ uid: `demo-${++seq}`, calendar, summary, start, end, all_day: false, location: '', description: '', transparent: false, owner: 'ada', ...extra });
  let events = [
    ev('Personal', 'Dentist', at(iso, wd(0), '09:00'), at(iso, wd(0), '10:00'), { location: 'Rue des Lilas' }),
    ev('Studio Fjord', 'Illustration review', at(iso, wd(1), '10:30'), at(iso, wd(1), '12:00'), { attendees: [{ email: 'elia@kestrel.example', status: 'accepted' }, { email: 'hana@kestrel.example', status: 'needs-action' }], linked_people: [] }),
    ev('Studio Fjord', 'Standup', at(iso, wd(1), '11:00'), at(iso, wd(1), '11:30')),
    ev('Family', 'Lunch with Dora', at(iso, wd(2), '12:30'), at(iso, wd(2), '14:00'), { linked_people: [{ id: 4, name: 'Dora Moretti' }], attendees: [] }),
    ev('Family', 'School trip', iso(wd(3)), iso(wd(4)), { all_day: true, transparent: true }),
    ev('Personal', 'Pottery class', at(iso, wd(3), '18:30'), at(iso, wd(3), '20:00')),
    ev('Town council (subscribed)', 'Bin collection', iso(wd(2)), iso(wd(3)), { all_day: true, transparent: true }),
    ev('Birthdays (from contacts)', 'Birthday: Fiona Marchetti', iso(wd(4)), iso(wd(5)), { uid: 'birthday-7', all_day: true, transparent: true }),
    ev('Personal', 'Weekly run', at(iso, wd(5), '08:00'), at(iso, wd(5), '09:00'), { uid: 'demo-9', recurring: true, rrule: 'FREQ=WEEKLY;COUNT=2', recurrence_id: `${iso(wd(5))}T08:00` }),
    ev('Personal', 'Weekly run', at(iso, wd(12), '08:00'), at(iso, wd(12), '09:00'), { uid: 'demo-9', recurring: true, rrule: 'FREQ=WEEKLY;COUNT=2', recurrence_id: `${iso(wd(12))}T08:00` }),   // the same uid: one repeating event, two occurrences
  ];
  let inbox = [
    { id: 1, uid: 'inv-1', method: 'REQUEST', sender: 'hana@kestrel.example', status: 'new', received_at: `${today}T08:10:00Z`, organizer_is_sender: true, component: 'VEVENT', title: 'Rooftop planning', start: `${iso(day(9)).replace(/-/g, '')}T150000Z` },
    { id: 2, uid: 'inv-2', method: 'CANCEL', sender: 'elia@kestrel.example', status: 'new', received_at: `${today}T07:40:00Z`, organizer_is_sender: true, component: 'VEVENT', title: 'Portfolio coffee', start: `${iso(day(3)).replace(/-/g, '')}T090000Z` },
    { id: 3, uid: 'inv-3', method: 'REQUEST', sender: 'stranger@mailer.example', status: 'new', received_at: `${today}T06:00:00Z`, organizer_is_sender: false, component: 'VEVENT', title: 'Exclusive offer webinar', start: `${iso(day(12)).replace(/-/g, '')}T170000Z` },
  ];
  let tasks = [
    { ref: 'a1b2c3', title: 'Send invoice to Kestrel Labs', due: iso(day(-1)), done: false },
    { ref: 'a1b2c4', title: 'Buy clay for Thursday', due: iso(wd(3)), done: false },
    { ref: 'a1b2c5', title: 'Renew library card', due: null, done: false },
  ];
  return {
    mode: 'demo',
    today,
    calendars: async () => ({ calendars, capabilities: { guests: true, series_scopes: ['all', 'this'], occurrence_edit: true } }),
    events: async ({ start, end }) => ({ events: events.filter((e) => String(e.end || e.start).slice(0, 10) >= start.slice(0, 10) && String(e.start).slice(0, 10) < end.slice(0, 10)) }),
    createEvent: async (b) => { const e = ev(b.calendar || 'Personal', b.summary, b.start, b.end || b.start, { all_day: !!b.all_day, location: b.location || '', description: b.description || '', transparent: !!b.transparent, rrule: b.rrule || '', attendees: b.attendees || [], linked_people: b.linked_people || [] }); events.push(e); return e; },
    updateEvent: async (uid, b) => {
      // `scope: "this"` edits ONE occurrence of a repeating event, found by the id the list printed
      const { scope, recurrence_id: rid, send_invitations: _s, user_id: _u, ...fields } = b;
      const e = events.find((x) => x.uid === uid && (scope !== 'this' || x.recurrence_id === rid));
      if (!e) throw Object.assign(new Error('not found'), { status: 404 });
      Object.assign(e, fields); return e;
    },
    deleteEvent: async (uid) => { events = events.filter((x) => x.uid !== uid); return { deleted: uid }; },
    inbox: async () => ({ items: inbox.filter((i) => i.status === 'new') }),
    accept: async (id) => { const i = inbox.find((x) => x.id === Number(id)); if (!i) throw Object.assign(new Error('inbox item not found'), { status: 404 }); i.status = 'accepted'; if (i.method === 'REQUEST') events.push(ev('Personal', i.title, `${i.start.slice(0, 4)}-${i.start.slice(4, 6)}-${i.start.slice(6, 8)}T15:00`, `${i.start.slice(0, 4)}-${i.start.slice(4, 6)}-${i.start.slice(6, 8)}T16:00`)); return { accepted: i.id, sent: 0 }; },
    dismiss: async (id) => { const i = inbox.find((x) => x.id === Number(id)); if (!i) throw Object.assign(new Error('inbox item not found'), { status: 404 }); i.status = 'dismissed'; return { dismissed: i.id }; },
    tasks: async () => ({ configured: true, tasks: tasks.filter((t) => !t.done) }),
    completeTask: async (ref) => { const t = tasks.find((x) => x.ref === ref); if (t) t.done = true; return t || {}; },
    people: async () => ({ contacts: [{ id: 4, name: 'Dora Moretti' }, { id: 6, name: 'Elia Rossi' }, { id: 7, name: 'Fiona Marchetti' }, { id: 9, name: 'Hana Okafor' }] }),
  };
}

export function createSource({ demo = false, call, user = () => '' } = {}) { return demo ? demoSource() : liveSource({ call, user }); }
