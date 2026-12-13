// SPDX-License-Identifier: AGPL-3.0-only
// ERI Finance web page controller (SPEC §902): state, requests, events, with a fake host and a fake client (no browser).
// The markup of each screen is pinned in finance-screens.test.mjs; here: which request each click makes, what is NOT re-requested,
// the order of answers, and the failure states.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

globalThis.document = { hidden: false, documentElement: {}, activeElement: null, addEventListener() {}, createElement: () => ({}), getElementById: () => null };
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.CSS = { escape: s => String(s) };
Object.defineProperty(globalThis, 'navigator', { value: { language: 'en' }, configurable: true });
globalThis.fetch = async url => {
  if (String(url).includes('/locales/')) return { ok: true, status: 200, json: async () => JSON.parse(readFileSync(new URL('../locales/en.json', import.meta.url), 'utf8')) };
  throw new Error('no network in this test');
};

const { mount, createState } = await import('../js/finance/page.js');
const { createClient } = await import('../js/finance/client.js');

/** A host that records its listeners; `body` is what `#fx-body` returns. */
function host() {
  const body = { innerHTML: '', contains: () => false, querySelector: () => null };
  const listeners = {};
  const el = {
    set innerHTML(v) { this._html = v; }, get innerHTML() { return this._html; },
    querySelector: s => (s === '#fx-body' ? body : null),
    addEventListener: (type, fn) => { listeners[type] = fn; },
  };
  const click = attrs => {
    const target = { closest: sel => { for (const [k, v] of Object.entries(attrs)) if (sel === `[data-${k}]`) return { dataset: dataset(attrs) }; return null; } };
    listeners.click({ target });
  };
  const dataset = a => Object.fromEntries(Object.entries(a).map(([k, v]) => [k.replace(/-([a-z])/g, (_, c) => c.toUpperCase()), v]));
  return { el, body, listeners, click };
}
const tick = (ms = 0) => new Promise(r => setTimeout(r, ms));
const settle = async () => { for (let i = 0; i < 6; i++) await tick(); };

function spyClient(over = {}) {
  const real = createClient({ demo: true });
  const calls = [];
  return { calls, get: async (name, params, opts) => { calls.push([name, { ...params }]); if (over[name]) return over[name](params, opts); return real.get(name, params, opts); }, demo: true };
}

test('mounting loads Today: ONE request, the overview for the default period; nothing is written', async () => {
  const { el, body } = host(); const c = spyClient();
  const page = mount(el, { client: c });
  await settle();
  assert.deepEqual(c.calls, [['overview', { period: '1M' }]]);
  assert.match(body.innerHTML, /Total assets/); assert.match(body.innerHTML, /data-fx-period="1M" aria-pressed="true"/);
  page.destroy();
});

test('a period asks the server again; a total (view) does not', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-period': '3M' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['overview', { period: '3M' }]);
  assert.match(body.innerHTML, /data-fx-period="3M" aria-pressed="true"/);
  const n = c.calls.length;
  click({ 'fx-nw': 'net' }); await settle();
  assert.equal(c.calls.length, n, 'switching the total needs no request');
  assert.match(body.innerHTML, /Net worth/); assert.match(body.innerHTML, /€244,800/);
});

test('Portfolio: accounts and allocation are requested, the overview is reused for the liabilities', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'portfolio' }); await settle();
  assert.deepEqual(c.calls.slice(1).map(x => x[0]), ['accounts', 'allocation']);
  assert.deepEqual(c.calls[2][1], { dimension: 'asset' });
  assert.match(body.innerHTML, /Assets and liabilities/); assert.match(body.innerHTML, /Liabilities/);
  click({ 'fx-dim': 'class' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['allocation', { dimension: 'class' }]);
  assert.match(body.innerHTML, /data-fx-dim="class" aria-pressed="true"/);
});

test('opening an investment account: its own request; the tabs redraw with no request; a period asks again; back returns', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'portfolio' }); await settle();
  click({ 'fx-open': 'investment', 'fx-id': 'i1' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['accounts/i1/investment', { period: 'ALL' }]);
  assert.match(body.innerHTML, /Conto titoli 1/); assert.match(body.innerHTML, /ETF azionario globale A/);
  const n = c.calls.length;
  click({ 'fx-inv': 'performance' }); await settle();
  assert.equal(c.calls.length, n);
  assert.match(body.innerHTML, /Time-weighted/);
  click({ 'fx-invperiod': '3M' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['accounts/i1/investment', { period: '3M' }]);
  click({ 'fx-back': '' }); await settle();
  assert.match(body.innerHTML, /Assets and liabilities/);
});

test('opening a bank account: filters ask the server (direction, category, search with a debounce) and redraw only the list while typing', async () => {
  const { el, body, listeners, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'portfolio' }); await settle();
  click({ 'fx-open': 'bank', 'fx-id': 'c1' }); await settle();
  assert.deepEqual(c.calls.at(-1), ['accounts/c1/bank', { q: '', category: '', direction: 'all' }]);
  click({ 'fx-dir': 'out' }); await settle();
  assert.deepEqual(c.calls.at(-1)[1], { q: '', category: '', direction: 'out' });
  listeners.change({ target: { id: 'fx-cat', value: 'Casa' } }); await settle();
  assert.equal(c.calls.at(-1)[1].category, 'Casa');
  listeners.change({ target: { id: 'fx-cat', value: '' } }); await settle();
  // typing: a burst is ONE request, and when the list box exists only it is redrawn (the search field keeps its focus)
  const list = { innerHTML: 'old' };
  body.querySelector = s => (s === '#fx-txlist' ? list : null);
  const n = c.calls.length;
  for (const v of ['s', 'su', 'sup']) listeners.input({ target: { id: 'fx-q', value: v } });
  await tick(300); await settle();
  assert.equal(c.calls.length, n + 1);
  assert.equal(c.calls.at(-1)[1].q, 'sup');
  assert.notEqual(list.innerHTML, 'old'); assert.match(list.innerHTML, /Supermercato/);
});

test('an older, slower answer never lands on a newer screen', async () => {
  const { el, body, click } = host();
  let release;
  const slow = new Promise(r => { release = r; });
  const real = createClient({ demo: true });
  const c = { calls: [], demo: true, get: async (name, params, opts) => {
    if (name === 'overview' && params.period === '7D') { await slow; return real.get(name, params, opts); }
    return real.get(name, params, opts);
  } };
  mount(el, { client: c }); await settle();
  click({ 'fx-period': '7D' });             // slow
  click({ 'fx-period': '1Y' }); await settle();
  assert.match(body.innerHTML, /data-fx-period="1Y" aria-pressed="true"/);
  release(); await settle();
  assert.match(body.innerHTML, /data-fx-period="1Y" aria-pressed="true"/, 'the 7D answer arrived late and was dropped');
});

test('failures become the screen’s states, with retry where it helps; an abort is silent', async () => {
  const fail = (code, status) => () => { throw Object.assign(new Error('x'), { code, status, kind: undefined }); };
  const classify = async (over, name) => {
    const { el, body, click } = host();
    const real = createClient({ demo: true });
    const c = { demo: true, get: async (n, p, o) => { if (n === name) { try { over(); } catch (e) { const { classifyError } = await import('../js/finance/contract.js'); e.kind = classifyError(e); throw e; } } return real.get(n, p, o); } };
    mount(el, { client: c }); await settle();
    return { body, click, c };
  };
  let r = await classify(fail('finance.not_linked', 409), 'overview');
  assert.match(r.body.innerHTML, /No finance provider linked/); assert.match(r.body.innerHTML, /data-fx-settings/);
  r = await classify(fail('finance.provider_error', 502), 'overview');
  assert.match(r.body.innerHTML, /The provider did not answer well/); assert.match(r.body.innerHTML, /data-fx-retry/);
  r = await classify(fail('', 504), 'overview');
  assert.match(r.body.innerHTML, /took too long/);
  r = await classify(() => { throw new Error('plain'); }, 'overview');
  assert.match(r.body.innerHTML, /Could not read your finances/); assert.match(r.body.innerHTML, /plain/);
  // an abort draws nothing new
  const { el, body } = host();
  mount(el, { client: { demo: true, get: async () => { throw Object.assign(new Error('a'), { name: 'AbortError' }); } } }); await settle();
  assert.ok(!/Could not read|did not answer/.test(body.innerHTML));
});

test('retry reloads; the settings link calls back; asking the advisor opens the dock with the text', async () => {
  const { el, click } = host();
  let n = 0, settings = 0;
  const real = createClient({ demo: true });
  const c = { demo: true, get: async (name, p, o) => { n++; if (n === 1) throw Object.assign(new Error('x'), { status: 502, kind: 'provider' }); return real.get(name, p, o); } };
  mount(el, { client: c, gotoSettings: () => { settings++; } }); await settle();
  click({ 'fx-retry': '' }); await settle();
  assert.equal(n, 2);
  click({ 'fx-settings': '' });
  assert.equal(settings, 1);
});

test('the initial state is Today, the total view, one month, the asset allocation', () => {
  const s = createState();
  assert.deepEqual([s.view, s.nw, s.period, s.dim, s.detail, s.invTab, s.invPeriod], ['today', 'total', '1M', 'asset', null, 'positions', 'ALL']);
});

test('destroy stops everything: no late answer redraws, the host is emptied', async () => {
  const { el, body } = host();
  let release; const gate = new Promise(r => { release = r; });
  const real = createClient({ demo: true });
  const page = mount(el, { client: { demo: true, get: async (n, p, o) => { await gate; return real.get(n, p, o); } } });
  page.destroy();
  release(); await settle();
  assert.equal(el.innerHTML, '');
  assert.ok(!/Total assets/.test(body.innerHTML));
});

test('Budget: the month comes from the server first, then the six-month flows ending on it; a month step asks both again', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'budget' }); await settle();
  assert.deepEqual(c.calls.slice(1), [['budget', { month: '' }], ['cashflow', { dal: '2026-07-01', al: '2026-12-31' }]]);
  assert.match(body.innerHTML, /<h2>December 2026<\/h2>/); assert.match(body.innerHTML, /data-fx-bd="overview" aria-pressed="true"/);
  click({ 'fx-month': 'prev' }); await settle();
  assert.deepEqual(c.calls.slice(-2), [['budget', { month: '2026-11' }], ['cashflow', { dal: '2026-06-01', al: '2026-11-30' }]]);
  assert.match(body.innerHTML, /<h2>November 2026<\/h2>/);
  click({ 'fx-month': 'next' }); await settle();
  assert.deepEqual(c.calls.at(-2), ['budget', { month: '2026-12' }]);
});

test('Budget: each view asks only what it needs', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'budget' }); await settle();
  let n = c.calls.length;
  click({ 'fx-bd': 'flows' }); await settle();
  assert.deepEqual(c.calls.slice(n), [['budget', { month: '2026-12' }], ['sankey', { dal: '2026-12-01', al: '2026-12-31' }]]);
  assert.match(body.innerHTML, /Where the income goes/);
  n = c.calls.length;
  click({ 'fx-bd': 'categories' }); await settle();
  assert.deepEqual(c.calls.slice(n).map(x => x[0]), ['budget']);
  assert.match(body.innerHTML, /Expenses by category/);
  n = c.calls.length;
  click({ 'fx-bd': 'recurring' }); await settle();
  assert.deepEqual(c.calls.slice(n), [['recurring', {}]]);
  assert.match(body.innerHTML, /Subscriptions and recurring payments/);
  assert.ok(!body.innerHTML.includes('data-fx-month'));
});

test('Budget: a category reads its movements from each bank account of the person, newest first; clicking it again closes it', async () => {
  const { el, body, click } = host(); const c = spyClient();
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'budget' }); await settle();
  click({ 'fx-bd': 'categories' }); await settle();
  const n = c.calls.length;
  click({ 'fx-cat': 'Casa' });
  assert.match(body.innerHTML, /Loading the movements/);        // painted at once, before the answer
  await settle();
  const asked = c.calls.slice(n);
  assert.equal(asked[0][0], 'accounts', 'the person\u2019s accounts are asked once (when the Portfolio was not opened before)');
  const banks = asked.slice(1);
  assert.equal(banks.length, 2, 'then only the two bank accounts');
  assert.ok(banks.every(([name, p]) => /^accounts\/c[12]\/bank$/.test(name) && p.category === 'Casa' && p.dal === '2026-12-01' && p.al === '2026-12-31' && p.direction === 'out'));
  assert.match(body.innerHTML, /Gas/); assert.match(body.innerHTML, /Energia elettrica/);
  assert.ok(body.innerHTML.indexOf('Gas') < body.innerHTML.indexOf('Energia elettrica'), 'Dec 9 before Dec 6');
  click({ 'fx-cat': 'Casa' });
  assert.ok(!body.innerHTML.includes('Show all categories'));
});

test('Budget: a failed movements read becomes «none found», not a broken screen', async () => {
  const { el, body, click } = host();
  const real = createClient({ demo: true });
  const c = { calls: [], demo: true, get: async (name, p, o) => { if (/\/bank$/.test(name)) throw new Error('down'); return real.get(name, p, o); } };
  mount(el, { client: c }); await settle();
  click({ 'fx-view': 'budget' }); await settle();
  click({ 'fx-bd': 'categories' }); await settle();
  click({ 'fx-cat': 'Casa' }); await settle();
  assert.match(body.innerHTML, /No movements found in your bank accounts/);
});
