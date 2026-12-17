// SPDX-License-Identifier: MPL-2.0
// ERI Finance web page controller, the plan views (SPEC 943, B6): which request each view makes, the write path (prepare then write with the
// frozen revision), the states, and that with the flags off the page asks nothing new. Fake host and client, invented data.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.document = { hidden: false, documentElement: {}, activeElement: null, addEventListener() {}, createElement: () => ({}), getElementById: id => globalThis.__inputs?.[id] || null };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.CSS = { escape: s => String(s) };
Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true });
globalThis.fetch = async url => {
  if (String(url).includes('/locales/')) return { ok: true, status: 200, json: async () => JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8')) };
  throw new Error('no network in this test');
};
const { mount } = await import('../js/finance/page.js');
const F = await import('./_finance-plan-fixtures.mjs');

function host() {
  const body = { innerHTML: '', contains: () => false, querySelector: () => null };
  const listeners = {};
  const el = { set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; }, querySelector: s => (s === '#fx-body' ? body : null), addEventListener: (type, fn) => { listeners[type] = fn; } };
  const ds = a => Object.fromEntries(Object.entries(a).map(([k, v]) => [k.replace(/-([a-z])/g, (_, c) => c.toUpperCase()), v]));
  const click = attrs => listeners.click({ target: { closest: sel => { for (const k of Object.keys(attrs)) if (sel === `[data-${k}]`) return { dataset: ds(attrs) }; return null; } } });
  const submit = () => listeners.submit({ target: { matches: s => s === '[data-fx-af-form]' }, preventDefault() {} });
  return { el, body, click, submit };
}
const tick = () => new Promise(r => setTimeout(r, 0));
const settle = async () => { for (let i = 0; i < 8; i++) await tick(); };
const CAPS = { envelopes: true, daily_spend: true, transfer_links: true, subscriptions: true, affordability: true };
const BASE = { 'budget': F.budget, 'envelopes': F.envelopes, 'daily-spend': F.daily, 'waterfall': F.waterfall, 'transfers': F.transfers, 'subscriptions': F.subs, 'affordability': F.afford, 'daily-spend/day': F.dayMov,
  'overview': { meta: { provider: 'native', as_of: '2026-12-15', currency: 'EUR' }, net_worth: { totals: [], history: [] }, goals: [], movers: [], attention: [] } };

function client(over = {}, posts = []) {
  const calls = [];
  return { calls, posts, demo: false,
    get: async (name, params) => { calls.push([name, { ...params }]); if (over[name]) return over[name](params); if (name in BASE) return JSON.parse(JSON.stringify(BASE[name])); throw Object.assign(new Error('x'), { status: 404, code: 'finance.view_disabled' }); },
    post: async (name, body) => { posts.push([name, JSON.parse(JSON.stringify(body))]); if (over.post) return over.post(name, body); return name === 'plan/prepare' ? { rev: 'r1', preview: 'p' } : { ok: true, message: 'done' }; } };
}
const open = async (c, bd) => { const x = host(); const page = mount(x.el, { client: c, status: { capabilities: CAPS } }); await settle(); x.click({ 'fx-view': 'budget' }); await settle(); x.click({ 'fx-bd': bd }); await settle(); return { ...x, page }; };

test('Limits: the budget (for the server month) then the envelopes of that month; the screen has the bars', async () => {
  const c = client(); const { body } = await open(c, 'limits');
  assert.deepEqual(c.calls.slice(-2), [['budget', { month: '2026-12' }], ['envelopes', { month: '2026-12' }]]);
  assert.match(body.innerHTML, /class="fx-chart fx-pace"/);
});

test('Month: heatmap and waterfall are read separately; one failing leaves the other on screen; a day tap needs no request', async () => {
  const c = client({ waterfall: () => { throw Object.assign(new Error('x'), { status: 502 }); } }); const { body, click } = await open(c, 'month');
  assert.deepEqual(c.calls.slice(-2).map(x => x[0]), ['daily-spend', 'waterfall']);
  assert.match(body.innerHTML, /class="fx-hm"/); assert.match(body.innerHTML, /role="alert"/);
  click({ 'fx-day': '2026-12-03' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['daily-spend/day', { day: '2026-12-03' }]);
  assert.match(body.innerHTML, /Dec 3, 2026: €80\.00 in 2 payments/); assert.match(body.innerHTML, /Spending on Dec 3, 2026/); assert.match(body.innerHTML, /Bakery/);
  const n = c.calls.length;
  click({ 'fx-day': '2026-12-03' }); await settle();
  assert.equal(c.calls.length, n, 'closing the day asks nothing'); assert.ok(!/Spending on Dec 3/.test(body.innerHTML));
});

test('Transfers and Subscriptions ask their own route and no month', async () => {
  const c = client(); await open(c, 'transfers'); assert.deepEqual(c.calls.at(-1), ['transfers', {}]);
  const d = client(); const { body } = await open(d, 'subscriptions'); assert.deepEqual(d.calls.at(-1), ['subscriptions', {}]); assert.match(body.innerHTML, /Streamly/);
});

test('linking a queued pair: prepare first, then write with the frozen revision; the list is read again', async () => {
  const posts = []; const c = client({}, posts); const { click, body } = await open(c, 'transfers');
  const reads = c.calls.length;
  click({ 'fx-plan': 'transfer_link', 'fx-out': 't1', 'fx-in': 't2' }); await settle();
  assert.deepEqual(posts, [['plan/prepare', { operation: 'transfer_link', args: { out_tx: 't1', in_tx: 't2' } }], ['plan/write', { operation: 'transfer_link', args: { out_tx: 't1', in_tx: 't2', rev: 'r1' } }]]);
  assert.ok(c.calls.length > reads); assert.match(body.innerHTML, /Done\./);
});

test('undo a link, delete a rule, accept a suggested limit: the right operation and arguments', async () => {
  const posts = []; const c = client({}, posts); const { click } = await open(c, 'transfers');
  click({ 'fx-plan': 'transfer_unlink', 'fx-link': '7' }); await settle();
  click({ 'fx-plan': 'transfer_rule_set', 'fx-rule': '3' }); await settle();
  const w = posts.filter(p => p[0] === 'plan/write').map(p => [p[1].operation, p[1].args]);
  assert.deepEqual(w, [['transfer_unlink', { link_id: 7, rev: 'r1' }], ['transfer_rule_set', { delete: true, rule_id: 3, rev: 'r1' }]]);
  const p2 = []; const d = client({}, p2); const x = await open(d, 'limits');
  x.click({ 'fx-plan': 'limits_apply_suggested', 'fx-sugcat': 'Leisure', 'fx-sugtarget': '120' }); await settle();
  assert.deepEqual(p2[1][1].args, { items: [{ category: 'Leisure', target: 120 }], rev: 'r1' });
});

test('a refusal says why: cards required (403), data changed (409), anything else; nothing is hidden', async () => {
  for (const [status, re] of [[403, /phone approval/], [409, /changed in the meantime/], [500, /Could not save the change\./]]) {
    const c = client({ post: () => { throw Object.assign(new Error('no'), { status }); } }); const { click, body } = await open(c, 'transfers');
    click({ 'fx-plan': 'transfer_unlink', 'fx-link': '7' }); await settle();
    assert.match(body.innerHTML, re);
  }
});

test('affordability: a bad amount asks nothing; a good one asks once with the amount and shows the answer', async () => {
  const c = client(); const { submit, body } = await open(c, 'afford');
  const reads = c.calls.length;
  globalThis.__inputs = { 'fx-af-amount': { value: 'abc' }, 'fx-af-date': { value: '' } };
  submit(); await settle();
  assert.equal(c.calls.length, reads); assert.match(body.innerHTML, /role="alert"/);
  globalThis.__inputs = { 'fx-af-amount': { value: '500,50' }, 'fx-af-date': { value: '2026-12-31' } };
  submit(); await settle();
  assert.deepEqual(c.calls.at(-1), ['affordability', { amount: '500.50', date: '2026-12-31' }]);
  assert.match(body.innerHTML, /Yes, but tight/);
});

test('flags off: the Budget makes exactly the requests it made before, and has no plan view', async () => {
  const c = client(); const x = host(); mount(x.el, { client: c, status: { capabilities: {} } }); await settle();
  x.click({ 'fx-view': 'budget' }); await settle();
  assert.deepEqual(c.calls.map(r => r[0]), ['overview', 'budget', 'cashflow']);
  assert.ok(!/data-fx-bd="(limits|month|transfers|subscriptions|afford)"/.test(x.body.innerHTML));
  assert.equal(c.posts.length, 0);
});

test('a limit target typed on the screen: validated, then prepare and write with the id and the number; a bad amount sends nothing', async () => {
  const posts = []; const c = client({}, posts); const { click, body } = await open(c, 'limits');
  globalThis.__inputs = { 'fx-lim-e1': { value: 'abc' } };
  click({ 'fx-plan': 'limit_set', 'fx-envid': 'e1' }); await settle();
  assert.equal(posts.length, 0); assert.match(body.innerHTML, /Type an amount above zero/);
  globalThis.__inputs = { 'fx-lim-e1': { value: '450,5' } };
  click({ 'fx-plan': 'limit_set', 'fx-envid': 'e1' }); await settle();
  assert.deepEqual(posts.map(p => [p[0], p[1].operation, p[1].args]), [['plan/prepare', 'limit_set', { id: 'e1', target: 450.5 }], ['plan/write', 'limit_set', { id: 'e1', target: 450.5, rev: 'r1' }]]);
});

test('the auto-link switch sends the person\'s own setting and reloads; a refusal is said', async () => {
  const puts = []; const c = client(); c.put = async (n, b) => { puts.push([n, b]); };
  const { click } = await open(c, 'transfers');
  click({ 'fx-autolink': 'on' }); await settle();
  assert.deepEqual(puts, [['plan/setting', { transfers_auto: true }]]);
  const d = client(); d.put = async () => { throw Object.assign(new Error('x'), { status: 403 }); };
  const x = await open(d, 'transfers'); x.click({ 'fx-autolink': 'on' }); await settle();
  assert.match(x.body.innerHTML, /phone approval/);
});
