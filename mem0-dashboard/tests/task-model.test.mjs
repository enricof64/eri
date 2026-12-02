// SPDX-License-Identifier: AGPL-3.0-only
// Task quick add: the plain-words parser and the groups (js/tabs/task-model.js).
import test from 'node:test';
import assert from 'node:assert/strict';
import * as TM from '../js/tabs/task-model.js';

const THU = new Date(2026, 9, 15);   // Thursday 15 October 2026
const LISTS = [{ id: 'l1', name: 'Personali' }, { id: 'l2', name: 'Lavoro' }, { id: 'l3', name: 'Famiglia' }];

test('quick add: date, time, list, priority out of the title', () => {
  const r = TM.parseQuick('Chiamare il commercialista domani alle 15 #lav !', LISTS, THU);
  assert.deepEqual(r, { title: 'Chiamare il commercialista', date: '2026-10-16', time: '15:00', listId: 'l2', listName: 'Lavoro', priority: 3 });
});

test('quick add: today, weekdays (the next one), English, bare times', () => {
  assert.equal(TM.parseQuick('pagare bolletta oggi', LISTS, THU).date, '2026-10-15');
  assert.equal(TM.parseQuick('dentista lunedì', LISTS, THU).date, '2026-10-19');
  assert.equal(TM.parseQuick('call giovedì', LISTS, THU).date, '2026-10-22');   // said on a Thursday: next week
  const en = TM.parseQuick('dentist tomorrow at 3pm', LISTS, THU);
  assert.deepEqual([en.title, en.date, en.time], ['dentist', '2026-10-16', '15:00']);
  const bare = TM.parseQuick('stand-up 9:30', LISTS, THU);
  assert.deepEqual([bare.title, bare.date, bare.time], ['stand-up', '2026-10-15', '09:30']);
  assert.equal(TM.parseQuick('dopodomani spesa', LISTS, THU).date, '2026-10-17');
});

test('quick add: nothing guessed', () => {
  const r = TM.parseQuick('Leggere «Domani nella battaglia» #boh', LISTS, THU);
  assert.equal(r.listId, '');
  assert.match(r.title, /#boh/);
  assert.equal(TM.parseQuick('alle 99 qualcosa', LISTS, THU).time, '');
  assert.equal(TM.parseQuick('', LISTS, THU).title, '');
});

test('due: a day, or a local time with its offset', () => {
  assert.equal(TM.dueValue('2026-10-16', '', -120), '2026-10-16');
  assert.equal(TM.dueValue('2026-10-16', '15:00', -120), '2026-10-16T15:00:00+02:00');
  assert.equal(TM.dueValue('2026-10-16', '15:00', 300), '2026-10-16T15:00:00-05:00');
  assert.equal(TM.dueValue('', '15:00', 0), '');
});

test('groups: overdue, today, next (later too), none; counts per list', () => {
  assert.equal(TM.groupOf('2026-10-14', '2026-10-15'), 'overdue');
  assert.equal(TM.groupOf('2026-10-15', '2026-10-15'), 'today');
  assert.equal(TM.groupOf('2027-01-22', '2026-10-15'), 'next');
  assert.equal(TM.groupOf('', '2026-10-15'), 'none');
  assert.deepEqual(TM.countByList([{ list_id: 'l1' }, { list_id: 'l1' }, { list_id: 'l2' }]), { l1: 2, l2: 1 });
});

test('items: the query keeps only the filters that are set and valid', () => {
  assert.equal(TM.itemsQuery({}, 'enrico'), 'user_id=enrico');
  assert.equal(TM.itemsQuery({ type: 'ticket', project: 'pr_1', due: 'overdue', who: 'me' }, 'enrico'),
    'user_id=enrico&type=ticket&project=pr_1&due=overdue&assignee=me');
  assert.equal(TM.itemsQuery({ type: 'bug', due: 'soon', who: 'x' }), '');
});

test('items: a base project has no tickets; an unknown one is not judged', () => {
  const ps = [{ id: 'a', capabilities: { tasks: true, tickets: true } }, { id: 'b', capabilities: { tasks: true, tickets: false } }];
  assert.equal(TM.ticketsPossible(ps, 'a'), true);
  assert.equal(TM.ticketsPossible(ps, 'b'), false);
  assert.equal(TM.ticketsPossible(ps, 'zzz'), true);
  assert.equal(TM.ticketsPossible(ps, ''), true);
});

test('items: where a row opens', () => {
  assert.deepEqual(TM.itemTarget({ id: 'task:abc123', type: 'task' }), { kind: 'task', ref: 'abc123' });
  assert.deepEqual(TM.itemTarget({ id: 'ticket:tk_1', type: 'ticket', space_id: 'ws_1' }), { kind: 'ticket', ref: 'tk_1', sid: 'ws_1' });
  assert.equal(TM.itemTarget({ id: 'ticket:tk_1', type: 'ticket' }), null);
  assert.equal(TM.itemTarget({ id: 'task:../x', type: 'task' }), null);
  assert.equal(TM.itemTarget(null), null);
});
