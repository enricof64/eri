// SPDX-License-Identifier: MPL-2.0
// The calendar's extra screens drawn with the real catalogs in both languages, escaped and labelled, the invitation safeguard explicit;
// the demo and live sources; drag and keys on a fake grid. Invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { calH } from './_calendar-h.mjs';
import { flatCatalog } from './_mail-app-h.mjs';
import * as V from '../js/calendar/views.js';
import * as M from '../js/calendar/model.js';
import { demoSource, liveSource, demoAllowed } from '../js/calendar/source.js';
import { attachDrag } from '../js/calendar/drag.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const TODAY = '2026-12-24';
const tone = (n) => `cal-c${n.length % 5}`;

async function world() {
  const s = demoSource({ today: TODAY });
  const events = (await s.events({ start: '2026-12-21T00:00', end: '2026-12-28T00:00' })).events;
  return { s, events, calendars: (await s.calendars()).calendars };
}

for (const lang of ['en', 'it']) {
  test(`every calendar screen draws in ${lang} with the real catalog`, async () => {
    const h = calH(lang);
    const w = await world();
    V.agendaHtml(h, { groups: M.agendaView(w.events, TODAY, 30), tone, today: TODAY });
    V.agendaHtml(h, { groups: [], tone, today: TODAY });
    V.legendHtml(h, M.legendItems(w.calendars, w.events, new Set(['Family'])), tone);
    V.inboxHtml(h, { items: M.inboxView((await w.s.inbox()).items), busy: 1, error: 'x' });
    V.inboxHtml(h, { items: [], error: '' });
    V.tasksHtml(h, { view: M.tasksView((await w.s.tasks()).tasks, TODAY, '2026-12-21', '2026-12-28') });
    V.recurrenceHtml(h, { existing: false, transparent: true, freq: 'WEEKLY', interval: 2, days: ['MO'], until: '', count: '' });
    V.recurrenceHtml(h, { existing: true, transparent: false });
    for (const g of [{ guests: [], linked: [] }, { guests: [], linked: [{ id: 4, name: 'Dora' }] }, { guests: ['a@x.example'], linked: [] }, { guests: ['a@x.example'], linked: [{ id: 4, name: 'Dora' }], existing: true, had: ['a@x.example'] }, { guests: [], existing: true, had: ['a@x.example'] }]) {
      V.peopleFieldsHtml(h, { guests: g.guests.join(', '), linked: g.linked || [], people: [{ id: 4, name: 'Dora' }, { id: 6, name: 'Elia' }], bad: ['oops'], summary: M.inviteSummary(g) });
    }
    V.readOnlyHtml(h, w.events[0], true);
    V.readOnlyHtml(h, w.events[0], false);
  });
}

test('the safeguard is said out loud: quiet when nothing is sent, loud when it is, and a linked person is never in the list of recipients', () => {
  const h = calH();
  const dora = [{ id: 4, name: 'Dora Moretti' }];
  const none = V.inviteStatusHtml(h, M.inviteSummary({}));
  assert.match(none, /No invitations will be sent\./); assert.match(none, /is-quiet/);
  const lk = V.inviteStatusHtml(h, M.inviteSummary({ linked: dora }));
  assert.match(lk, /No invitations will be sent\./); assert.match(lk, /Dora Moretti is only linked to the event\./);
  const send = V.inviteStatusHtml(h, M.inviteSummary({ guests: ['elia@kestrel.example', 'hana@kestrel.example'], linked: dora }));
  assert.match(send, /Invitations will be sent to 2 guests when you save:/); assert.match(send, /is-sending/);
  assert.match(send, /elia@kestrel\.example, hana@kestrel\.example/);
  assert.match(send, /Linked, not invited: Dora Moretti\./);
  assert.ok(!/Dora/.test(send.split('Linked, not invited')[0]), 'Dora is not in the sentence about who gets mail');
  assert.match(V.inviteStatusHtml(h, M.inviteSummary({ guests: ['a@x.example'] })), /An invitation will be sent to 1 guest/);
  assert.match(V.inviteStatusHtml(h, M.inviteSummary({ guests: ['a@x.example'], existing: true, had: ['a@x.example'] })), /An update will be sent to 1 guest/);
  assert.match(V.inviteStatusHtml(h, M.inviteSummary({ existing: true, had: ['a@x.example', 'b@x.example'] })), /2 removed guests will be told/);
  assert.match(V.inviteStatusHtml(calH('it'), M.inviteSummary({ guests: ['a@x.example'] })), /Verrà inviato un invito/);
});

test('the guests box announces its status to a screen reader, a linked person can be unlinked by name', () => {
  const h = calH();
  const html = V.peopleFieldsHtml(h, { guests: '', linked: [{ id: 4, name: 'Dora' }], people: [{ id: 4, name: 'Dora' }, { id: 6, name: 'Elia' }], bad: [], summary: M.inviteSummary({ linked: [{ id: 4, name: 'Dora' }] }) });
  assert.match(html, /aria-describedby="ev-invite-status"/);
  assert.match(html, /id="ev-invite-status"><p class="cal-invite[^"]*" role="status"/);
  assert.match(html, /aria-label="Unlink Dora"/);
  assert.ok(!html.includes('<option value="4">'), 'a person already linked is not offered again');
  assert.match(html, /<option value="6">Elia<\/option>/);
});

test('the inbox: an invitation, a cancellation, a sender who is not the organizer; accepting says nothing is sent back', async () => {
  const h = calH();
  const w = await world();
  const html = V.inboxHtml(h, { items: M.inboxView((await w.s.inbox()).items), busy: null, error: '' });
  assert.match(html, /Rooftop planning/); assert.match(html, /Mark as cancelled/); assert.match(html, /Add to calendar/);
  assert.match(html, /The sender is not the organizer\./);
  assert.match(html, /Nothing is sent back to the organizer/);
  assert.equal((html.match(/data-action="inbox-accept"/g) || []).length, 3);
  assert.equal((html.match(/data-action="inbox-dismiss"/g) || []).length, 3);
});

test('event and calendar names from a server or a mail never become markup', () => {
  const h = calH();
  const evil = '<img src=x onerror=alert(1)>';
  const ev = { uid: 'x', calendar: evil, summary: evil, start: '2026-12-24T09:00', end: '2026-12-24T10:00', location: evil };
  const out = [
    V.agendaHtml(h, { groups: M.agendaView([ev], TODAY, 30), tone, today: TODAY }),
    V.legendHtml(h, M.legendItems([{ name: evil, writable: true }], [], new Set()), tone),
    V.inboxHtml(h, { items: [{ id: 1, kind: 'invite', title: evil, sender: evil, start: '20261230T150000Z', organizer_is_sender: false }], error: evil }),
    V.tasksHtml(h, { view: { dated: [{ ref: 'a', title: evil, due: TODAY }], undated: [] } }),
    V.peopleFieldsHtml(h, { guests: evil, linked: [{ id: 1, name: evil }], people: [{ id: 2, name: evil }], bad: [evil], summary: M.inviteSummary({ linked: [{ id: 1, name: evil }] }) }),
    V.inviteStatusHtml(h, M.inviteSummary({ guests: [evil], linked: [{ id: 1, name: evil }] })),
    V.readOnlyHtml(h, ev, false),
  ];
  for (const html of out) assert.ok(!html.includes('<img'), html.slice(0, 80));
});

test('every literal key of the calendar extras exists in both catalogs', () => {
  const src = ['calendar/views.js', 'tabs/calendario.js'].map((f) => readFileSync(join(HERE, '..', 'js', f), 'utf8')).join('\n');
  const keys = new Set([...src.matchAll(/['"`](tab\.calendario\.x_[a-zA-Z_]+)['"`]/g)].map((m) => m[1]));
  assert.ok(keys.size > 40);
  for (const lang of ['en', 'it']) {
    const cat = flatCatalog(lang);
    for (const k of keys) assert.ok(k in cat || `${k}_other` in cat, `${lang}: ${k}`);
    for (const f of M.FREQS) assert.ok(`tab.calendario.x_freq_${f || 'none'}` in cat);
    for (const d of M.WEEKDAYS) assert.ok(`tab.calendario.x_wd_${d}` in cat);
    assert.ok('tab.calendario.view.agenda' in cat);
  }
});

test('demo calendar: a birthdays calendar that is derived, a repeating event with one uid, linked people kept apart from guests', async () => {
  assert.equal(demoAllowed({ hostname: 'localhost', search: '?cal-demo=1' }), true);
  assert.equal(demoAllowed({ hostname: 'brain.example.org', search: '?cal-demo=1' }), false);
  const w = await world();
  assert.ok(w.calendars.some((c) => M.isDerived(c) && !M.isWritable(c)));
  assert.equal(w.events.filter((e) => e.uid === 'demo-9').length, 1, 'one occurrence this week, the next is a week later');
  const wide = (await w.s.events({ start: '2026-12-21T00:00', end: '2027-01-12T00:00' })).events;
  assert.equal(wide.filter((e) => e.uid === 'demo-9').length, 2);
  const lunch = w.events.find((e) => e.summary === 'Lunch with Dora');
  assert.deepEqual(lunch.attendees, []); assert.equal(lunch.linked_people[0].name, 'Dora Moretti');
  const created = await w.s.createEvent({ summary: 'Trip', start: '2026-12-30', all_day: true, transparent: true, rrule: 'FREQ=YEARLY' });
  assert.equal(created.transparent, true);
  await w.s.accept(1);
  assert.equal((await w.s.inbox()).items.length, 2);
  await w.s.dismiss(2);
  assert.equal((await w.s.inbox()).items.length, 1);
  await assert.rejects(() => w.s.accept(99), { status: 404 });
});

test('live source: the documented routes with the person\'s scope; accept and dismiss are POSTs', async () => {
  const calls = [];
  const s = liveSource({ call: async (p, o) => { calls.push([p, o || {}]); return {}; }, user: () => 'ada' });
  await s.inbox(); await s.accept(7); await s.dismiss(8); await s.tasks(); await s.completeTask('a1b2c3');
  assert.deepEqual(calls.map((c) => c[0]), ['/v1/pim/sched/inbox?user_id=ada', '/v1/pim/sched/inbox/7/accept?user_id=ada', '/v1/pim/sched/inbox/8/dismiss?user_id=ada', '/v1/tasks/?done=false&user_id=ada', '/v1/tasks/a1b2c3']);
  assert.equal(calls[1][1].method, 'POST'); assert.equal(calls[2][1].method, 'POST');
  assert.deepEqual(calls[4][1], { method: 'PATCH', body: { done: true, user_id: 'ada' } });
});

// ── drag on a fake grid ──────────────────────────────────────────────────────

function fakeGrid() {
  const h = {};
  const block = { dataset: { ev: JSON.stringify({ uid: 'a', calendar: 'Personal', summary: 'Dentist', start: '2026-12-24T09:00', end: '2026-12-24T10:00' }) }, offsetHeight: 48, style: {},
    classList: { add() {}, remove() {} }, closest: () => ({ getBoundingClientRect: () => ({ width: 120 }) }), setPointerCapture() {} };
  const target = (grip) => ({ closest: (sel) => (sel === '.cal-ev--block[data-ev]' ? block : sel === '[data-grip]' ? (grip ? {} : null) : null) });
  return { grid: { addEventListener: (t, f) => { h[t] = f; }, removeEventListener() {} }, fire: async (t, e) => { await h[t](e); }, target, block };
}

test('dragging moves the event after the pointer is released, once; a click without movement writes nothing', async () => {
  const f = fakeGrid(); const commits = [];
  attachDrag(f.grid, { hourPx: 48, canDrag: () => true, onCommit: async (ev, ch) => { commits.push([ev.uid, ch]); } });
  await f.fire('pointerdown', { button: 0, target: f.target(false), clientX: 100, clientY: 100 });
  await f.fire('pointermove', { clientX: 102, clientY: 101 });
  await f.fire('pointerup', {});
  assert.deepEqual(commits, [], 'under the threshold it is a click');
  await f.fire('pointerdown', { button: 0, target: f.target(false), clientX: 100, clientY: 100 });
  await f.fire('pointermove', { clientX: 230, clientY: 148 });
  assert.match(f.block.style.transform, /translate\(120px, 48px\)/);
  await f.fire('pointerup', {});
  assert.deepEqual(commits, [['a', { start: '2026-12-25T10:00', end: '2026-12-25T11:00' }]]);
  assert.equal(f.block.style.transform, '');
});

test('the grip resizes; an event that may not move is left alone', async () => {
  const f = fakeGrid(); const commits = [];
  attachDrag(f.grid, { hourPx: 48, canDrag: (ev) => ev.uid !== 'locked', onCommit: async (ev, ch) => { commits.push(ch); } });
  await f.fire('pointerdown', { button: 0, target: f.target(true), clientX: 0, clientY: 0 });
  await f.fire('pointermove', { clientX: 0, clientY: 24 });
  await f.fire('pointerup', {});
  assert.deepEqual(commits, [{ start: '2026-12-24T09:00', end: '2026-12-24T10:30' }]);
  const g = fakeGrid(); const none = [];
  attachDrag(g.grid, { hourPx: 48, canDrag: () => false, onCommit: async (e, ch) => { none.push(ch); } });
  await g.fire('pointerdown', { button: 0, target: g.target(false), clientX: 0, clientY: 0 });
  await g.fire('pointermove', { clientX: 0, clientY: 90 });
  await g.fire('pointerup', {});
  assert.deepEqual(none, []);
});

test('keys: presses pile up and one write follows; the new time is announced as it changes', async () => {
  const f = fakeGrid(); const commits = []; const said = [];
  const d = attachDrag(f.grid, { hourPx: 48, canDrag: () => true, onCommit: async (ev, ch) => { commits.push(ch); }, onAnnounce: (c) => said.push(c.start) });
  const press = (key, extra = {}) => f.fire('keydown', { altKey: true, key, target: f.block, preventDefault() {}, ...extra });
  f.block.closest = (sel) => (sel === '.cal-ev--block[data-ev]' ? f.block : null);
  await press('ArrowDown'); await press('ArrowDown'); await press('ArrowRight');
  assert.deepEqual(commits, []);
  await d.flush();
  assert.deepEqual(commits, [{ start: '2026-12-25T09:30', end: '2026-12-25T10:30' }]);
  assert.equal(said.length, 3);
});
