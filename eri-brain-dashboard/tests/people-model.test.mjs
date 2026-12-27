// SPDX-License-Identifier: MPL-2.0
// The pure model of the people screens (relations tree, timeline, commitments, list tools). Invented people only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import * as M from '../js/people/model.js';

const HERE = dirname(fileURLToPath(import.meta.url));
const TODAY = '2026-12-24';

test('the inverse table is the one of the service (golden file) and covers every type', () => {
  const golden = JSON.parse(readFileSync(join(HERE, '..', '..', 'shared', 'pim-golden', 'relations', 'types.json'), 'utf8')).types;
  assert.deepEqual(Object.keys(M.INVERSE).sort(), golden.map((x) => x.code).sort());
  for (const g of golden) assert.equal(M.INVERSE[g.code], g.inverse, g.code);
  assert.deepEqual([...M.REL_TYPES].sort(), golden.map((x) => x.code).sort());
});

test('featureOff: only «not switched on» hides a part, any other failure is shown', () => {
  assert.equal(M.featureOff({ status: 404, message: 'pim.interactions_disabled' }), true);
  assert.equal(M.featureOff({ status: 404, message: 'pim.api_off' }), true);
  assert.equal(M.featureOff({ status: 403, message: 'pim.space_not_allowed' }), true);
  assert.equal(M.featureOff({ status: 404, message: 'not found' }), false);
  assert.equal(M.featureOff({ status: 500, message: 'pim.database' }), false);
  assert.equal(M.featureOff(null), false);
  assert.equal(M.notHere({ status: 404, message: 'not found' }), true, 'a person the PIM store does not hold: quiet');
  assert.equal(M.notHere({ status: 500, message: 'x' }), false);
});

test('relationBody: «other is TYPE of this person», a side only where the service allows one, never a relation to oneself', () => {
  assert.deepEqual(M.relationBody(1, { other: '4', type: 'grandparent', side: 'maternal' }), { person_id: 4, other_id: 1, type: 'grandparent', side: 'maternal' });
  assert.deepEqual(M.relationBody(1, { other: '4', type: 'friend', side: 'maternal' }), { person_id: 4, other_id: 1, type: 'friend' });
  assert.equal(M.relationBody(1, { other: '1', type: 'friend' }), null);
  assert.equal(M.relationBody(1, { other: '', type: 'friend' }), null);
  assert.equal(M.relationBody(1, { other: '4', type: 'boss' }), null);
});

const TREE = { person_id: 1, is_me: true, relations: [
  { person_id: 4, name: 'Dora Moretti', is: 'grandparent', side: 'maternal', source: 'manual', scope: 'mine' },
  { person_id: 2, name: 'Bruno Lindqvist', is: 'partner', source: 'manual', scope: 'mine' },
  { person_id: 7, name: 'Fiona Marchetti', is: 'friend', source: 'manual', scope: 'mine' },
  { person_id: 5, name: 'Gino Ferrante', is: 'other', source: 'proposed', scope: 'others' },
], among_others: [
  { id: null, person_id: 4, other_id: 5, type: 'partner', person_name: 'Dora Moretti', other_name: 'Gino Ferrante', source: 'manual', scope: 'others' },
  { id: null, person_id: 2, other_id: 3, type: 'parent', person_name: 'Bruno Lindqvist', other_name: 'Cleo Lindqvist', source: 'proposed', scope: 'others' },
] };

test('treeView: family before the rest, proposals apart, relations between other people kept', () => {
  const v = M.treeView(TREE);
  assert.deepEqual(v.family.map((r) => r.name), ['Bruno Lindqvist', 'Dora Moretti']);   // partner before grandparent: the picker order
  assert.deepEqual(v.others.map((r) => r.name), ['Fiona Marchetti']);
  assert.deepEqual(v.proposed.map((r) => r.name), ['Gino Ferrante']);
  assert.equal(v.around.length, 1);
  assert.equal(v.aroundProposed.length, 1);
  assert.equal(v.empty, false);
  assert.equal(M.treeView(null).empty, true);
  assert.deepEqual(M.aroundParts(TREE.among_others[0]), { a: 'Dora Moretti', rel: 'partner', b: 'Gino Ferrante', side: '' });
});

test('findRelationId finds the row whichever way round it was stored', () => {
  const rows = [{ id: 7, person_id: 1, other_id: 3, type: 'parent' }, { id: 9, person_id: 4, other_id: 1, type: 'grandparent' }];
  assert.equal(M.findRelationId(rows, 3, 'child', 1), 7);       // «Cleo is child of me» is the stored «me parent of Cleo»
  assert.equal(M.findRelationId(rows, 4, 'grandparent', 1), 9);
  assert.equal(M.findRelationId(rows, 4, 'friend', 1), null);
  assert.equal(M.findRelationId(null, 4, 'friend', 1), null);
});

const CMS = [
  { id: 1, person_id: 4, text: 'late', direction: 'owed_by_me', due: '2026-12-20', status: 'open' },
  { id: 2, person_id: 4, text: 'tomorrow', direction: 'owed_by_me', due: '2026-12-25', status: 'open' },
  { id: 3, person_id: 4, text: 'later', direction: 'owed_to_me', due: '2027-02-01', status: 'open' },
  { id: 4, person_id: 4, text: 'no date', direction: 'owed_by_me', due: null, status: 'open' },
  { id: 5, person_id: 4, text: 'asked by ERI', direction: 'owed_by_me', due: '2026-12-01', status: 'proposed' },
  { id: 6, person_id: 4, text: 'finished', direction: 'owed_by_me', status: 'done' },
];

test('commitmentsView: proposals apart and never «overdue», mine/theirs by due date, undated last', () => {
  const v = M.commitmentsView(CMS, TODAY);
  assert.deepEqual(v.proposed.map((c) => c.id), [5]);
  assert.equal(v.proposed[0].dueState, 'none', 'a proposal is not nagged about');
  assert.deepEqual(v.mine.map((c) => [c.id, c.dueState]), [[1, 'overdue'], [2, 'soon'], [4, 'none']]);
  assert.deepEqual(v.theirs.map((c) => [c.id, c.dueState]), [[3, 'later']]);
  assert.deepEqual(v.closed.map((c) => c.id), [6]);
  assert.equal(v.openCount, 4);
});

test('commitmentBody and interactionBody refuse empty text, clamp and default', () => {
  assert.equal(M.commitmentBody({ text: '  ' }), null);
  assert.deepEqual(M.commitmentBody({ text: 'Call back', direction: 'owed_to_me', due: '2027-01-05' }), { text: 'Call back', direction: 'owed_to_me', status: 'open', due: '2027-01-05' });
  assert.deepEqual(M.commitmentBody({ text: 'x', direction: 'whatever', due: '2027-13-40' }), { text: 'x', direction: 'owed_by_me', status: 'open' });
  assert.equal(M.interactionBody({ summary: '' }, TODAY), null);
  assert.deepEqual(M.interactionBody({ summary: ' Lunch ', kind: 'meeting' }, TODAY), { summary: 'Lunch', kind: 'meeting', source: 'manual', date: TODAY });
  assert.equal(M.interactionBody({ summary: 'x', kind: 'carrier-pigeon' }, TODAY).kind, 'note');
  assert.equal(M.interactionBody({ summary: 'y'.repeat(900) }, TODAY).summary.length, 500);
});

test('timelineView: newest first, grouped by month, narrowed by kind and source', () => {
  const ix = [
    { id: 1, date: '2026-11-30', kind: 'call', source: 'call_note', summary: 'a' },
    { id: 2, date: '2026-12-10', kind: 'mail', source: 'mail', summary: 'b' },
    { id: 3, date: '2026-12-10', kind: 'note', source: 'manual', summary: 'c' },
    { id: 4, date: '2026-12-22', kind: 'call', source: 'call_note', summary: 'd' },
  ];
  const v = M.timelineView(ix);
  assert.deepEqual(v.groups.map((g) => [g.month, g.items.map((i) => i.id)]), [['2026-12', [4, 3, 2]], ['2026-11', [1]]]);
  assert.equal(M.timelineView(ix, { kind: 'call' }).total, 2);
  assert.equal(M.timelineView(ix, { source: 'mail' }).total, 1);
  assert.equal(M.timelineView(null).total, 0);
});

test('upcomingDates: the next birthday (this year or next), reminders, nearest first, the age only when the year is known', () => {
  const detail = { contact: { information: { dates: { birthdate: { date: '1951-01-09' } } } }, reminders: [{ title: 'Tomatoes', next_expected_date: '2026-12-30' }, { title: 'Old', next_expected_date: '2026-01-01' }] };
  const u = M.upcomingDates(detail, TODAY);
  assert.deepEqual(u.map((x) => [x.type, x.day, x.inDays]), [['reminder', '2026-12-30', 6], ['birthday', '2027-01-09', 16]]);
  assert.equal(u[1].turns, 76);
  assert.equal(M.upcomingDates({ contact: { information: { dates: { birthdate: { date: '1951-12-24' } } } } }, TODAY)[0].inDays, 0);
  assert.deepEqual(M.upcomingDates({}, TODAY), []);
});

const PEOPLE = [
  { id: 1, name: 'Ada Lindqvist', company: 'Studio Fjord', job: 'Illustrator', last_updated: '2026-12-22' },
  { id: 4, name: 'Dora Moretti', company: '', job: 'Retired teacher', last_updated: '2026-12-19' },
  { id: 8, name: 'Moretti Dora', company: '', last_updated: '2026-09-01' },
  { id: 6, name: 'Élia Rossi', company: 'Kestrel Labs', last_updated: '2026-12-15' },
];

test('filterPeople: accents and case ignored, company and flag filters, two sort orders', () => {
  assert.deepEqual(M.filterPeople(PEOPLE, { query: 'elia' }).map((p) => p.id), [6]);
  assert.deepEqual(M.filterPeople(PEOPLE, { query: 'TEACHER' }).map((p) => p.id), [4]);
  assert.deepEqual(M.filterPeople(PEOPLE, { company: 'Kestrel Labs' }).map((p) => p.id), [6]);
  assert.deepEqual(M.filterPeople(PEOPLE, { only: 'open' }, { open: new Set([4, 1]) }).map((p) => p.id), [1, 4]);
  assert.deepEqual(M.filterPeople(PEOPLE, { only: 'confirm' }, {}).map((p) => p.id), []);
  assert.deepEqual(M.filterPeople(PEOPLE, { sort: 'recent' }).map((p) => p.id), [1, 4, 6, 8]);
  assert.deepEqual(M.companiesOf(PEOPLE), ['Kestrel Labs', 'Studio Fjord']);
});

test('duplicateGroups: same name in another order or with accents; one-off names are not groups', () => {
  assert.deepEqual(M.duplicateGroups(PEOPLE).map((g) => g.map((p) => p.id)), [[4, 8]]);
  assert.deepEqual(M.duplicateGroups([{ id: 1, name: 'Eve' }, { id: 2, name: 'Évé' }]).map((g) => g.length), [2]);
  assert.deepEqual(M.duplicateGroups(null), []);
  assert.equal(M.mergePlan({ id: 1 }, { id: 1 }), null);
  assert.deepEqual(M.mergePlan({ id: 1 }, { id: 2 }, { interactions: 3 }), { keep: 1, drop: 2, interactions: 3, commitments: 0, relations: 0 });
});

// ── the timeline box: counts, short text, paging ─────────────────────────────────────────────────

test('the counts line of the ingest is read as numbers; anything else is not', () => {
  assert.deepEqual(M.ixCounts('×12 (↓8 ↑4)'), { n: 12, in: 8, out: 4 });
  assert.equal(M.ixCounts('Sunday call. She wants the recipe.'), null);
  assert.equal(M.ixCounts('×x (↓8 ↑4)'), null);
  assert.equal(M.ixCounts(undefined), null);
});

test('an entry shows its short text only for the sources meant to carry one, never a transcript or an import', () => {
  const row = { id: 1, kind: 'message', source: 'messaging', date: '2026-12-20', summary: '×3 (↓2 ↑1)', description: '  Agreed   to meet\non Saturday.  ' };
  const e = M.entryView(row);
  assert.equal(e.title, ''); assert.deepEqual(e.counts, { n: 3, in: 2, out: 1 }); assert.equal(e.text, 'Agreed to meet on Saturday.'); assert.equal(e.editable, true);
  const note = M.entryView({ id: 2, kind: 'call', source: 'call_note', date: '2026-12-20', summary: 'Call about the tart', description: 'x'.repeat(900) });
  assert.equal(note.counts, null); assert.equal(note.title, 'Call about the tart'); assert.equal(note.text.length, 320); assert.equal(note.editable, false);
  for (const source of ['call_transcript', 'import', 'photo']) assert.equal(M.entryView({ id: 3, kind: 'call', source, date: '2026-12-20', summary: 's', description: 'RAW BODY' }).text, '', source);
});

test('pages merge by id and the next page starts from the oldest day loaded', () => {
  const a = [{ id: 3, date: '2026-12-20' }, { id: 2, date: '2026-12-10' }];
  const b = [{ id: 2, date: '2026-12-10' }, { id: 1, date: '2026-11-30' }];
  assert.deepEqual(M.mergeById(a, b).map((r) => r.id), [3, 2, 1]);
  assert.equal(M.oldestDay(M.mergeById(a, b)), '2026-11-30');
  assert.equal(M.oldestDay([]), '');
});
