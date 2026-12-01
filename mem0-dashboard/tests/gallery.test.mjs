// SPDX-License-Identifier: AGPL-3.0-only
// Unit tests of the agent gallery helpers: `node --test mem0-dashboard/tests/`
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  fold, agentMatches, gallerySections, cardActions, pickTarget, withPrefs, RECENT_MAX,
} from '../js/chat/gallery.js';

const ag = (id, extra = {}) => ({ id, name: id, owner: 'alice', editable: true, ...extra });

test('fold drops accents and case', () => {
  assert.equal(fold('  Città VERDE '), 'citta verde');
});

test('search matches every word in name or description', () => {
  const a = { name: 'Chef', description: 'Ricette e cottura' };
  assert.ok(agentMatches(a, ''));
  assert.ok(agentMatches(a, 'chef'));
  assert.ok(agentMatches(a, 'COTTURA ricette'));
  assert.ok(!agentMatches(a, 'chef viaggi'));
});

test('sections: recent by last use, all by owner then name, hidden apart', () => {
  const list = [
    ag('Zeta', { last_used_at: 10 }),
    ag('Alfa'),
    ag('Pub', { owner: 'carol', shared: true, editable: false, visibility: 'everyone', last_used_at: 30 }),
    ag('Fam', { owner: 'family', shared: true, editable: true }),
    ag('Hid', { hidden: true, last_used_at: 99 }),
    ag('Old', { archived: true }),
  ];
  const s = gallerySections(list, { userId: 'alice', assistantName: 'ERI' });
  assert.deepEqual(s.recent.map(a => a.id), ['Pub', 'Zeta']);
  assert.deepEqual(s.all.map(a => a.id), ['Alfa', 'Zeta', 'Fam', 'Pub']);
  assert.deepEqual(s.hidden.map(a => a.id), ['Hid']);
  assert.equal(s.eri, true);
});

test('sections: no recent while searching; ERI card filtered too', () => {
  const list = [ag('Chef', { last_used_at: 5 }), ag('Viaggi', { last_used_at: 6 })];
  const s = gallerySections(list, { query: 'chef', assistantName: 'ERI' });
  assert.deepEqual(s.recent, []);
  assert.deepEqual(s.all.map(a => a.id), ['Chef']);
  assert.equal(s.eri, false);
  assert.equal(gallerySections(list, { query: 'eri', assistantName: 'ERI' }).eri, true);
});

test('recent is capped', () => {
  const list = Array.from({ length: 10 }, (_, i) => ag('a' + i, { last_used_at: i + 1 }));
  const s = gallerySections(list);
  assert.equal(s.recent.length, RECENT_MAX);
  assert.equal(s.recent[0].id, 'a9');
});

test('card actions follow the server flags', () => {
  assert.deepEqual(cardActions(ag('x')), ['edit', 'duplicate', 'hide', 'delete']);
  assert.deepEqual(cardActions(ag('x', { editable: false, deletable: false, hidden: true })), ['duplicate', 'show']);
  assert.deepEqual(cardActions(ag('x', { editable: false, deletable: true })), ['duplicate', 'hide', 'delete']);
  assert.deepEqual(cardActions(null), []);
});

test('pick: new chat by default, last conversation when asked and known', () => {
  const a = ag('x', { last_conversation_id: 'c1' });
  assert.deepEqual(pickTarget(a, false), { agentId: 'x' });
  assert.deepEqual(pickTarget(a, true), { open: 'c1' });
  assert.deepEqual(pickTarget(ag('y'), true), { agentId: 'y' });
  assert.deepEqual(pickTarget(null, true), { agentId: '' });
});

test('withPrefs patches one agent only', () => {
  const out = withPrefs([ag('a'), ag('b')], 'b', { hidden: true });
  assert.equal(out[0].hidden, undefined);
  assert.equal(out[1].hidden, true);
});
