// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { demoGet } from '../js/finance/demo.js';
import { PERIODS, ALLOC_DIMS } from '../js/finance/contract.js';
import {
  renderShell, renderToday, renderPortfolio, renderInvestment, renderBank, renderBankList, renderBudget, renderState, basisHtml, unavailable, avatar, sampleRows,
} from '../js/finance/screens.js';

const h = makeH('en');
const st = (o = {}) => ({ view: 'today', nw: 'total', period: '1M', dim: 'asset', detail: null, invTab: 'positions', invPeriod: 'ALL', bank: { q: '', dir: 'all', cat: '' }, bd: 'overview', month: '', cat: '', ...o });
const clean = (s, what) => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), `${what}: bad token in ${s.match(/.{0,40}(NaN|undefined|\[object|>null<|Infinity).{0,40}/)?.[0]}`);
const portfolioData = (dim = 'asset') => ({ accounts: demoGet('accounts'), allocation: demoGet('allocation', { dimension: dim }), net_worth: demoGet('net-worth', {}) });

test('Today: the total, the three views, the periods, a chart with its data table, and the basis under the total', () => {
  const html = renderToday(demoGet('overview', { period: '1M' }), st(), h);
  clean(html, 'today');
  assert.match(html, /Total assets/);
  assert.match(html, /€357,300/);
  assert.match(html, /<b>Includes:<\/b>/); assert.match(html, /<b>Leaves out:<\/b>/); assert.match(html, /debts are not subtracted/);
  assert.match(html, /Source: <b>Demo<\/b>/); assert.match(html, /as of <b>Dec 11, 2026<\/b>/);
  for (const p of PERIODS) assert.match(html, new RegExp(`data-fx-period="${p}"`));
  assert.match(html, /data-fx-period="1M" aria-pressed="true"/);
  assert.match(html, /data-fx-nw="net"/);
  assert.match(html, /<svg class="fx-chart"[^>]*role="img"[^>]*aria-label="Total assets over time"/);
  assert.match(html, /<table class="fx-sr">/);
});

test('Today: switching the view changes the total, the label and the basis', () => {
  const o = demoGet('overview', {});
  const net = renderToday(o, st({ nw: 'net' }), h);
  assert.match(net, /Net worth/); assert.match(net, /€244,800/); assert.match(net, /the mortgage is subtracted/);
  const fin = renderToday(o, st({ nw: 'financial' }), h);
  assert.match(fin, /Financial assets/); assert.match(fin, /€45,800/); assert.match(fin, /real estate/);
  assert.match(fin, /aria-pressed="true">Financial</);
});

test('Today: the change has a sign AND an arrow (colour is never the only carrier)', () => {
  const html = renderToday(demoGet('overview', { period: '1M' }), st(), h);
  assert.match(html, /<span class="fx-num fx-(up|dn)">[▲▼] [+-]€[\d,]+<\/span>/);
  assert.match(html, /<span class="fx-num fx-(up|dn)">[+-][\d.]+%<\/span>/);
});

test('Today: attention cards are localised by their kind, with the server’s detail underneath', () => {
  const html = renderToday(demoGet('overview', {}), st(), h);
  assert.match(html, /Needs your attention/);
  assert.match(html, /Bank consent expires soon/); assert.match(html, /Urgent/);
  assert.match(html, /Expires in 12 days/);
  assert.match(html, /fx-sev-alert/);
});

test('Today: goals show progress with an accessible bar; movers say what their period is', () => {
  const html = renderToday(demoGet('overview', {}), st(), h);
  assert.match(html, /role="progressbar"[^>]*aria-valuenow="14"/);
  assert.match(html, /On track/); assert.match(html, /by Jan 1, 2041/);
  assert.match(html, /since you bought/);                 // the demo provider has no per-period movers: said, not faked
  assert.match(html, /Trend lines per holding:[^<]*Not available with this provider/);
});

test('Today: a provider with per-period movers shows the period instead of the hint', () => {
  const o = demoGet('overview', {});
  o.meta.capabilities = { ...o.meta.capabilities, movers_period: true };
  o.movers.period = '3M';
  assert.match(renderToday(o, st(), h), /last 3 months/);
});

test('Today: stale prices and the provider’s warnings are said under the total', () => {
  const o = demoGet('overview', {});
  o.net_worth.stale = [{ label: 'Bond X', days: 6 }, { label: 'Fund Y', days: 2 }];
  o.net_worth.meta.warnings = ['One account is not in the total.'];
  const html = renderToday(o, st(), h);
  assert.match(html, /Out of date: Bond X, last update 6 d ago\. \+1 more/);
  assert.match(html, /One account is not in the total\./);
});

test('Today: no history is said, not drawn as an empty chart or a zero change', () => {
  const o = demoGet('overview', {});
  o.net_worth.history = [];
  const html = renderToday(o, st(), h);
  assert.match(html, /Not enough history to show a change/);
  assert.match(html, /No history available/);
  assert.ok(!html.includes('<svg class="fx-chart"'));
});

test('Today: the advisor has an orb button and quick questions that carry the period', () => {
  const html = renderToday(demoGet('overview', {}), st({ period: '3M' }), h);
  assert.match(html, /data-ask-open/); assert.match(html, /<eri-orb/);
  assert.match(html, /data-ask="Why did my wealth change over the last 3 months\?/);
  assert.match(html, /data-ask="Go through what needs my attention/);
});

test('the shell: Today / Portfolio / Budget, the wrapper mode on and the native mode off, the source line, the demo notice', () => {
  const d = demoGet('overview', {});
  const html = renderShell(st(), d, h);
  assert.match(html, /data-fx-view="today" aria-pressed="true"/);
  assert.match(html, /data-fx-view="portfolio" aria-pressed="false"/);
  assert.match(html, /data-fx-view="budget" aria-pressed="false"/);
  assert.match(html, /data-fx-mode="wrapper" aria-pressed="true"/);
  assert.match(html, /data-fx-mode="native" aria-pressed="false" disabled aria-disabled="true"[^>]*>Native · coming soon/);
  assert.match(html, /Source: demo · data as of Dec 11, 2026/);
  assert.match(html, /Demo data: invented numbers/);
  assert.ok(!renderShell(st(), { meta: { provider: 'wealthfolio', as_of: '2026-12-11' } }, h).includes('Demo data'));
  assert.equal(renderShell(st(), null, h).includes('fx-src'), false);
});

test('Portfolio: accounts grouped with their totals, liabilities apart, investment and bank accounts open, the rest do not', () => {
  const html = renderPortfolio(portfolioData(), st({ view: 'portfolio' }), h);
  clean(html, 'portfolio');
  for (const g of ['Immobili', 'Altro', 'Conti investimento', 'Risparmio', 'Conti correnti']) assert.match(html, new RegExp(`<h3>${g}</h3>`));
  assert.match(html, /<h3>Liabilities<\/h3><span class="fx-num fx-dn">-€112,500/);
  assert.match(html, /data-fx-open="investment" data-fx-id="i1"/);
  assert.match(html, /data-fx-open="bank" data-fx-id="c1"/);
  assert.ok(!/data-fx-open="[a-z]+" data-fx-id="a-home-a"/.test(html));           // a property is a row, not a link
  assert.match(html, /Conto titoli 1/); assert.match(html, /Broker B/);
  assert.match(html, /Includes:/);
});

test('Portfolio: names that come from the person’s data are escaped (content, never markup)', () => {
  const d = portfolioData();
  d.accounts.accounts[0].name = '<img src=x onerror=alert(1)>';
  d.accounts.accounts[0].institution = '"><script>x</script>';
  const html = renderPortfolio(d, st({ view: 'portfolio' }), h);
  assert.ok(!html.includes('<img src=x'));
  assert.ok(!html.includes('<script>'));
  assert.match(html, /&lt;img src=x onerror=alert\(1\)&gt;/);
});

test('Portfolio: the allocation by every dimension, with a donut, a legend and a data table; coverage < 100% is said', () => {
  for (const dim of ALLOC_DIMS) {
    const html = renderPortfolio(portfolioData(dim), st({ view: 'portfolio', dim }), h);
    clean(html, 'allocation ' + dim);
    assert.match(html, new RegExp(`data-fx-dim="${dim}" aria-pressed="true"`));
    assert.match(html, /class="fx-donut"/); assert.match(html, /<li><span><i class="fx-dot"/); assert.match(html, /class="fx-sr"/);
  }
  const d = portfolioData(); d.allocation.coverage_ratio = 0.62;
  assert.match(renderPortfolio(d, st({ view: 'portfolio' }), h), /classify 62% of the value/);
});

test('golden vectors: the allocation ratios of the contract are printed as the shares in the legend', async () => {
  const { readFileSync } = await import('node:fs');
  const g = JSON.parse(readFileSync(new URL('../../integrations/portfolio-tracker/contract/finance-read-v1/golden_vectors.json', import.meta.url), 'utf8'));
  const v = g.vectors.allocation[0];
  const d = portfolioData();
  d.allocation.slices = v.expected; d.allocation.total = v.expected.reduce((s, x) => s + x.value, 0);
  const html = renderPortfolio(d, st({ view: 'portfolio' }), h);
  assert.match(html, /Alpha<\/span><span class="fx-num">60\.0% · €600/);
  assert.match(html, /Gamma<\/span><span class="fx-num">10\.0% · €100/);
});

test('Investment account: the five tabs; positions with weight and return; cash row', () => {
  const d = demoGet('accounts/i1/investment', {});
  const html = renderInvestment(d, st({ detail: { kind: 'investment', id: 'i1' } }), h);
  clean(html, 'investment');
  for (const t of ['positions', 'performance', 'lots', 'movements', 'dividends']) assert.match(html, new RegExp(`data-fx-inv="${t}"`));
  assert.match(html, /data-fx-inv="positions" aria-pressed="true"/);
  assert.match(html, /ETF azionario globale A/); assert.match(html, /<th scope="row">Cash<\/th>/);
  assert.match(html, /data-fx-back/); assert.match(html, /unrealised gain/);
});

test('Investment account: performance shows the time-weighted and the money-weighted returns SEPARATELY and labelled', () => {
  const d = demoGet('accounts/i1/investment', {});
  const html = renderInvestment(d, st({ invTab: 'performance' }), h);
  assert.match(html, /Time-weighted<\/p><p class="fx-score">[^]*?\+12\.40%/);
  assert.match(html, /Money-weighted<\/p><p class="fx-score">[^]*?\+9\.80%/);
  assert.match(html, /\+8\.10% a year/);
  assert.match(html, /Calculated by the provider; ERI does not recompute them/);
  for (const p of PERIODS) assert.match(html, new RegExp(`data-fx-invperiod="${p}"`));
  const computed = demoGet('accounts/i1/investment', {}); computed.returns.source = 'computed';
  assert.match(renderInvestment(computed, st({ invTab: 'performance' }), h), /Computed by ERI from the dated flows/);
});

test('Investment account: no returns at all is «not available with this provider», never 0 %', () => {
  const d = demoGet('accounts/i1/investment', {});
  d.returns = { ...d.returns, source: 'none', twr: null, mwr_annualised: null, twr_annualised: null, unrealised_gain: null, realised_gain: null };
  const html = renderInvestment(d, st({ invTab: 'performance' }), h);
  assert.match(html, /Not available with this provider/);
  assert.ok(!/0\.00%/.test(html));
});

test('Investment account: lots are «not available» when the provider cannot, and a table when it can', () => {
  const d = demoGet('accounts/i1/investment', {});
  const off = renderInvestment(d, st({ invTab: 'lots' }), h);
  assert.match(off, /Lots<\/span> Not available with this provider/);
  assert.ok(!off.includes('<table class="fx-tbl">'));
  d.meta.capabilities.lots = true;
  d.lots = [{ symbol: 'ETFG', opened: '2025-03-12', quantity: 30, unit_cost: 121.4 }];
  const on = renderInvestment(d, st({ invTab: 'lots' }), h);
  assert.match(on, /<table class="fx-tbl">/); assert.match(on, /Mar 12, 2025/); assert.match(on, /€121\.40/);
  d.lots = [];
  assert.match(renderInvestment(d, st({ invTab: 'lots' }), h), /No lots to show/);      // capable but empty: a different sentence
});

test('Investment account: movements and dividends', () => {
  const d = demoGet('accounts/i1/investment', {});
  const mov = renderInvestment(d, st({ invTab: 'movements' }), h);
  assert.match(mov, /Dividend · ETFE/); assert.match(mov, /Purchase · ETFG · 6/); assert.match(mov, /fee €1\.00/); assert.match(mov, /\+€136\.30/);
  const div = renderInvestment(d, st({ invTab: 'dividends' }), h);
  assert.match(div, /role="img" aria-label="Dividends received, by payment"/); assert.match(div, /€390\.00/); assert.match(div, /Gross of tax/);
  const empty = demoGet('accounts/i1/investment', {}); empty.movements = []; empty.dividends = []; empty.positions = [];
  assert.match(renderInvestment(empty, st({ invTab: 'movements' }), h), /No movements/);
  assert.match(renderInvestment(empty, st({ invTab: 'dividends' }), h), /No dividends/);
  assert.match(renderInvestment(empty, st({ invTab: 'positions' }), h), /No positions/);
});

test('Bank account: balance and basis, search box, direction and category filters, the days with their totals', () => {
  const d = demoGet('accounts/c1/bank', {});
  const html = renderBank(d, st({ detail: { kind: 'bank', id: 'c1' } }), h);
  clean(html, 'bank');
  assert.match(html, /Conto corrente 1/); assert.match(html, /€3,200/); assert.match(html, /Leaves out:<\/b> pending movements/);
  assert.match(html, /id="fx-q" type="search"/); assert.match(html, /data-fx-dir="out"/); assert.match(html, /id="fx-cat"/);
  assert.match(html, /<option value="Casa">Casa<\/option>/);
  assert.match(html, /Friday, December 11/); assert.match(html, /Stipendio/);
  assert.match(html, /\+€3,200\.00/); assert.match(html, /-€610\.00/);
  assert.match(html, /\d+ of \d+ transactions/);
});

test('Bank account: the current filters are reflected; an empty result is said', () => {
  const d = demoGet('accounts/c1/bank', { q: 'zzzz' });
  const html = renderBank(d, st({ bank: { q: 'zz"z', dir: 'out', cat: 'Casa' } }), h);
  assert.match(html, /value="zz&quot;z"/);
  assert.match(html, /data-fx-dir="out" aria-pressed="true"/);
  assert.match(html, /<option value="Casa" selected>/);
  assert.match(html, /No transaction matches the filters/);
  assert.match(renderBankList(d, h), /No transaction matches/);
});

test('Bank account: descriptions are escaped; an uncategorised movement says so', () => {
  const d = demoGet('accounts/c1/bank', {});
  d.days[0].items[0].description = '<b>x</b>'; d.days[0].items[0].category = ''; d.days[0].items[0].joint = true;
  const html = renderBankList(d, h);
  assert.ok(!html.includes('<b>x</b>')); assert.match(html, /&lt;b&gt;x&lt;\/b&gt;/);
  assert.match(html, /uncategorised · joint/);
});

test('states: each failure says why and what to do; retry only where retrying can help; the settings link where linking helps', () => {
  for (const k of ['disabled', 'not_linked', 'no_bank', 'unavailable', 'provider', 'timeout', 'not_found', 'empty', 'error', 'something-else']) clean(renderState(k, h), 'state ' + k);
  assert.match(renderState('not_linked', h), /data-fx-settings/); assert.ok(!renderState('not_linked', h).includes('data-fx-retry'));
  assert.match(renderState('provider', h), /data-fx-retry/); assert.match(renderState('provider', h), /role="alert"/);
  assert.match(renderState('disabled', h), /role="status"/);
  assert.match(renderState('unavailable', h), /Nothing is wrong and nothing is hidden/);
  assert.match(renderState('something-else', h), /Could not read your finances/);        // unknown kinds fall back to the error state
  assert.match(renderState('error', h, '<x>'), /&lt;x&gt;/);
});

test('every screen renders in Italian too (no missing key), and the numbers follow the locale', () => {
  const hi = makeH('it');
  const html = renderToday(demoGet('overview', {}), st(), hi) + renderPortfolio(portfolioData(), st(), hi) + renderInvestment(demoGet('accounts/i1/investment', {}), st({ invTab: 'performance' }), hi) + renderBank(demoGet('accounts/c1/bank', {}), st(), hi);
  clean(html, 'it');
  assert.match(html, /Patrimonio totale/); assert.match(html, /357\.300/); assert.match(html, /Azione necessaria/);
  for (const state of ['disabled', 'not_linked', 'no_bank', 'unavailable', 'provider', 'timeout', 'not_found', 'empty', 'error']) renderState(state, hi);
});

test('basis, unavailable, avatar and the table sampler', () => {
  assert.equal(basisHtml(null, h), '');
  assert.match(basisHtml({ includes: [], excludes: [], source: 'S', as_of: null, note: 'N<' }, h), /Source: <b>S<\/b>.*N&lt;/);
  assert.match(unavailable('finance.inv.tab.lots', h), /role="note"/);
  assert.match(avatar('Broker B', h, { logo: 'cached:b' }), /data-logo="cached:b"[^>]*>BB<\/span>/);
  assert.ok(!avatar('x', h).includes('data-logo'));
  assert.equal(sampleRows([1, 2, 3], 12).length, 3);
  const many = Array.from({ length: 100 }, (_, i) => i);
  const s = sampleRows(many, 12);
  assert.equal(s.length, 12); assert.equal(s[0], 0); assert.equal(s.at(-1), 99);
});
