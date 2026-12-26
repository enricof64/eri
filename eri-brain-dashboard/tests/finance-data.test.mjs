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

// ── the Connections section: state of each bank feed, sync now, renew, remove ─────────────────────────────────────────
import { renderConnections, whenText } from '../js/finance/connections.js';
import { makeH as makeHx } from './_finance-h.mjs';

const REF1 = 'a1b2c3d4e5f6', REF2 = 'f6e5d4c3b2a1', REF3 = '0123456789ab';
const conn = (o = {}) => ({
  ref: REF1, provider: 'enable_banking', bank: 'Example <Bank>', institution_id: 'FR:Example Bank', country: 'FR', state: 'ok',
  last_ok_at: '2026-10-12T10:00:00+00:00', next_run_at: '2026-10-12T16:00:00+00:00', failure_streak: 0, last_error: null, paused: null,
  consent: { expires_at: '2026-12-11T10:00:00+00:00', days_left: 60, state: 'ok', warn_days: 14 }, stale: false,
  budget: { used_today: 1, allowed_today: 4, remaining: 3 }, sync: { can: true, code: '', message: '' },
  accounts: [{ id: 'acc-main', name: 'Main account', mask: '•••• 1234', last_data_at: '2026-10-10', days_behind: 2, stale: false, budget: { used_today: 1, allowed_today: 4, state: 'ok' } }], ...o });
const payload = (list, extra = {}) => ({ stale_days: 3, warn_days: 14, without_feed: 0, connections: list, ...extra });

test('the connections paths are allowed, and the two writes are the only new ones', () => {
  assert.equal(viewPath('native/connections', { country: 'FR' }), '/v1/finance/view/native/connections');
  assert.equal(viewPath('sync'), '/v1/finance/view/sync');
  assert.equal(viewPath('connections/remove'), '/v1/finance/view/connections/remove');
  for (const bad of ['connections', 'connections/x/remove', 'native/connections/remove', 'sync/check']) assert.throws(() => viewPath(bad), bad);
});

test('each connection shows the provider, the last and next sync, today\'s calls, the consent end and a masked account', () => {
  const html = renderConnections(payload([conn()]), h, { writes: true });
  clean(html);
  assert.match(html, /Example &lt;Bank&gt;/); assert.match(html, /Enable Banking/);
  assert.match(html, /Last successful sync/); assert.match(html, /Next planned sync/);
  assert.match(html, /1 of 4 used, 3 left/); assert.match(html, /Consent valid until/); assert.match(html, /60 days left/);
  assert.match(html, /•••• 1234/); assert.match(html, /data-fx-stale="no"/); assert.match(html, /Data is up to date/);
  assert.doesNotMatch(html, /data-fx-conn-renew/);                                       // not ending: nothing to renew
  assert.match(html, /data-fx-conn-sync="acc-main"(?! disabled)/); assert.match(html, /data-fx-conn-remove="a1b2c3d4e5f6"/);
});

test('a consent that ends within 14 days warns and offers Renew; an expired one says so clearly', () => {
  const soon = renderConnections(payload([conn({ provider: 'powens', consent: { expires_at: '2026-10-22T10:00:00+00:00', days_left: 10, state: 'expiring', warn_days: 14 } })]), h, { writes: true });
  assert.match(soon, /data-fx-consent="expiring"/); assert.match(soon, /10 days left\. Renew it before then/); assert.match(soon, /data-fx-conn-renew="a1b2c3d4e5f6"/); assert.match(soon, /Powens/);
  const over = renderConnections(payload([conn({ consent: { expires_at: '2026-10-09T10:00:00+00:00', days_left: -3, state: 'expired', warn_days: 14 },
    sync: { can: false, code: 'consent_expired', message: 'x' }, last_error: { code: 'consent_expired', message: '' } })]), h, { writes: true });
  assert.match(over, /data-fx-consent="expired"/); assert.match(over, /Consent expired on/); assert.match(over, /feed is stopped/);
  assert.match(over, /data-fx-conn-renew/); assert.match(over, /data-fx-conn-sync="acc-main" disabled/); assert.match(over, /renew it first/);
});

test('without a country the page cannot renew by itself and says where to go; with no write rights there are no buttons at all', () => {
  const html = renderConnections(payload([conn({ country: '', consent: { expires_at: '2026-10-09T10:00:00+00:00', days_left: 0, state: 'expired' } })]), h, { writes: true });
  assert.doesNotMatch(html, /data-fx-conn-renew/); assert.match(html, /find it again in «Link a bank»/);
  const ro = renderConnections(payload([conn()]), h, { writes: false });
  assert.doesNotMatch(ro, /data-fx-conn-(sync|renew|remove)/); assert.match(ro, /Example/);
});

test('a stale feed, a pause by the guard, and an error are all said in words, from codes', () => {
  const html = renderConnections(payload([conn({ stale: true, last_error: { code: 'provider_error', message: 'x' }, budget: { used_today: 4, allowed_today: 4, remaining: 0 },
    paused: { code: 'blocked', message: 'en', until: '2026-10-12 18:00 UTC' }, sync: { can: false, code: 'blocked', message: 'en' },
    accounts: [{ id: 'acc-main', name: 'Main', mask: '', last_data_at: null, days_behind: null, stale: true, budget: { used_today: 4, allowed_today: 4, state: 'blocked' } }] })]), h, { writes: true });
  assert.match(html, /data-fx-stale="yes"/); assert.match(html, /No fresh data for more than 3 days/);
  assert.match(html, /Sync paused: the bank refused with a rate limit/); assert.match(html, /2026-10-12 18:00 UTC/);
  assert.match(html, /Last error: the bank did not answer properly/); assert.match(html, /4 of 4 used, 0 left/); assert.match(html, /no movement yet/);
  assert.match(html, /data-fx-conn-sync="acc-main" disabled/);
  const it = renderConnections(payload([conn({ stale: true })]), makeHx('it'), { writes: true });
  assert.match(it, /Nessun dato fresco da più di 3 giorni/); assert.match(it, /Sincronizza ora/);
});

test('an unknown code falls back to the server\'s sentence, an unknown budget is said, nothing prints undefined', () => {
  const html = renderConnections(payload([conn({ last_error: { code: 'brand_new', message: 'something new happened' }, budget: null, sync: { can: false, code: 'new_reason', message: 'because of a new rule' } })]), h, { writes: true });
  clean(html); assert.match(html, /something new happened/); assert.match(html, /because of a new rule/); assert.match(html, /call counter is unavailable/);
  assert.equal(renderConnections(null, h), ''); assert.match(renderConnections(payload([], { without_feed: 2 }), h), /No bank is linked yet[\s\S]*2 account\(s\) have no bank feed/);
  assert.equal(whenText('', h), '-'); assert.equal(whenText('nope', h), '-');
});

test('nothing but the masked tail of an account number is ever drawn', () => {
  const html = renderConnections(payload([conn()]), h, { writes: true });
  assert.ok(!/FR76|IBAN|sess-|uid-/.test(html));
});

function connWorld({ conns = payload([conn(), conn({ ref: REF2, provider: 'powens', bank: 'Sample Credit', institution_id: 'FR:uuid-9',
  consent: { expires_at: '2026-10-22T10:00:00+00:00', days_left: 10, state: 'expiring' }, accounts: [{ id: 'acc-card', name: 'Card', mask: '', last_data_at: null, stale: true }] }),
  conn({ ref: REF3, country: '', bank: 'No Country' })]), post = null } = {}) {
  const calls = [], painted = [], went = [];
  const client = {
    async get(name, params) { calls.push(['get', name, params]); if (name === 'accounts') return accounts; if (name === 'native/connections') return conns; if (name.startsWith('link/')) return { url: 'https://bank.example/c', state: 's' }; throw new Error('unexpected ' + name); },
    async post(name, body) { calls.push(['post', name, body]); if (post) return post(name, body); return { status: 'approval_pending', approval_id: ID }; },
    async approval() { return { status: 'executed', summary: 'Synced: 3 new movement(s), 2 bank request(s).' }; },
  };
  const tab = createDataTab({ client, st: st(), h, paint: html => painted.push(html), navigate: u => went.push(u), sleep: async () => {} });
  return { tab, calls, painted, went, last: () => painted[painted.length - 1] };
}

test('the Data tab loads the connections and draws them above the other cards', async () => {
  const w = connWorld();
  await w.tab.load();
  assert.ok(w.calls.some(c => c[1] === 'native/connections'));
  assert.ok(w.last().indexOf('data-fx-conn=') < w.last().indexOf('data-fx-stmt-send'));
});

test('sync now posts the account (its whole connection) or nothing for all, waits for the card, then refreshes the state', async () => {
  const w = connWorld();
  await w.tab.load();
  await w.tab.syncNow('acc-main');
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'sync').slice(1), ['sync', { account: 'acc-main' }]);
  assert.match(w.last(), /3 new movement/);
  assert.equal(w.calls.filter(c => c[1] === 'native/connections').length, 2);          // reloaded after the card was done
  await w.tab.syncNow('');
  assert.deepEqual(w.calls.filter(c => c[0] === 'post' && c[1] === 'sync')[1].slice(1), ['sync', { account: '' }]);
});

test('a refusal from the call guard is shown as it is: honest, with no approval polled', async () => {
  const w = connWorld({ post: () => { throw Object.assign(new Error('Not synced, and no bank call was made: Example Bank: today\'s bank call allowance for this account is used up.'), { status: 409, code: 'finance.sync_deferred' }); } });
  await w.tab.load();
  await w.tab.syncNow('acc-main');
  assert.match(w.last(), /no bank call was made/); assert.match(w.last(), /allowance/);
});

test('renew starts the link again with the same provider and bank, goes to the bank, and only the https address is opened', async () => {
  const w = connWorld();
  await w.tab.load();
  await w.tab.renew(REF2);
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'link/start').slice(1), ['link/start', { institution_id: 'FR:uuid-9', country: 'FR', provider: 'powens' }]);
  assert.deepEqual(w.went, ['https://bank.example/c']);
  const none = connWorld(); await none.tab.load(); await none.tab.renew(REF3);                // no country: nothing is sent
  assert.equal(none.calls.filter(c => c[0] === 'post').length, 0); assert.match(none.last(), /find it again/);
});

test('remove sends the opaque handle only, and a bad one sends nothing', async () => {
  const w = connWorld();
  await w.tab.load();
  await w.tab.remove(REF1);
  assert.deepEqual(w.calls.find(c => c[0] === 'post' && c[1] === 'connections/remove').slice(1), ['connections/remove', { ref: REF1 }]);
  await w.tab.remove('nope');
  assert.equal(w.calls.filter(c => c[0] === 'post').length, 1);
});

test('a server without the connections read keeps the rest of the tab, and the demo client serves the whole flow', async () => {
  const w = connWorld(); w.calls.length = 0;
  const off = createDataTab({ client: { async get(n) { if (n === 'accounts') return accounts; throw Object.assign(new Error('off'), { status: 404 }); }, post: async () => ({}), approval: async () => ({}) }, st: st(), h, paint: html => w.painted.push(html), sleep: async () => {} });
  await off.load();
  assert.doesNotMatch(w.last(), /data-fx-conn=/); assert.match(w.last(), /data-fx-stmt-send/);
  const client = createClient({ demo: true });
  const d = await client.get('native/connections');
  assert.equal(d.connections.length, 2); assert.equal(d.connections[1].consent.state, 'expiring');
  assert.equal((await client.post('sync', { account: 'demo-1' })).status, 'approval_pending');
  assert.equal((await client.post('connections/remove', { ref: d.connections[0].ref })).status, 'approval_pending');
  assert.match(renderConnections(d, h, { writes: true }), /Renew consent/);
});
