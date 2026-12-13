// SPDX-License-Identifier: AGPL-3.0-only
import test from 'node:test';
import assert from 'node:assert/strict';
import { PERIODS, viewPath, classifyError, can, totalFor, seriesFor, seriesChange, groupAccounts, liabilitiesOf } from '../js/finance/contract.js';
import { netWorth, accounts } from '../js/finance/demo.js';

test('the periods are the contract’s eight', () => {
  assert.deepEqual(PERIODS, ['1D', '7D', '1M', '3M', '6M', 'YTD', '1Y', 'ALL']);
});

test('viewPath: known paths only, query keys whitelisted, empty values dropped, ids encoded', () => {
  assert.equal(viewPath('overview', { period: '1M' }), '/v1/finance/view/overview?period=1M');
  assert.equal(viewPath('overview', {}), '/v1/finance/view/overview');
  assert.equal(viewPath('overview', { period: '', evil: 'x' }), '/v1/finance/view/overview');
  assert.equal(viewPath('allocation', { dimension: 'class' }), '/v1/finance/view/allocation?dimension=class');
  assert.equal(viewPath('accounts/i1/investment', { period: 'ALL', q: 'x' }), '/v1/finance/view/accounts/i1/investment?period=ALL');
  assert.equal(viewPath('accounts/c1/bank', { q: 'caffè & co', direction: 'out', category: '' }), '/v1/finance/view/accounts/c1/bank?q=caff%C3%A8%20%26%20co&direction=out');
  assert.equal(viewPath('accounts/a%2Fb/bank', {}), '/v1/finance/view/accounts/a%2Fb/bank');
  assert.throws(() => viewPath('transactions'));
  assert.throws(() => viewPath('accounts/x/delete'));
  assert.throws(() => viewPath('../secret'));
});

test('classifyError reads the stable code first, the status second, never the wording', () => {
  assert.equal(classifyError({ code: 'finance.view_disabled', status: 404 }), 'disabled');
  assert.equal(classifyError({ code: 'finance.not_linked', status: 409 }), 'not_linked');
  assert.equal(classifyError({ code: 'finance.no_bank_accounts', status: 409 }), 'no_bank');
  assert.equal(classifyError({ code: 'finance.unavailable', status: 501 }), 'unavailable');
  assert.equal(classifyError({ status: 501 }), 'unavailable');
  assert.equal(classifyError({ code: 'finance.provider_error', status: 502 }), 'provider');
  assert.equal(classifyError({ status: 504 }), 'timeout');
  assert.equal(classifyError({ code: 'finance.not_found', status: 404 }), 'not_found');
  assert.equal(classifyError({ status: 404, message: 'Finance view is not enabled' }), 'disabled');
  assert.equal(classifyError({ status: 500, message: 'finance.not_linked' }), 'error');   // the message is never parsed
  assert.equal(classifyError(null), 'error');
  assert.equal(classifyError(new Error('boom')), 'error');
});

test('capabilities: absent means false', () => {
  assert.equal(can({ capabilities: { lots: true } }, 'lots'), true);
  assert.equal(can({ capabilities: { lots: false } }, 'lots'), false);
  assert.equal(can({ capabilities: {} }, 'lots'), false);
  assert.equal(can(null, 'lots'), false);
  assert.equal(can({ capabilities: { lots: 'yes' } }, 'lots'), false);
});

test('net worth selectors: the three views, the series per view, the change over the span', () => {
  const nw = netWorth('1M');
  assert.equal(totalFor(nw, 'net').view, 'net');
  assert.ok(totalFor(nw, 'total').value > totalFor(nw, 'net').value);
  assert.equal(totalFor(nw, 'nope'), null);
  const total = seriesFor(nw, 'total'), net = seriesFor(nw, 'net'), fin = seriesFor(nw, 'financial');
  assert.equal(total.length, nw.history.length);
  assert.ok(net.every((p, i) => p.value < total[i].value));
  assert.ok(fin.every((p, i) => p.value < total[i].value));
  const ch = seriesChange(total);
  assert.ok(Math.abs(ch.abs - (total.at(-1).value - total[0].value)) < 1e-9);
  assert.ok(Math.abs(ch.ratio - ch.abs / total[0].value) < 1e-12);
  assert.equal(seriesChange([{ date: 'x', value: 1 }]), null);
  assert.equal(seriesChange([]), null);
  assert.equal(seriesChange([{ value: 0 }, { value: 5 }]).ratio, null);   // a zero start has no ratio
});

test('a point without a value for a view is dropped, never zero-filled', () => {
  const nw = { history: [{ date: '2026-01-01', assets: 10, net: 8, portfolio: null }, { date: '2026-01-02', assets: 12, net: 9, portfolio: 4 }] };
  assert.deepEqual(seriesFor(nw, 'financial'), [{ date: '2026-01-02', value: 4 }]);
  assert.equal(seriesFor(nw, 'total').length, 2);
});

test('accounts group by the provider’s label, in its order; inactive ones are left out', () => {
  const g = groupAccounts(accounts().accounts.concat([{ id: 'x', name: 'Closed', kind: 'bank', group: 'Conti correnti', value: 999, active: false }]));
  assert.deepEqual(g.map(x => x.group), ['Immobili', 'Altro', 'Conti investimento', 'Risparmio', 'Conti correnti']);
  const cc = g.find(x => x.group === 'Conti correnti');
  assert.equal(cc.accounts.length, 2);
  assert.equal(cc.total, 4300);
  assert.equal(liabilitiesOf(netWorth('1M')).length, 1);
});
