// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet } from '../js/finance/demo.js';
import { overview } from '../js/finance-app/view-overview.js';
import { views } from '../js/finance-app/views.js';
import { makeApp } from './_finance-app-h.mjs';

const client = (over = {}) => ({ get: async (name, params) => { if (over[name]) return over[name](params); return JSON.parse(JSON.stringify(demoGet(name, params))); } });
const rej = (kind, status = 502) => async () => { throw Object.assign(new Error(kind), { kind, status }); };
const prefs = (p = {}) => ({ hidden: false, person: 'me', range: '1Y', ...p });
const ctxFor = (lang, p) => ({ h: makeApp(lang, { hidden: !!(p && p.hidden) }), width: 1000 });

test('overview: loads the contract routes it needs and renders every card from the demo data, in both languages', async () => {
  const calls = [];
  const c = { get: async (name, params) => { calls.push(name); return JSON.parse(JSON.stringify(demoGet(name, params))); } };
  const data = await overview.load({ client: c, prefs: prefs(), signal: undefined });
  assert.deepEqual([...new Set(calls)].sort(), ['accounts', 'accounts/i1/investment', 'accounts/i2/investment', 'allocation', 'cashflow', 'categories', 'overview']);
  for (const lang of ['en', 'it']) {
    const html = overview.render(data, ctxFor(lang));
    for (const id of ['fa-nw', 'fa-changed', 'fa-alloc', 'fa-cash', 'fa-returns', 'fa-accounts', 'fa-goals']) assert.match(html, new RegExp(`id="${id}"`), `${lang}: ${id}`);
    assert.match(html, /<svg [^>]*role="img"/);
    assert.match(html, /class="fa-slice /);
    assert.match(html, /<details class="fa-tbl">/);
    assert.match(html, /data-range="1M"/); assert.match(html, /data-nwview="net"/);
    assert.ok(!/undefined|NaN|\[object/.test(html), lang);
    assert.match(html, /href="#\/accounts\/c1"/);
    assert.match(html, /<h2>[^<]+<\/h2>/);
  }
});

test('overview: hide amounts leaves no currency amount in the markup (text, aria, axes, tables)', async () => {
  const data = await overview.load({ client: client(), prefs: prefs(), signal: undefined });
  const html = overview.render(data, ctxFor('en', { hidden: true }));
  assert.ok(!/€/.test(html), 'no currency symbol');
  assert.ok(!/\d[.,]\d{3}\b/.test(html), 'no thousands-grouped number');
  assert.ok(!/\b\d{4,}\b/.test(html.replace(/\d{4}-\d{2}-\d{2}|\b20\d{2}\b/g, '')), 'no long number');
  assert.match(html, /••••/);
  assert.match(html, /amount hidden/);
  assert.match(html, /\d\.\d\d?%|\d+%/, 'percentages stay');
  const shown = overview.render(data, ctxFor('en'));
  assert.match(shown, /€/);
});

test('overview: a part that fails degrades in place and the rest stays; only `overview` itself is required', async () => {
  const data = await overview.load({ client: client({ allocation: rej('unavailable', 501), cashflow: rej('no_bank', 409), categories: rej('provider'), 'accounts/i1/investment': rej('timeout', 504) }), prefs: prefs(), signal: undefined });
  const html = overview.render(data, ctxFor('en'));
  assert.match(html, /id="fa-nw"/); assert.match(html, /id="fa-accounts"/);
  assert.match(html, /No allocation available/);
  assert.match(html, /No bank cash flow available/);
  assert.ok(!/class="fa-slice /.test(html));
  await assert.rejects(() => overview.load({ client: client({ overview: rej('disabled', 404) }), prefs: prefs(), signal: undefined }), e => e.kind === 'disabled');
  const bare = await overview.load({ client: client({ accounts: rej('provider') }), prefs: prefs(), signal: undefined });
  assert.match(overview.render(bare, ctxFor('en')), /No accounts available/);
});

test('overview: the benchmark and the forecast are honest "not available yet" lines, never numbers', async () => {
  const data = await overview.load({ client: client(), prefs: prefs(), signal: undefined });
  const html = overview.render(data, ctxFor('en'));
  assert.match(html, /benchmark is not available yet/i);
  assert.match(html, /Goals and forecasts are not available yet/);
});

test('overview: family mode reads only the household view; a member who does not share is a dash and a note, never zero', async () => {
  const calls = [];
  const c = { get: async (name) => { calls.push(name); return JSON.parse(JSON.stringify(demoGet(name))); } };
  const data = await overview.load({ client: c, prefs: prefs({ person: 'family' }), signal: undefined });
  assert.deepEqual(calls, ['household']);
  const html = overview.render(data, ctxFor('en'));
  assert.match(html, /Does not share their totals/);
  assert.match(html, /—/);
  assert.ok(!/class="fa-slice /.test(html), 'no personal allocation in the family view');
  const hid = overview.render(data, ctxFor('en', { hidden: true }));
  assert.ok(!/€/.test(hid));
});

test('range: every range maps to a contract period the client lets through', async () => {
  const { RANGES, RANGE_PERIOD } = await import('../js/finance-app/prefs.js');
  const { PERIODS } = await import('../js/finance/contract.js');
  for (const r of RANGES) assert.ok(PERIODS.includes(RANGE_PERIOD[r]), r);
});

test('views registry: overview is the real screen; the stubs for later steps are present', () => {
  assert.equal(views.overview, overview);
  for (const k of ['accounts', 'holdings', 'flows', 'goals', 'analysis']) assert.equal(typeof views[k].render, 'function', k);
});

test('fmt.monthYear: month and two-digit year for long-range axes; bad input is the dash', async () => {
  const { makeFmt } = await import('../js/finance-app/fmt.js');
  assert.match(makeFmt({ loc: 'en' }).monthYear('2026-12-11'), /Dec.*26/);
  assert.equal(makeFmt({ loc: 'en' }).monthYear('nope'), '—');
});
