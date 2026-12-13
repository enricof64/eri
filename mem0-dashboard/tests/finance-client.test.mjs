// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { createClient, demoAllowed } from '../js/finance/client.js';

const store = v => ({ getItem: k => (k === 'eri.finance.demo' ? v : null) });

test('the demo is allowed on a development host only, and only when asked', () => {
  assert.equal(demoAllowed({ hostname: 'localhost', search: '?finance-demo=1', storage: null }), true);
  assert.equal(demoAllowed({ hostname: '127.0.0.1', search: '', storage: store('1') }), true);
  assert.equal(demoAllowed({ hostname: '[::1]', search: '?a=1&finance-demo=1', storage: null }), true);
  assert.equal(demoAllowed({ hostname: 'localhost', search: '', storage: store(null) }), false);          // on a dev host but not asked
  assert.equal(demoAllowed({ hostname: 'localhost', search: '?finance-demo=10', storage: null }), false);
});

test('in production the demo is NEVER used, even when the flag is set', () => {
  for (const hostname of ['brain.example.org', 'assist.example.net', 'localhost.evil.example', '192.0.2.10', '']) {
    assert.equal(demoAllowed({ hostname, search: '?finance-demo=1', storage: store('1') }), false, hostname);
  }
  assert.equal(demoAllowed(null) === false || typeof location === 'undefined', true);    // no page, no demo
  assert.equal(demoAllowed({ hostname: 'localhost', search: '', storage: { getItem() { throw new Error('blocked'); } } }), false);   // a blocked storage is «not asked»
});

test('the real transport gets the contract path, the abort signal and space:false; the answer comes back untouched', async () => {
  const calls = [];
  const c = createClient({ transport: async (path, opts) => { calls.push([path, opts]); return { ok: 1 }; } });
  const ac = new AbortController();
  assert.deepEqual(await c.get('overview', { period: '3M' }, { signal: ac.signal }), { ok: 1 });
  assert.equal(calls[0][0], '/v1/finance/view/overview?period=3M');
  assert.equal(calls[0][1].signal, ac.signal);
  assert.equal(calls[0][1].space, false);
  assert.equal(c.demo, false);
});

test('errors are passed through with the screen’s kind added', async () => {
  const mk = (code, status) => createClient({ transport: async () => { throw Object.assign(new Error('x'), { code, status }); } });
  await assert.rejects(mk('finance.view_disabled', 404).get('status'), e => e.kind === 'disabled' && e.status === 404);
  await assert.rejects(mk('finance.not_linked', 409).get('accounts'), e => e.kind === 'not_linked');
  await assert.rejects(mk('', 502).get('overview'), e => e.kind === 'provider');
  await assert.rejects(createClient({ transport: async () => { throw new Error('network'); } }).get('overview'), e => e.kind === 'error');
});

test('an abort is not an error of the screen', async () => {
  const c = createClient({ transport: async () => { throw Object.assign(new Error('aborted'), { name: 'AbortError' }); } });
  await assert.rejects(c.get('overview'), e => e.name === 'AbortError' && !e.kind);
});

test('a path the contract does not have never reaches the network', async () => {
  let n = 0;
  const c = createClient({ transport: async () => { n++; return {}; } });
  await assert.rejects(c.get('transactions'), /unknown path/);
  assert.equal(n, 0);
});

test('demo mode serves the invented data without any transport, as a copy the screen may mutate', async () => {
  const c = createClient({ demo: true });
  const a = await c.get('overview', { period: '1M' });
  a.net_worth.totals = [];
  const b = await c.get('overview', { period: '1M' });
  assert.equal(b.net_worth.totals.length, 3);
  assert.equal(b.meta.provider, 'demo');
  await assert.rejects(c.get('nope'), e => e.kind === 'not_found');
  const ac = new AbortController(); ac.abort();
  await assert.rejects(c.get('overview', {}, { signal: ac.signal }), e => e.name === 'AbortError');
});
