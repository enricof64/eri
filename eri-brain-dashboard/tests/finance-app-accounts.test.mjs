// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet } from '../js/finance/demo.js';
import { accounts, holdings } from '../js/finance-app/view-accounts.js';
import { views } from '../js/finance-app/views.js';
import { makeApp } from './_finance-app-h.mjs';

const client = (over = {}) => ({ get: async (name, params) => { if (over[name]) return over[name](params); return JSON.parse(JSON.stringify(demoGet(name, params))); } });
const prefs = (p = {}) => ({ hidden: false, person: 'me', range: '1Y', ...p });
const ctx = (lang = 'en', hidden = false) => ({ h: makeApp(lang, { hidden }), width: 1000 });
const route = (name, id = '') => ({ name, id });

test('accounts list: groups with totals, links only where a detail exists, a name filter hook, both languages', async () => {
  const data = await accounts.load({ client: client(), route: route('accounts'), prefs: prefs() });
  for (const lang of ['en', 'it']) {
    const html = accounts.render(data, ctx(lang));
    assert.match(html, /href="#\/accounts\/c1"/); assert.match(html, /href="#\/accounts\/i1"/);
    assert.ok(!/href="#\/accounts\/a-home-a"/.test(html), 'a hand-valued asset has no detail link');
    assert.match(html, /id="fa-acc-q"/); assert.match(html, /data-acc-name="conto corrente 1/);
    assert.match(html, /aria-current="page"/);
    assert.ok(!/undefined|NaN|\[object/.test(html));
  }
});

test('investment detail: positions table sortable (aria-sort), movements with a type filter, dividends chart + table', async () => {
  const data = await accounts.load({ client: client(), route: route('accounts', 'i1'), prefs: prefs() });
  assert.equal(data.kind, 'investment');
  const html = accounts.render(data, ctx());
  assert.match(html, /aria-sort="descending"/);
  assert.match(html, /data-sort="gain"/);
  assert.match(html, /href="#\/holdings\/ETFG"/);
  assert.match(html, /id="fa-mv-type"/); assert.match(html, /data-type="dividend"/);
  assert.match(html, /<svg [^>]*role="img"/);
  assert.match(html, /<details class="fa-tbl">/);
});

test('bank detail: ledger by day, direction words next to the arrow, search and filters present; hidden masks every amount', async () => {
  const data = await accounts.load({ client: client(), route: route('accounts', 'c1'), prefs: prefs() });
  assert.equal(data.kind, 'bank');
  const html = accounts.render(data, ctx());
  assert.match(html, /id="fa-bank-q"/); assert.match(html, /data-bdir="out"/); assert.match(html, /id="fa-bank-cat"/);
  assert.match(html, /Stipendio/);
  assert.match(html, /<span class="fa-sr">Income<\/span>/); assert.match(html, /<span class="fa-sr">Expenses<\/span>/);
  assert.match(html, /scope="rowgroup"/);
  const hid = accounts.render(data, ctx('en', true));
  assert.ok(!/€/.test(hid)); assert.ok(!/\d[.,]\d{3}\b/.test(hid)); assert.match(hid, /Stipendio/);
});

test('bank filter parameters go to the server as the contract names them', async () => {
  const calls = [];
  const c = { get: async (name, params) => { calls.push([name, params]); return JSON.parse(JSON.stringify(demoGet(name, params))); } };
  await accounts.load({ client: c, route: route('accounts', 'c1'), prefs: prefs() });
  assert.deepEqual(calls.map(x => x[0]), ['accounts', 'accounts/c1/bank']);
  const bank = demoGet('accounts/c1/bank', { q: 'super', direction: 'out' });
  assert.ok(bank.matched < bank.count && bank.matched > 0);
});

test('unknown account is not_found; a hand-valued account says there is no detail; family mode explains', async () => {
  await assert.rejects(() => accounts.load({ client: client(), route: route('accounts', 'nope'), prefs: prefs() }), e => e.kind === 'not_found');
  const other = await accounts.load({ client: client(), route: route('accounts', 'a-car'), prefs: prefs() });
  assert.match(accounts.render(other, ctx()), /valued by hand/);
  const fam = await accounts.load({ client: client({ accounts: async () => { throw new Error('must not be called'); } }), route: route('accounts'), prefs: prefs({ person: 'family' }) });
  assert.match(accounts.render(fam, ctx()), /Accounts are personal/);
});

test('holdings: one list across investment accounts, sortable, filterable, concentration line, links to the detail', async () => {
  const data = await holdings.load({ client: client(), route: route('holdings'), prefs: prefs() });
  assert.ok(data.all.length >= 4);
  const html = holdings.render(data, ctx());
  assert.match(html, /href="#\/holdings\/ETFG"/); assert.match(html, /id="fa-hold-q"/);
  assert.match(html, /Concentration:/);
  assert.match(html, /aria-current="page"/);
  const hid = holdings.render(data, ctx('en', true));
  assert.ok(!/€/.test(hid)); assert.ok(!/\d[.,]\d{3}\b/.test(hid));
  assert.match(hid, /%/, 'weights stay');
});

test('holdings: a failing account is reported, the others still list', async () => {
  const data = await holdings.load({ client: client({ 'accounts/i2/investment': async () => { throw Object.assign(new Error('x'), { kind: 'provider' }); } }), route: route('holdings'), prefs: prefs() });
  assert.equal(data.failed, 1);
  assert.match(holdings.render(data, ctx()), /may be incomplete/);
});

test('holding detail: per-account table, movements and dividends of that symbol only; unknown is not_found', async () => {
  const data = await holdings.load({ client: client(), route: route('holdings', 'ETFE'), prefs: prefs() });
  const html = holdings.render(data, ctx());
  assert.match(html, /ETF Europa C/);
  assert.match(html, /id="fa-hd-acc"/);
  assert.ok(!/ETFG<\/span>/.test(html.split('fa-hd-mv')[1] || ''), 'movements of another symbol are not listed');
  await assert.rejects(() => holdings.load({ client: client(), route: route('holdings', 'NOPE'), prefs: prefs() }), e => e.kind === 'not_found');
});

test('views registry: accounts and holdings are the real screens', () => {
  assert.equal(views.accounts, accounts); assert.equal(views.holdings, holdings);
});
