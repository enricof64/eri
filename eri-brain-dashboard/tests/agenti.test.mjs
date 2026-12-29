// SPDX-License-Identifier: MPL-2.0
// Agents page: the pure model over GET /v1/agents/activity, the shell entry that appears only with the module on,
// and the strings. Fictional names only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import * as M from '../js/tabs/agenti-model.js';
import * as SM from '../js/shell-model.js';

const row = (o = {}) => ({ kind: 'agent', id: 'ag1', name: 'Nova', state: 'working', detail: 'Monday report', since: 100, step_count: 2, open: { route: '/v1/agents/ag1/home' }, ...o });

test('normalize: the contract JSON, junk, and unknown values', () => {
  const d = M.normalize({ rows: [row(), row({ id: '', name: 'x' }), { id: 'c1', name: 'Luna', kind: 'future', state: 'loud', since: 'soon' }], degraded: ['mail', 7] });
  assert.equal(d.rows.length, 2);
  assert.deepEqual([d.rows[1].kind, d.rows[1].state, d.rows[1].since], ['agent', 'idle', 0]);
  assert.deepEqual(d.degraded, ['mail']);
  for (const junk of [null, undefined, 'x', 7, [], { rows: 'no' }]) assert.deepEqual(M.normalize(junk), { rows: [], degraded: [] });
});

test('split: running, waiting and failed are listed, idle and paused only counted', () => {
  const d = M.normalize({ rows: ['working', 'waiting', 'failed', 'paused', 'idle', 'idle'].map((s, i) => row({ id: `a${i}`, state: s })) });
  const s = M.split(d);
  assert.deepEqual(s.live.map(r => r.state), ['working', 'waiting', 'failed']);
  assert.equal(s.quiet, 3);
});

test('destination: one place per kind, none for a mail or consult row without a chat', () => {
  assert.deepEqual(M.destination(M.normalize({ rows: [row({ kind: 'consult', id: 't1', open: { route: 'brain://chat/c9' } })] }).rows[0]), { tab: 'chat', conversation: 'c9' });
  assert.deepEqual(M.destination(M.normalize({ rows: [row({ kind: 'crew', id: 't2', open: { route: '/v1/crews/runs/t2' } })] }).rows[0]), { tab: 'crews' });
  assert.deepEqual(M.destination(M.normalize({ rows: [row({ kind: 'code', id: 'abc123' })] }).rows[0]), { tab: 'chat', code: 'abc123' });
  assert.deepEqual(M.destination(M.normalize({ rows: [row()] }).rows[0]), { tab: 'chat', studio: 'roster' });
  assert.equal(M.destination(M.normalize({ rows: [row({ kind: 'mail', id: 'profile:x', open: { route: '/v1/mail/agents' } })] }).rows[0]), null);
  assert.equal(M.destination(M.normalize({ rows: [row({ kind: 'consult', id: 't3', open: { route: '' } })] }).rows[0]), null);
});

test('iconFor: a plain symbol name for every kind', () => {
  for (const k of M.KINDS) assert.match(M.iconFor(k), /^[a-z0-9_]+$/, k);
});

test('shell: listed only while the server says the module is on, right after the chat', () => {
  const ids = g => g.flatMap(x => x.items.map(i => i.id));
  assert.equal(SM.navGroups(false), SM.NAV);
  assert.equal(ids(SM.navGroups(false, { agents_activity: false })).includes('agenti'), false);
  assert.equal(ids(SM.navGroups(false, { crews: true })).includes('agenti'), false);
  const on = ids(SM.navGroups(false, { agents_activity: true }));
  assert.equal(on[on.indexOf('chat') + 1], 'agenti');
  assert.equal(SM.tabAllowed('agenti'), true);
});

test('strings: every key the page uses exists in both languages', () => {
  const src = readFileSync(new URL('../js/tabs/agenti.js', import.meta.url), 'utf8');
  const used = new Set([...src.matchAll(/t\('(tab\.agenti\.[a-z_.]+)'/g)].map(m => m[1]));
  for (const s of M.STATES) used.add(`tab.agenti.state.${s}`);
  for (const s of M.SOURCES) used.add(`tab.agenti.source.${s}`);
  used.add('nav.tab.agenti');
  for (const l of ['en', 'it']) {
    const j = JSON.parse(readFileSync(new URL(`../locales/${l}.json`, import.meta.url), 'utf8'));
    for (const k of used) assert.ok(k.split('.').reduce((o, p) => o && o[p], j) !== undefined || j[k] !== undefined, `${l} ${k}`);
  }
});
