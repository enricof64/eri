// SPDX-License-Identifier: MPL-2.0
// Heatmap and micro calendar of a person (CRM C2). Fictional data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import * as M from '../js/tabs/crm-heat-model.js';

const DAYS = [
  { day: '2026-03-02', counts: { call: 1, note: 2 }, weight: 5, level: 3 },
  { day: '2026-03-10', counts: { meeting: 1 }, weight: 4, level: 4 },
  { day: '2026-03-11', counts: { message: 3 }, weight: 6, level: 2 },
  { day: 'not-a-day', counts: { call: 1 }, level: 4 },
];

test('parseIso accepts only real calendar dates', () => {
  assert.equal(M.isoOf(M.parseIso('2026-02-28')), '2026-02-28');
  assert.equal(M.parseIso('2026-02-30'), null);
  assert.equal(M.parseIso('2026-2-3'), null);
  assert.equal(M.parseIso(null), null);
});

test('yearGrid: Monday-first columns, nulls outside the year, month starts', () => {
  const g = M.yearGrid(2026, DAYS);          // 1 Jan 2026 is a Thursday
  assert.equal(g.weeks[0].length, 7);
  assert.deepEqual(g.weeks[0].slice(0, 3), [null, null, null]);
  assert.equal(g.weeks[0][3].day, '2026-01-01');
  const all = g.weeks.flat().filter(Boolean);
  assert.equal(all.length, 365);
  assert.equal(g.months.length, 12);
  assert.equal(g.months[0].week, 0);
  const c = all.find((x) => x.day === '2026-03-02');
  assert.equal(c.total, 3);
  assert.equal(c.level, 3);
  assert.equal(all.find((x) => x.day === '2026-03-03').level, 0);
  assert.equal(M.yearGrid(2028, []).weeks.flat().filter(Boolean).length, 366);
});

test('moveFocus: up/down a day, left/right a week, never out of the year', () => {
  assert.equal(M.moveFocus('2026-03-10', 'ArrowDown', 2026), '2026-03-11');
  assert.equal(M.moveFocus('2026-03-10', 'ArrowUp', 2026), '2026-03-09');
  assert.equal(M.moveFocus('2026-03-10', 'ArrowRight', 2026), '2026-03-17');
  assert.equal(M.moveFocus('2026-03-10', 'ArrowLeft', 2026), '2026-03-03');
  assert.equal(M.moveFocus('2026-01-03', 'ArrowLeft', 2026), '2026-01-03');
  assert.equal(M.moveFocus('2026-12-30', 'ArrowRight', 2026), '2026-12-30');
  assert.equal(M.moveFocus('2026-05-05', 'Home', 2026), '2026-01-01');
  assert.equal(M.moveFocus('2026-05-05', 'End', 2026), '2026-12-31');
  assert.equal(M.moveFocus('2026-05-05', 'x', 2026), '2026-05-05');
});

test('startDay prefers the last day with contact, then today, then 1 Jan', () => {
  assert.equal(M.startDay(2026, DAYS, '2026-06-01'), '2026-03-11');
  assert.equal(M.startDay(2026, [], '2026-06-01'), '2026-06-01');
  assert.equal(M.startDay(2025, [], '2026-06-01'), '2025-01-01');
});

test('kindQuery keeps the canonical order and drops unknown kinds', () => {
  assert.equal(M.kindQuery(new Set(['note', 'call', 'zzz'])), 'call,note');
  assert.equal(M.kindQuery(new Set()), '');
});

test('specialDates: birthday recurs, reminders only in their year', () => {
  const detail = {
    contact: { information: { dates: { birthdate: { date: '1990-03-11T00:00:00Z' } } } },
    reminders: [{ title: 'Call back', next_expected_date: '2026-03-20' }, { title: 'Old', initial_date: '2025-03-20' }],
  };
  const s = M.specialDates(detail, 2026);
  assert.deepEqual(s.map((x) => [x.day, x.type]), [['2026-03-11', 'birthday'], ['2026-03-20', 'reminder']]);
  assert.deepEqual(M.specialDates({}, 2026), []);
  // a card dated 29 Feb does not invent that day in a common year
  assert.deepEqual(M.specialDates({ contact: { information: { dates: { birthdate: { date: '1992-02-29' } } } } }, 2026), []);
});

test('monthGrid: rows start on Monday, dots by kind, outside days are blank', () => {
  const sp = M.specialDates({ contact: { information: { dates: { birthdate: { date: '1990-03-11' } } } } }, 2026);
  const rows = M.monthGrid(2026, 2, DAYS, sp);   // March 2026 starts on a Sunday
  assert.equal(rows[0][0].day, '2026-02-23');
  assert.equal(rows[0][0].inMonth, false);
  assert.equal(rows[0][6].day, '2026-03-01');
  const cell = (iso) => rows.flat().find((c) => c.day === iso);
  assert.deepEqual(cell('2026-03-02').dots, { event: false, interaction: true, special: false });
  assert.deepEqual(cell('2026-03-10').dots, { event: true, interaction: false, special: false });
  assert.equal(cell('2026-03-11').dots.special, true);
  assert.equal(rows.every((r) => r.length === 7), true);
  assert.equal(rows.at(-1).some((c) => c.day === '2026-03-31'), true);
});

test('shiftMonth wraps the year', () => {
  assert.deepEqual(M.shiftMonth(2026, 0, -1), { year: 2025, month: 11 });
  assert.deepEqual(M.shiftMonth(2026, 11, 1), { year: 2027, month: 0 });
});

test('dayEntries lists counts per kind in canonical order, no text', () => {
  const e = M.dayEntries('2026-03-02', DAYS, [{ day: '2026-03-02', type: 'reminder', label: 'x' }]);
  assert.deepEqual(e.counts, [{ kind: 'call', n: 1 }, { kind: 'note', n: 2 }]);
  assert.equal(e.specials.length, 1);
  assert.deepEqual(M.dayEntries('2026-04-01', DAYS, []).counts, []);
});
