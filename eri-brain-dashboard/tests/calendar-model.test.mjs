// SPDX-License-Identifier: MPL-2.0
// The pure model of the calendar screens: agenda, repeat rule, drag and resize, the invitation safeguard, inbox, tasks. Invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/calendar/model.js';

test('an all-day event ends the day before its exclusive DTEND, and a date without time is local', () => {
  assert.deepEqual(M.daySpan({ start: '2026-12-30', end: '2027-01-02', all_day: true }), ['2026-12-30', '2026-12-31', '2027-01-01']);
  assert.deepEqual(M.daySpan({ start: '2026-12-24T10:00', end: '2026-12-24T11:00' }), ['2026-12-24']);
  assert.deepEqual(M.daySpan({ start: 'nonsense' }), []);
  assert.equal(M.isoDate(M.parseCalDate('2026-07-30')), '2026-07-30');
});

const EVS = [
  { uid: 'a', calendar: 'Personal', summary: 'Dentist', start: '2026-12-24T09:00', end: '2026-12-24T10:00' },
  { uid: 'b', calendar: 'Family', summary: 'Trip', start: '2026-12-24', end: '2026-12-26', all_day: true },
  { uid: 'c', calendar: 'Personal', summary: 'Run', start: '2026-12-26T08:00', end: '2026-12-26T09:00' },
  { uid: 'd', calendar: 'Personal', summary: 'Far away', start: '2027-02-01T08:00', end: '2027-02-01T09:00' },
  { uid: 'e', calendar: 'Hidden', summary: 'Secret', start: '2026-12-24T07:00', end: '2026-12-24T08:00' },
];

test('agenda: only days with something, all-day first then by time, a multi-day event on each day, hidden calendars and far events out', () => {
  const v = M.agendaView(EVS, '2026-12-24', 30, new Set(['Hidden']));
  assert.deepEqual(v.map((g) => g.day), ['2026-12-24', '2026-12-25', '2026-12-26']);
  assert.deepEqual(v[0].items.map((e) => e.uid), ['b', 'a']);
  assert.deepEqual(v[1].items.map((e) => e.uid), ['b']);
  assert.deepEqual(v[2].items.map((e) => e.uid), ['c']);
  assert.deepEqual(M.agendaView([], '2026-12-24', 30), []);
});

test('legend: every calendar the person can see, derived and read-only marked, hidden ones kept', () => {
  const cals = [{ name: 'Personal', writable: true }, { name: 'Birthdays (from contacts)', writable: false, read_only_reason: 'derived' }, { name: 'Council', writable: false, read_only_reason: 'subscribed' }];
  const l = M.legendItems(cals, [{ calendar: 'Shared by Bea' }], new Set(['Council', 'Gone']));
  assert.deepEqual(l.map((x) => [x.name, x.on, x.derived, x.writable]), [['Birthdays (from contacts)', true, true, false], ['Council', false, false, false], ['Gone', false, false, true], ['Personal', true, false, true], ['Shared by Bea', true, false, true]]);
  assert.equal(M.isDerived(cals[1]), true);
  assert.equal(M.isWritable(M.calendarOf(cals, 'Council')), false);
  assert.equal(M.isWritable(null), false);
});

test('repeat rule: only what the service understands, count wins over until, a weekly rule keeps its days in week order', () => {
  assert.equal(M.buildRrule({ freq: '' }), '');
  assert.equal(M.buildRrule({ freq: 'HOURLY' }), '');
  assert.equal(M.buildRrule({ freq: 'DAILY', interval: 1 }), 'FREQ=DAILY');
  assert.equal(M.buildRrule({ freq: 'WEEKLY', interval: 2, days: ['FR', 'MO', 'XX'], count: 10, until: '2027-01-01' }), 'FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,FR;COUNT=10');
  assert.equal(M.buildRrule({ freq: 'MONTHLY', until: '2027-06-30' }), 'FREQ=MONTHLY;UNTIL=20270630');
  assert.equal(M.buildRrule({ freq: 'YEARLY', interval: 500, count: 0, until: 'x' }), 'FREQ=YEARLY');
  assert.equal(M.weekdayOf('2026-12-24'), 'TH');
});

const EV = { uid: 'a', calendar: 'Personal', summary: 'Dentist', start: '2026-12-24T09:00', end: '2026-12-24T10:00' };

test('drag: pixels to snapped minutes and whole day columns; move shifts both ends, resize only the end and never below one step', () => {
  assert.deepEqual(M.dragDelta({ dx: 130, dy: 25, hourPx: 48, colW: 120, mode: 'move' }), { mode: 'move', minutes: 30, days: 1 });
  assert.deepEqual(M.dragDelta({ dx: 500, dy: 12, hourPx: 48, colW: 120, mode: 'resize' }), { mode: 'resize', minutes: 15, days: 0 });
  assert.deepEqual(M.dragApply(EV, { mode: 'move', minutes: 30, days: 1 }), { start: '2026-12-25T09:30', end: '2026-12-25T10:30' });
  assert.deepEqual(M.dragApply(EV, { mode: 'move', minutes: -600, days: 0 }), { start: '2026-12-23T23:00', end: '2026-12-24T00:00' });
  assert.deepEqual(M.dragApply(EV, { mode: 'resize', minutes: 45 }), { start: '2026-12-24T09:00', end: '2026-12-24T10:45' });
  assert.deepEqual(M.dragApply(EV, { mode: 'resize', minutes: -120 }), { start: '2026-12-24T09:00', end: '2026-12-24T09:15' });
  assert.equal(M.dragApply(EV, { mode: 'move', minutes: 0, days: 0 }), null, 'no change, no write');
});

test('keyboard: Alt + arrows, Shift resizes, anything without Alt is left alone', () => {
  assert.deepEqual(M.keyDelta({ altKey: true, key: 'ArrowDown' }), { mode: 'move', minutes: 15, days: 0 });
  assert.deepEqual(M.keyDelta({ altKey: true, shiftKey: true, key: 'ArrowUp' }), { mode: 'resize', minutes: -15, days: 0 });
  assert.deepEqual(M.keyDelta({ altKey: true, key: 'ArrowRight' }), { mode: 'move', minutes: 0, days: 1 });
  assert.equal(M.keyDelta({ altKey: true, shiftKey: true, key: 'ArrowRight' }), null);
  assert.equal(M.keyDelta({ key: 'ArrowDown' }), null);
});

test('canDrag: timed, writable, not derived, and one occurrence of a repeating event only when the server edits one occurrence', () => {
  const cals = [{ name: 'Personal', writable: true }, { name: 'Council', writable: false }];
  const caps = { occurrence_edit: true, series_scopes: ['all', 'this'] };
  assert.equal(M.canDrag(EV, cals, [EV]), true);
  assert.equal(M.canDrag({ ...EV, all_day: true }, cals, [EV]), false);
  assert.equal(M.canDrag({ ...EV, calendar: 'Council' }, cals, [EV]), false);
  assert.equal(M.canDrag({ ...EV, uid: 'birthday-7' }, cals, []), false);
  assert.equal(M.canDrag(null, cals, []), false);
  // a repeating event, told apart by the server's flag or (an older server) by the same uid twice
  const occ = { ...EV, recurring: true, recurrence_id: '2026-12-24T09:00:00Z' };
  const twin = [EV, { ...EV, start: '2026-12-31T09:00', recurrence_id: '2026-12-31T09:00:00Z' }];
  for (const [ev, list] of [[occ, [occ]], [{ ...twin[0], recurrence_id: 'x' }, twin]]) {
    assert.equal(M.canDrag(ev, cals, list), false, 'no capability read: the change would hit them all');
    assert.equal(M.canDrag(ev, cals, list, {}), false);
    assert.equal(M.canDrag(ev, cals, list, { occurrence_edit: true }), false, 'the scope must be declared too');
    assert.equal(M.canDrag(ev, cals, list, { occurrence_edit: false, series_scopes: ['all', 'this'] }), false);
    assert.equal(M.canDrag(ev, cals, list, caps), true);
  }
  assert.equal(M.canDrag({ ...occ, recurrence_id: undefined }, cals, [occ], caps), false, 'an occurrence the server cannot name is not draggable');
  assert.equal(M.canDrag(occ, cals, [occ], { occurrence_edit: true, series_scopes: ['all'] }), false);
  assert.equal(M.canDrag(EV, cals, [EV], caps), true, 'a single event never needed it');
});

test('moveBody: one occurrence is written as that occurrence, a single event as itself, guests are told only when the person agreed', () => {
  const change = { start: '2026-12-24T10:00', end: '2026-12-24T11:00' };
  assert.deepEqual(M.moveBody(EV, change, { user: 'ada', events: [EV] }), { ...change, all_day: false, user_id: 'ada' });
  const occ = { ...EV, recurring: true, recurrence_id: '2026-12-24T09:00:00Z' };
  assert.deepEqual(M.moveBody(occ, change, { user: 'ada', events: [occ] }), { ...change, all_day: false, user_id: 'ada', scope: 'this', recurrence_id: '2026-12-24T09:00:00Z' });
  assert.equal(M.moveBody(EV, change, { user: 'ada', guestsTold: true }).send_invitations, true);
  assert.equal('send_invitations' in M.moveBody(EV, change, { user: 'ada' }), false);
});

test('sendsOnSave: only what the screen said would send', () => {
  for (const g of [['a@x.example'], []]) {
    assert.equal(M.sendsOnSave(M.inviteSummary({ guests: g, existing: false })), g.length > 0);
  }
  assert.equal(M.sendsOnSave(M.inviteSummary({ guests: ['a@x.example'], existing: true, had: ['a@x.example'] })), true, 'an update');
  assert.equal(M.sendsOnSave(M.inviteSummary({ guests: [], existing: true, had: ['a@x.example'] })), true, 'a removed guest is told');
  assert.equal(M.sendsOnSave(M.inviteSummary({ guests: [], linked: [{ id: 4 }] })), false, 'a linked person is never a message');
  assert.equal(M.sendsOnSave(null), false);
});

test('guests: addresses lower-cased once, what is not an address is reported and never sent', () => {
  const g = M.parseGuests('Elia@Kestrel.example, hana@kestrel.example; elia@kestrel.example  not-an-address <x@y>');
  assert.deepEqual(g.ok, ['elia@kestrel.example', 'hana@kestrel.example']);
  assert.deepEqual(g.bad, ['not-an-address', '<x@y>']);
  assert.deepEqual(M.parseGuests(''), { ok: [], bad: [] });
});

test('the invitation safeguard says what saving will do: nothing, linked only, send, or update', () => {
  assert.equal(M.inviteSummary({}).mode, 'none');
  const linked = [{ id: 4, name: 'Dora Moretti' }];
  const l = M.inviteSummary({ linked });
  assert.equal(l.mode, 'linked_only'); assert.deepEqual(l.send, [], 'a linked person is never a recipient'); assert.equal(l.count, 0);
  const s = M.inviteSummary({ guests: ['a@x.example', 'b@x.example'], linked });
  assert.equal(s.mode, 'send'); assert.equal(s.count, 2); assert.deepEqual(s.linked, linked);
  assert.equal(M.inviteSummary({ guests: ['a@x.example'], existing: true, had: ['a@x.example'] }).mode, 'update');
  assert.equal(M.inviteSummary({ guests: ['c@x.example'], existing: true, had: [] }).mode, 'send', 'a new guest on an old event is an invitation');
  const rm = M.inviteSummary({ guests: [], existing: true, had: ['a@x.example'] });
  assert.equal(rm.mode, 'removed'); assert.deepEqual(rm.removed, ['a@x.example'], 'a guest taken off is told');
});

test('inbox: new items only, newest first, a cancellation is its own kind; iCalendar starts become ISO', () => {
  const v = M.inboxView([
    { id: 1, method: 'REQUEST', status: 'new', received_at: '2026-12-24T08:00:00Z' }, { id: 2, method: 'CANCEL', status: 'new', received_at: '2026-12-24T09:00:00Z' },
    { id: 3, method: 'REQUEST', status: 'dismissed', received_at: '2026-12-24T10:00:00Z' }]);
  assert.deepEqual(v.map((i) => [i.id, i.kind]), [[2, 'cancel'], [1, 'invite']]);
  assert.equal(M.icsStart('20261230T150000Z'), '2026-12-30T15:00');
  assert.equal(M.icsStart('20261230'), '2026-12-30');
  assert.equal(M.icsStart('x'), '');
});

test('tasks pane: overdue and the shown days first, undated after, done ones never', () => {
  const tasks = [{ ref: 'a', title: 'Late', due: '2026-12-20' }, { ref: 'b', title: 'Now', due: '2026-12-26' }, { ref: 'c', title: 'Next month', due: '2027-01-30' },
    { ref: 'd', title: 'Someday' }, { ref: 'e', title: 'Done', due: '2026-12-25', done: true }];
  const v = M.tasksView(tasks, '2026-12-24', '2026-12-21', '2026-12-28');
  assert.deepEqual(v.dated.map((t) => [t.ref, t.overdue]), [['a', true], ['b', false]]);
  assert.deepEqual(v.undated.map((t) => t.ref), ['d']);
  assert.equal(v.total, 4);
});

test('demo: it declares the occurrence edit, and an edit of one occurrence leaves the other alone', async () => {
  const { demoSource } = await import('../js/calendar/source.js');
  const src = demoSource({ today: '2026-12-24' });
  assert.equal(M.canEditOccurrence((await src.calendars()).capabilities), true);
  assert.equal(M.canEditOccurrence({}), false);
  assert.equal(M.canEditOccurrence(undefined), false);
  const { events } = await src.events({ start: '2026-12-01', end: '2027-02-01' });
  const runs = events.filter((e) => e.summary === 'Weekly run');
  assert.equal(runs.length, 2);
  assert.ok(runs.every((e) => e.recurring && e.recurrence_id));
  await src.updateEvent(runs[1].uid, { scope: 'this', recurrence_id: runs[1].recurrence_id, summary: 'Weekly run (rest)', user_id: 'ada' });
  const after = (await src.events({ start: '2026-12-01', end: '2027-02-01' })).events.filter((e) => e.uid === runs[0].uid);
  assert.deepEqual(after.map((e) => e.summary).sort(), ['Weekly run', 'Weekly run (rest)']);
  await assert.rejects(() => src.updateEvent(runs[0].uid, { scope: 'this', recurrence_id: 'no-such', summary: 'x' }), { status: 404 });
});
