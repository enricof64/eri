// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, the Data tab (SPEC §919): every write waits for a phone approval; what is sent is only what the person chose.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { viewPath } from '../js/finance/contract.js';
import { createClient } from '../js/finance/client.js';
import { demoGet } from '../js/finance/demo.js';
import { renderData, createDataTab, returnParams } from '../js/finance/data-tab.js';
import { renderShell } from '../js/finance/screens.js';

const h = makeH('en');
const caps = { statement_import: true, bank_link: true, app_writes: true };
const st = (c = caps) => ({ view: 'data', nw: 'total', period: '1M', caps: c });
const ID = 'ab'.repeat(16);
const clean = s => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), 'bad token');
const accounts = { accounts: [{ id: 'a1', name: 'Main <b>account</b>', kind: 'bank', active: true }, { id: 'a2', name: 'Fund', kind: 'investment', active: true }] };

test('the write paths and the one address read are allowed, and nothing else is', () => {
  assert.equal(viewPath('statement', { account: 'a1', filename: 'oct.csv', other: 'x' }), '/v1/finance/view/statement?account=a1&filename=oct.csv');
  assert.equal(viewPath('accounts'), '/v1/finance/view/accounts');
  assert.equal(viewPath('link/start'), '/v1/finance/view/link/start');
  assert.equal(viewPath('native/institutions', { country: 'FR' }), '/v1/finance/view/native/institutions?country=FR');
  assert.equal(viewPath('link/' + ID), '/v1/finance/view/link/' + ID);
  for (const bad of ['link/..', 'link/xyz', 'link/' + ID + '/x', 'statement/check', 'native/link/start']) assert.throws(() => viewPath(bad), bad);
});

test('the Data tab exists only where the server enabled the writes and one of them applies', () => {
  const d = demoGet('overview', {});
  assert.match(renderShell(st(), d, h), /data-fx-view="data"/);
  assert.doesNotMatch(renderShell(st({ statement_import: true, bank_link: true }), d, h), /data-fx-view="data"/);      // no app_writes
  assert.doesNotMatch(renderShell(st({ app_writes: true }), d, h), /data-fx-view="data"/);
});

test('the screen offers the statement upload for the person\'s own bank accounts, escapes names and never an investment account', () => {
  const html = renderData({ accounts, flow: {} }, st(), h);
  clean(html);
  assert.match(html, /data-fx-stmt-send/); assert.match(html, /Main &lt;b&gt;account&lt;\/b&gt;/); assert.doesNotMatch(html, /Fund/);
  assert.match(html, /data-fx-acct-add/); assert.match(html, /data-fx-banks-find/);
  assert.match(renderData({ accounts: { accounts: [] }, flow: {} }, st(), h), /Add an account first/);
  assert.doesNotMatch(renderData({ accounts, flow: {} }, st({ bank_link: true, app_writes: true }), h), /data-fx-stmt-send/);
});

test('while a request waits, the controls are off and the screen says to approve on the phone', () => {
  const html = renderData({ accounts, flow: { pending: { label: 'Importing «oct.csv»' } } }, st(), h);
  assert.match(html, /Waiting for your approval/); assert.match(html, /Importing «oct.csv»/); assert.match(html, /data-fx-data-cancel/);
  assert.match(html, /data-fx-stmt-send disabled/);
});

test('the bank returns with a code and a state: in the query or in the hash, and either half may be missing only where the provider does not send it', () => {
  assert.deepEqual(returnParams('?code=c1&state=s1'), { code: 'c1', state: 's1' });
  assert.deepEqual(returnParams('', '#/finance?code=c2&state=s2'), { code: 'c2', state: 's2' });
  assert.deepEqual(returnParams('?code=c1'), { code: 'c1' });                                       // state may not come back
  assert.deepEqual(returnParams('?connection_id=5'), { connection_id: '5' });                      // Powens
  assert.deepEqual(returnParams('', '#/finance?connection_id=5&state=s3&junk=1'), { state: 's3', connection_id: '5' });
  assert.equal(returnParams('?state=s1'), null); assert.equal(returnParams('', '#/finance'), null);
});

// ── the flow, with a fake client and a clock that never waits ───────────────────────────────────

function world({ approvals = ['executed'], address = 'https://bank.example/consent?s=1', where = {} } = {}) {
  const calls = [], painted = [], went = [];
  const queue = [...approvals];
  const client = {
    async get(name, params) {
      calls.push(['get', name, params]);
      if (name === 'accounts') return accounts;
      if (name === 'native/institutions') return { institutions: [{ id: 'XX:Example Bank', name: 'Example Bank' }] };
      if (name.startsWith('link/')) return { url: address, state: 's' };
      throw new Error('unexpected ' + name);
    },
    async post(name, body, opts) { calls.push(['post', name, body, opts]); return { status: 'approval_pending', approval_id: ID }; },
    async approval(id) { calls.push(['approval', id]); const s = queue.length > 1 ? queue.shift() : queue[0]; return { status: s, summary: s === 'executed' ? '1 new movement(s), 0 already there.' : '' }; },
  };
  const tab = createDataTab({ client, st: st(), h, paint: html => painted.push(html), navigate: u => went.push(u), sleep: async () => {}, where });
  return { tab, calls, painted, went, last: () => painted[painted.length - 1] };
}

test('a statement is posted as the raw file with the account, then polled until the phone decides; the list refreshes', async () => {
  const w = world({ approvals: ['pending', 'pending', 'executed'] });
  await w.tab.load();
  const file = { name: 'oct.csv', size: 120 };
  await w.tab.sendStatement('a1', file);
  const post = w.calls.find(c => c[0] === 'post');
  assert.deepEqual(post.slice(1, 3), ['statement', file]);
  assert.deepEqual(post[3].params, { account: 'a1', filename: 'oct.csv' });
  assert.equal(w.calls.filter(c => c[0] === 'approval').length, 3);
  assert.ok(w.painted.some(p => /Waiting for your approval/.test(p)));
  assert.match(w.last(), /Done/); assert.match(w.last(), /1 new movement/);
  assert.equal(w.calls.filter(c => c[0] === 'get' && c[1] === 'accounts').length, 2);
});

test('a refusal, an expiry or a failure on the phone is said, never shown as done', async () => {
  for (const [status, re] of [['denied', /declined/], ['expired', /expired/], ['failed', /did not work/]]) {
    const w = world({ approvals: [status] });
    await w.tab.addAccount('Old bank', 'bank');
    assert.match(w.last(), re, status); assert.match(w.last(), /Not done/); assert.doesNotMatch(w.last(), /<h2>Done<\/h2>/);
    assert.equal(w.calls.filter(c => c[0] === 'get' && c[1] === 'accounts').length, 0, 'no refresh after a refusal');
  }
});

test('a file over 5 MB, no file or no name sends nothing', async () => {
  const w = world();
  await w.tab.sendStatement('a1', { name: 'big.csv', size: 6 * 1024 * 1024 });
  await w.tab.sendStatement('', null);
  await w.tab.addAccount('', 'bank');
  assert.equal(w.calls.filter(c => c[0] === 'post').length, 0);
  assert.match(w.last(), /Give the account a name/);
});

test('linking: find banks, pick one, wait for the card, then go to the bank\'s own address, read once', async () => {
  const w = world();
  await w.tab.findBanks('fr');
  assert.deepEqual(w.calls.find(c => c[1] === 'native/institutions').slice(1), ['native/institutions', { country: 'FR' }]);
  assert.match(w.last(), /Example Bank/);
  await w.tab.pickBank('XX:Example Bank');
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'link/start').slice(1, 3), ['link/start', { institution_id: 'XX:Example Bank', country: 'FR' }]);
  assert.deepEqual(w.went, ['https://bank.example/consent?s=1']);
  assert.match(w.last(), /Continue at your bank/);
  await w.tab.findBanks('france'); assert.match(w.last(), /two-letter/);
});

test('an address that is not https is never opened', async () => {
  const w = world({ address: 'javascript:alert(1)' });
  await w.tab.findBanks('FR');
  await w.tab.pickBank('XX:Example Bank');
  assert.deepEqual(w.went, []); assert.doesNotMatch(w.last(), /javascript/);
});

test('coming back from the bank: the code and the state are posted once, then forgotten', async () => {
  let cleared = 0;
  const w = world({ where: { search: '?code=the-code&state=the-state', hash: '', clear: () => { cleared++; } } });
  await w.tab.load();
  assert.match(w.last(), /data-fx-link-finish/);
  await w.tab.finishLink();
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'link/complete').slice(1, 3), ['link/complete', { state: 'the-state', code: 'the-code' }]);
  assert.equal(cleared, 1); assert.doesNotMatch(w.last(), /data-fx-link-finish/);
  assert.ok(!w.painted.some(p => p.includes('the-code')), 'the code is never drawn');
});

test('a Powens return (a connection id, no state) is posted as it came', async () => {
  const w = world({ where: { search: '?connection_id=5', hash: '', clear: () => {} } });
  await w.tab.load();
  await w.tab.finishLink();
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'link/complete').slice(1, 3), ['link/complete', { connection_id: '5' }]);
});

test('stopping the wait or leaving the page ends the polling', async () => {
  const w = world({ approvals: ['pending'] });
  let n = 0;
  const tab = createDataTab({ client: { get: async () => accounts, post: async () => ({ approval_id: ID }), approval: async () => { n++; if (n === 3) tab.destroy(); return { status: 'pending' }; } },
    st: st(), h, paint: () => {}, sleep: async () => {} });
  await tab.addAccount('x', 'bank');
  assert.equal(n, 3);
  void w;
});

test('the demo client runs the whole flow without a server', async () => {
  const client = createClient({ demo: true });
  const sent = await client.post('statement', { name: 'x' }, { params: { account: 'a1' } });
  assert.equal(sent.status, 'approval_pending'); assert.equal(sent.preview.rows, 12);
  assert.equal((await client.approval(sent.approval_id)).status, 'executed');
  const link = await client.post('link/start', { institution_id: 'XX:Example Bank', country: 'FR' });
  assert.match((await client.get('link/' + link.approval_id)).url, /^https:/);
  assert.equal((await client.get('native/institutions', { country: 'fr' })).country, 'FR');
  await assert.rejects(client.post('nope', {}), /no such write/);
  await assert.rejects(client.approval('zz'), /not an approval id/);
});
