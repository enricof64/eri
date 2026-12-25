// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import * as F from '../js/files/filing-model.js';
import * as M from '../js/files/model.js';

const card = (over = {}) => ({
  id: 'c1', nonce: 'n1', state: 'open', source: 'inbox', name: 'Gas bill December.pdf', folder: { space: 'houses', uid: 'u-bills', path: ['Elm Street', 'Bills'] },
  reason: 'From energy.example.org, like the 14 others there.', warning: '', default: 'folder',
  others: [{ space: 'houses', uid: 'u-works', path: ['Elm Street', 'Works'] }, { space: 'family', uid: '', path: ['x'] }], ...over,
});

test('a card is drawn from the server answer; anything that is not a card is nothing', () => {
  const v = F.cardView(card());
  assert.equal(v.name, 'Gas bill December.pdf');
  assert.equal(v.path, 'Elm Street / Bills');
  assert.equal(v.keepFirst, false);
  assert.deepEqual(v.others.map(o => o.path), ['Elm Street / Works'], 'a suggestion with no folder id is dropped');
  assert.equal(F.cardView(null), null);
  assert.equal(F.cardView({ id: 'c' }), null, 'a card with no nonce cannot be answered');
});

test('a shared-space warning turns the default into «keep» and the folder into an explicit «anyway»', () => {
  const v = F.cardView(card({ default: 'keep', warning: 'Bob sees everything in Houses.', anyway: [{ space: 'houses', uid: 'u-bills', path: ['Bills'] }] }));
  assert.equal(v.keepFirst, true);
  assert.equal(v.warning, 'Bob sees everything in Houses.');
  assert.equal(v.anyway[0].uid, 'u-bills');
});

test('every tap carries the card nonce; the folder only for «another place»; «anyway» only when asked for', () => {
  const v = F.cardView(card());
  assert.deepEqual(F.cardBody(v, 'approve'), { nonce: 'n1' });
  assert.deepEqual(F.cardBody(v, 'keep'), { nonce: 'n1' });
  assert.deepEqual(F.cardBody(v, 'other', { space: 'houses', uid: 'u-works' }), { nonce: 'n1', space: 'houses', folder: 'u-works' });
  assert.deepEqual(F.cardBody(v, 'other', { space: 'houses', uid: 'u-works' }, true), { nonce: 'n1', space: 'houses', folder: 'u-works', anyway: true });
  assert.deepEqual(F.cardBody(v, 'approve', { space: 'houses', uid: 'ignored' }), { nonce: 'n1' }, 'a pick means nothing for «yes»');
  assert.equal(F.cardUrl('a/b', 'approve'), '/assist/v1/filing/cards/a%2Fb/approve');
  assert.deepEqual(F.CARD_ACTIONS, ['approve', 'other', 'keep', 'later']);
});

test('«another place» offers only folders the policies list, filtered by what was typed', () => {
  const pols = { houses: { taxonomy: [{ name: 'Elm Street', uid: 'u1', children: [{ name: 'Bills', uid: 'u2' }, { name: 'Planned' }] }] }, family: { taxonomy: [{ name: 'Docs', uid: 'u3' }] } };
  assert.deepEqual(F.folderChoices(pols).map(f => f.path), ['Elm Street', 'Elm Street / Bills', 'Docs']);
  assert.deepEqual(F.folderChoices(pols, 'BILL').map(f => [f.space, f.uid]), [['houses', 'u2']]);
  assert.deepEqual(F.folderChoices(pols, 'zzz'), []);
  assert.equal(F.folderChoices({}, '').length, 0);
  assert.equal(F.folderChoices(pols, '', 1).length, 1);
});

test('the timer reads mm:ss and never goes below zero', () => {
  assert.equal(F.clock(300), '05:00');
  assert.equal(F.clock(61), '01:01');
  assert.equal(F.clock(-4), '00:00');
  assert.equal(F.clock('x'), '00:00');
});

test('a session step lists every item with the fingerprint the server gave, and a yes sends them back', () => {
  const step = { session: 's1', id: 'g:abc', kind: 'group', seconds_left: 240, folder: ['Bills'], items: [{ id: 'a', name: 'Gas A.pdf', fp: 'f1', needs_anyway: false }, { id: 'b', name: 'Gas B.pdf', fp: 'f2' }] };
  const v = F.stepView(step);
  assert.deepEqual(v.actions, ['yes', 'skip']);
  assert.deepEqual(F.answerBody(v, 'yes'), { step: 'g:abc', action: 'yes', items: [{ id: 'a', fp: 'f1' }, { id: 'b', fp: 'f2' }] });
  assert.deepEqual(F.answerBody(v, 'skip'), { step: 'g:abc', action: 'skip' });
  assert.equal(F.answerBody(v, 'yes', true).anyway, true);
});

test('a warned item needs an explicit «anyway» before a yes; the step says so', () => {
  const v = F.stepView({ session: 's1', id: 'c9', kind: 'card', items: [{ id: 'x', name: 'Letter.pdf', fp: 'f', needs_anyway: true }], warning: 'Bob sees it', default: 'keep' });
  assert.equal(F.needsAnyway(v), true);
  assert.equal(F.needsAnyway(F.stepView({ session: 's', id: 'c', kind: 'card', items: [{ id: 'x', name: 'n', fp: 'f' }] })), false);
});

test('the backlog folder step, rule step and audit step each offer the right buttons; an unknown step can only be skipped or stopped', () => {
  assert.deepEqual(F.stepView({ kind: 'backlog', id: 'b:houses:u', items: [{ id: 'u', name: 'Misc 2019', fp: 'f' }], folder: ['Archive'], space: 'houses' }).actions, ['yes', 'no', 'skip']);
  assert.deepEqual(F.stepView({ kind: 'rule', id: 'r:x' }).actions, ['yes', 'no']);
  assert.deepEqual(F.stepView({ kind: 'audit', id: 'a:1', items: [{ id: '1', kind: 'rename', path: ['old.pdf'], to: 'new.pdf', fp: 'f', actionable: true }, { id: '2', kind: 'duplicate', fp: '', actionable: false }] }).items.map(i => i.actionable), [true, false]);
  const unknown = F.stepView({ kind: 'from-the-future', id: 'z' });
  assert.equal(unknown.known, false);
  assert.deepEqual(unknown.actions, ['skip'], 'never a yes for a step this page does not understand');
});

test('an audit yes sends only the items that can be acted on', () => {
  const v = F.stepView({ session: 's', kind: 'audit', id: 'a:1', items: [{ id: '1', kind: 'move', fp: 'f1', actionable: true }, { id: '2', kind: 'duplicate', fp: 'f2', actionable: false }] });
  assert.deepEqual(F.answerBody(v, 'yes').items, [{ id: '1', fp: 'f1' }]);
});

test('the closure is a sentence and a count, never a list', () => {
  const v = F.stepView({ session: 's', closed: true, message: 'That is enough for today. 3 are left for another time.', left: 3, seconds_left: 0, items: [{ id: 'x' }] });
  assert.equal(v.closed, true);
  assert.equal(v.left, 3);
  assert.equal(v.items, undefined);
});

test('a failed request is explained from the status and the stable code, never the server text', () => {
  assert.equal(F.errorKey(403, 'filing.bad_nonce'), 'tab.files.tidy_reload');
  assert.equal(F.errorKey(409, 'filing.sensitive_shared'), 'tab.files.tidy_sensitive');
  assert.equal(F.errorKey(409, 'filing.folder_gone'), 'tab.files.tidy_folder_gone');
  assert.equal(F.errorKey(409, 'filing.not_open'), 'tab.files.tidy_done_already');
  assert.equal(F.errorKey(502, 'filing.fetch_blocked'), 'tab.files.tidy_blocked');
  assert.equal(F.errorKey(0, ''), 'tab.files.org_offline');
  assert.equal(F.errorKey(500, ''), 'tab.files.org_unavailable');
  assert.equal(F.errorKey(422, 'filing.body'), 'tab.files.tidy_error');
  assert.equal(F.outcomeKey({ done: 2, refused: 0 }), 'tab.files.tidy_done');
  assert.equal(F.outcomeKey({ done: 0, refused: 1 }), 'tab.files.tidy_refused');
  assert.equal(F.outcomeKey({ done: 0, refused: 0, detail: 'sensitive_shared' }), 'tab.files.tidy_sensitive');
  assert.equal(F.outcomeKey({}), '');
});

test('the «To tidy» section appears only where the filing assistant is on, after Organisation', () => {
  assert.deepEqual(M.sectionsFor(false), M.SECTIONS);
  assert.deepEqual(M.sectionsFor(false, false, true), [...M.SECTIONS, 'organisation']);
  assert.deepEqual(M.sectionsFor(true, true, true, true).slice(-4), ['links', 'organisation', 'tidy', 'server']);
});
