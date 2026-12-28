// SPDX-License-Identifier: MPL-2.0
// Beliefs (SPEC 807 M4): js/tabs/memory-beliefs-model.js and the strings of «Memorie → Ipotesi su di te». Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as M from '../js/tabs/memory-beliefs-model.js';

const flat = (o, p = '') => Object.entries(o).reduce((a, [k, v]) => (v && typeof v === 'object' ? Object.assign(a, flat(v, p + k + '.')) : (a[p + k] = v, a)), {});

test('normalize: the switch off, an odd answer and junk rows give no items', () => {
  assert.deepEqual(M.normalize({ status: 'disabled', items: [{ id: 'a', text: 'x' }] }), { enabled: false, items: [] });
  assert.deepEqual(M.normalize(null), { enabled: false, items: [] });
  const v = M.normalize({ status: 'ok', items: [null, { id: '', text: 'no id' }, { id: 'b', text: '  ' }, { id: 'c', text: 'Nova likes tea', confidence: 7, evidence_ids: ['1', '2'] }] });
  assert.equal(v.enabled, true);
  assert.deepEqual(v.items, [{ id: 'c', key: '', text: 'Nova likes tea', confidence: 1, evidence: 2 }]);   // confidence clamped, evidence counted
});

test('normalize: the surest first, ties by key', () => {
  const v = M.normalize({ status: 'ok', items: [
    { id: '1', text: 'a', belief_key: 'b-key', confidence: 0.3 }, { id: '2', text: 'b', belief_key: 'a-key', confidence: 0.7 }, { id: '3', text: 'c', belief_key: 'a-key', confidence: 0.3 }] });
  assert.deepEqual(v.items.map(i => i.id), ['2', '3', '1']);
});

test('level: three words, never a number', () => {
  assert.deepEqual([0.1, 0.39, 0.4, 0.64, 0.65, 0.9].map(M.level), ['low', 'low', 'mid', 'mid', 'high', 'high']);
  assert.equal(M.level('x'), 'low');
});

test('without: a decided belief leaves the list, the rest is untouched', () => {
  const v = M.normalize({ status: 'ok', items: [{ id: '1', text: 'a' }, { id: '2', text: 'b' }] });
  assert.deepEqual(M.without(v, '1').items.map(i => i.id), ['2']);
  assert.equal(v.items.length, 2);
});

test('strings in both languages; the tab mounts the section', () => {
  for (const lang of ['en', 'it']) {
    const loc = flat(JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8')));
    for (const k of ['region', 'title', 'loading', 'error', 'summary', 'clean', 'intro', 'inference', 'level.low', 'level.mid', 'level.high', 'evidence', 'yes', 'no', 'confirmed', 'rejected']) {
      assert.ok(loc[`tab.memorie.beliefs.${k}`], `${lang}: ${k}`);
    }
  }
  const tab = readFileSync(new URL('../js/tabs/memorie.js', import.meta.url), 'utf8');
  assert.ok(tab.includes('id="mem-beliefs"') && tab.includes("mountBeliefs(root.querySelector('#mem-beliefs')"));
});
