// SPDX-License-Identifier: MPL-2.0
// Agent ledger view: the pure model (what the server sends, grouping, counters, what a person may do) and the strings.
// Fictional names only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/ledger-model.js';

const row = (o = {}) => ({ id: 1, subject: 'file:src/app/db.py', outcome: 'failed', approach: 'add an index', reason: 'no gain', trust: 'machine_verified',
  confidence: 0.7, times: 3, repeated_after_warning: 1, contradicted: false, stale: false, support: 2, last_seen: '2026-12-01',
  expires: '2027-01-15', status: 'live', agent: 'writer', evidence: ['commit:abc1234', 'pr:12'], ...o });

test('normalize: the contract, junk and unknown values', () => {
  const d = M.normalize({ entries: [row(), { id: 0, approach: 'dropped: no id' }, row({ id: 2, outcome: 'great', trust: 'god', status: 'x', times: 0 }), 'junk'], more: true });
  assert.equal(d.entries.length, 2);
  assert.deepEqual([d.entries[1].outcome, d.entries[1].trust, d.entries[1].status, d.entries[1].times], ['partial', 'agent_reported', 'live', 1]);
  assert.equal(d.more, true);
  for (const junk of [null, undefined, 'x', 7, [], { entries: 'no' }]) assert.deepEqual(M.normalize(junk), { entries: [], more: false });
});

test('group and totals: failures first, the repeat counters add up', () => {
  const es = M.normalize({ entries: [row(), row({ id: 2, outcome: 'worked', times: 1 }), row({ id: 3, times: 2, repeated_after_warning: 0 })] }).entries;
  const g = M.group(es);
  assert.deepEqual([g.failed.length, g.partial.length, g.worked.length], [2, 0, 1]);
  assert.deepEqual(M.totals(es), { failed: 2, partial: 0, worked: 1, again: 3, afterWarning: 1 });
  assert.equal(M.sameFailureAgain(es[1]), 0);
});

test('daysLeft: whole days, never negative, null when unknown', () => {
  const e = M.normalizeEntry(row());
  assert.equal(M.daysLeft(e, Date.parse('2027-01-10')), 5);
  assert.equal(M.daysLeft(e, Date.parse('2027-03-01')), 0);
  assert.equal(M.daysLeft(M.normalizeEntry(row({ expires: '' }))), null);
});

test('actionsFor: a confirmed entry cannot be confirmed again, an archived one has no action', () => {
  assert.deepEqual(M.actionsFor(M.normalizeEntry(row())), ['confirm', 'correct', 'archive']);
  assert.deepEqual(M.actionsFor(M.normalizeEntry(row({ trust: 'person_confirmed' }))), ['correct', 'archive']);
  assert.deepEqual(M.actionsFor(M.normalizeEntry(row({ status: 'archived' }))), []);
});

test('reviewBody: only a correction carries a reason, and a failure needs one', () => {
  assert.deepEqual(M.reviewBody('nova', 'confirm'), { project: 'nova', action: 'confirm' });
  assert.deepEqual(M.reviewBody('nova', 'correct', { outcome: 'partial', reason: ' only under load ', current: { outcome: 'failed', reason: 'x' } }),
    { project: 'nova', action: 'correct', outcome: 'partial', reason: 'only under load' });
  assert.throws(() => M.reviewBody('nova', 'correct', { outcome: 'failed', reason: '', current: { outcome: 'worked', reason: '' } }), /reason_required/);
  assert.throws(() => M.reviewBody('nova', 'delete'), /bad action/);
});

test('isOff: the server without the ledger answers 503 or has no route', () => {
  assert.equal(M.isOff({ status: 503 }), true);
  assert.equal(M.isOff({ status: 404 }), true);
  assert.equal(M.isOff({ status: 500 }), false);
});

test('strings: every key the view uses exists in both languages', () => {
  const src = readFileSync(new URL('../js/tabs/ledger-view.js', import.meta.url), 'utf8') + readFileSync(new URL('../js/tabs/sessioni.js', import.meta.url), 'utf8');
  const keys = new Set([...src.matchAll(/t\('(tab\.sessioni\.ledger\.[a-z_.]+)'/g)].map(m => m[1]));
  for (const o of M.OUTCOMES) keys.add(`tab.sessioni.ledger.outcome.${o}`);
  for (const x of M.TRUSTS) keys.add(`tab.sessioni.ledger.trust.${x}`);
  for (const a of M.ACTIONS) { keys.add(`tab.sessioni.ledger.action.${a}`); keys.add(`tab.sessioni.ledger.done.${a}`); }
  for (const v of ['sessions', 'ledger']) keys.add(`tab.sessioni.ledger.toggle_${v}`);
  for (const lang of ['en', 'it']) {
    const cat = JSON.parse(readFileSync(new URL(`../locales/${lang}.json`, import.meta.url), 'utf8'));
    for (const k of keys) {
      const v = k.split('.').reduce((o, p) => (o ? o[p] : undefined), cat);
      assert.equal(typeof v, 'string', `${lang}: ${k}`);
    }
  }
});
