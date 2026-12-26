// SPDX-License-Identifier: MPL-2.0
// A rename made elsewhere (or here) shows without a reload: the name is re-read when the tab comes back, the catalog
// strings pick it up, and the listeners that drew the old one are told. Invented names only.
import './_i18n-stub.mjs';
import test from 'node:test';
import assert from 'node:assert/strict';
import * as A from '../js/assistant.js';
import { t } from '../js/i18n.js';

function serve(initial) {
  const state = { name: initial, calls: 0 };
  globalThis.fetch = async () => { state.calls += 1; return { ok: true, json: async () => ({ assistant_name: state.name }) }; };
  return state;
}

test('the first read sets the catalog name and does not announce a change', async () => {
  A._resetForTests();
  serve('Nova');
  const seen = [];
  A.onAssistantName(n => seen.push(n));
  assert.equal(await A.assistantName(), 'Nova');
  assert.deepEqual(seen, []);
});

test('coming back after a rename elsewhere re-reads /v1/me and tells the listeners once', async () => {
  A._resetForTests();
  const srv = serve('Nova');
  await A.assistantName();
  const seen = [];
  A.onAssistantName(n => seen.push(n));
  srv.name = 'Luna';
  assert.equal(await A.refreshAssistantName({ now: 100000 }), 'Luna');
  assert.deepEqual(seen, ['Luna']);
  assert.equal(await A.assistantName(), 'Luna');
  // throttled: an immediate second return does not call the server again
  const calls = srv.calls;
  await A.refreshAssistantName({ now: 100500 });
  assert.equal(srv.calls, calls);
  assert.deepEqual(seen, ['Luna']);
});

test('an unreachable server keeps the name on screen', async () => {
  A._resetForTests();
  serve('Nova');
  await A.assistantName();
  globalThis.fetch = async () => { throw new Error('offline'); };
  assert.equal(await A.refreshAssistantName({ force: true }), 'Nova');
});

test('resetAssistantName(next) updates the strings and the listeners with no reload', async () => {
  A._resetForTests();
  serve('Nova');
  await A.assistantName();
  const seen = [];
  A.onAssistantName(n => seen.push(n));
  A.resetAssistantName('Luna');
  assert.deepEqual(seen, ['Luna']);
  assert.equal(await A.assistantName(), 'Luna');
  assert.equal(t('x.unknown', { assistantName: 'Luna' }, '{assistantName}!'), 'Luna!');
});

test('refreshOnReturn listens to visibility and focus once', async () => {
  A._resetForTests();
  const srv = serve('Nova');
  await A.assistantName();
  const doc = { visibilityState: 'visible', ls: {}, addEventListener(e, f) { this.ls[e] = f; } };
  const win = { ls: {}, addEventListener(e, f) { this.ls[e] = f; } };
  A.refreshOnReturn(doc, win);
  A.refreshOnReturn(doc, win);
  srv.name = 'Luna';
  const seen = [];
  A.onAssistantName(n => seen.push(n));
  doc.ls.visibilitychange();
  await new Promise(r => setTimeout(r, 5));
  assert.deepEqual(seen, ['Luna']);
});
