// SPDX-License-Identifier: AGPL-3.0-only
// ERI Finance web, the Household (SPEC §911): what the screen shows and, above all, what it can never show.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { makeH } from './_finance-h.mjs';
import { demoGet, demoPut } from '../js/finance/demo.js';
import { viewPath } from '../js/finance/contract.js';
import { createClient } from '../js/finance/client.js';
import { renderHousehold, renderShell } from '../js/finance/screens.js';

const h = makeH('en');
const hi = makeH('it');
const st = (o = {}) => ({ view: 'household', nw: 'total', period: '1M', caps: { household: true }, ...o });
const clean = s => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), 'bad token');

test('the path and the one write are allowed, and nothing else is', () => {
  assert.equal(viewPath('household'), '/v1/finance/view/household');
  assert.equal(viewPath('household/consent'), '/v1/finance/view/household/consent');
  assert.throws(() => viewPath('household/other'));
});

test('the Household tab exists only when the server says it applies', () => {
  const d = demoGet('overview', {});
  assert.match(renderShell(st(), d, h), /data-fx-view="household"/);
  assert.doesNotMatch(renderShell(st({ caps: {} }), d, h), /data-fx-view="household"/);
  assert.doesNotMatch(renderShell({ ...st(), caps: undefined }, d, h), /data-fx-view="household"/);
});

test('nobody shares yet: the switch is off, a missing figure is a word and not a zero', () => {
  demoPut('household/consent', { include: false });
  const html = renderHousehold(demoGet('household'), st(), h);
  clean(html);
  assert.match(html, /data-fx-share="on"/); assert.match(html, /aria-pressed="false"/);
  assert.match(html, /Not shared/);                                       // alice
  assert.match(html, /€54,300/);                                          // bob shares, so his net total is there
  assert.match(html, /Not counted: not everyone shares/);                 // the joint account waits for both
});

test('both sharing: the joint account is counted once, the totals carry a basis, the switch offers to stop', () => {
  const d = demoPut('household/consent', { include: true });
  const html = renderHousehold(d, st(), h);
  clean(html);
  assert.match(html, /data-fx-share="off"/); assert.match(html, /Stop sharing/);
  assert.match(html, /Counted once/); assert.doesNotMatch(html, /Not counted/);
  assert.match(html, /<b>Includes:<\/b> alice, bob, Joint account/);
  assert.match(html, /\(you\)/);
  demoPut('household/consent', { include: false });
});

test('the screen has no field for another adult\'s accounts, movements, categories or merchants', () => {
  const d = demoGet('household');
  const keys = new Set(JSON.stringify(d, (k, v) => (k ? (Array.isArray(v) ? v : v) : v)).match(/"([a-z_]+)":/g).map(x => x.slice(1, -2)));
  for (const forbidden of ['categories', 'category', 'merchant', 'counterparty', 'description', 'transactions', 'movements', 'accounts'])
    assert.ok(!keys.has(forbidden), forbidden);
  assert.match(renderHousehold(d, st(), h), /Nobody sees another adult/);
});

test('names from the data are escaped', () => {
  const d = demoGet('household');
  d.members[1].person = '<img src=x onerror=1>'; d.joint[0].name = '<b>x</b>';
  const html = renderHousehold(d, st(), h);
  assert.doesNotMatch(html, /<img src=x/); assert.doesNotMatch(html, /<b>x<\/b>/);
});

test('old figures say how old they are, and a person who just switched on is waiting, not zero', () => {
  const d = demoGet('household');
  d.members[1].stale_days = 12;
  d.members[0].shared = true; d.members[0].waiting = true; d.members[0].total = null; d.members[0].net = null; d.my_sharing = true;
  const html = renderHousehold(d, st(), h);
  clean(html);
  assert.match(html, /12 days old/); assert.match(html, /Waiting for figures/); assert.match(html, /will appear as soon as they are read/);
});

test('every screen renders in Italian too', () => {
  const html = renderHousehold(demoGet('household'), st(), hi);
  clean(html);
  assert.match(html, /Condividi con la mia famiglia/); assert.match(html, /Non condiviso/);
});

test('the client sends the switch as a PUT with exactly one boolean; the demo needs no network', async () => {
  const seen = [];
  const c = createClient({ transport: async (path, o) => { seen.push([path, o.method, o.body]); return demoGet('household'); } });
  await c.put('household/consent', { include: true });
  assert.deepEqual(seen, [['/v1/finance/view/household/consent', 'PUT', { include: true }]]);
  const d = createClient({ demo: true });
  assert.equal((await d.put('household/consent', { include: true })).my_sharing, true);
  await d.put('household/consent', { include: false });
  await assert.rejects(() => d.put('household/other', {}));
});

test('the status of the page asks for the household only when it is declared', () => {
  const src = readFileSync(new URL('../js/finance/page.js', import.meta.url), 'utf8');
  assert.match(src, /st\.caps = \(status && status\.capabilities\)/);
});

test('the advisor is told which screen is open (no context typed into the question)', async () => {
  const { readFileSync: rd } = await import('node:fs');
  globalThis.document = { hidden: false, documentElement: {}, activeElement: null, addEventListener() {}, createElement: () => ({}), getElementById: () => null };
  globalThis.localStorage = { getItem: () => null, setItem() {} };
  globalThis.CSS = { escape: s => String(s) };
  Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true });
  globalThis.fetch = async url => {
    if (String(url).includes('/locales/')) return { ok: true, status: 200, json: async () => JSON.parse(rd(new URL('../locales/en.json', import.meta.url), 'utf8')) };
    throw new Error('no network');
  };
  const { mount } = await import('../js/finance/page.js');
  const seen = [];
  const body = { innerHTML: '', contains: () => false, querySelector: () => null };
  const el = { set innerHTML(v) { this._h = v; }, get innerHTML() { return this._h; }, querySelector: s => (s === '#fx-body' ? body : null), addEventListener() {} };
  const page = mount(el, { client: createClient({ demo: true }), setContext: l => seen.push(l) });
  for (let i = 0; i < 8; i++) await new Promise(r => setTimeout(r, 0));
  assert.ok(seen.length >= 1 && seen.at(-1).includes('Today'), JSON.stringify(seen));
  page.destroy();
});
