// SPDX-License-Identifier: AGPL-3.0-only
// ERI Finance web, the household's shared expenses (SPEC §920, §921): what the screen shows and, above all, what it can never show.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { demoGet, demoAct } from '../js/finance/demo.js';
import { viewPath } from '../js/finance/contract.js';
import { createClient } from '../js/finance/client.js';
import { renderSplit, createSplit } from '../js/finance/split-tab.js';

const h = makeH('en');
const hi = makeH('it');
const clean = s => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), 'bad token');
const st = () => ({ view: 'household', caps: { household: true } });
const fresh = () => { // the demo keeps its state in memory: bring it back to the start with the reachable writes
  const d = demoGet('household/split');
  for (const e of d.expenses.filter(x => x.mine)) demoAct('DELETE', `household/common/${e.id}`);
  return demoGet('household/split');
};

test('the split paths: the read, the seven writes, nothing else', () => {
  assert.equal(viewPath('household/split'), '/v1/finance/view/household/split');
  for (const p of ['household/split/settings', 'household/split/settings/agree', 'household/split/income', 'household/common', 'household/common/12', 'household/split/settle', 'household/split/settle/3']) {
    assert.equal(viewPath(p), '/v1/finance/view/' + p);
  }
  for (const bad of ['household/common/x', 'household/split/settle/../x', 'household/split/other', 'household/common/1/2']) assert.throws(() => viewPath(bad), bad);
});

test('the screen: balance with one transfer, the shared expenses, the rule and the form', () => {
  const d = demoGet('household/split');
  const html = renderSplit(d, st(), h, '2026-12-10');
  clean(html);
  assert.match(html, /Who owes whom/); assert.match(html, /alice pays bob €11\.80/);
  assert.match(html, /Weekly shop/); assert.match(html, /Electricity/);
  assert.match(html, /Equal split \(50\/50\)/); assert.match(html, /value="2026-12-10"/);
  assert.match(html, /data-fx-split-settle="demo\d+"/); assert.match(html, /Only the expenses somebody chose to share/);
  assert.match(html, /data-fx-split-del="1"/); assert.doesNotMatch(html, /data-fx-split-del="2"/);              // only the payer's own can be removed
});

test('privacy: no income figure, no category, no merchant, no account anywhere in the markup', () => {
  demoAct('PUT', 'household/split/settings', { kind: 'income-proportional', cadence: 'monthly' });
  demoAct('POST', 'household/split/settings/agree', { rev: 1 });
  const d = demoAct('PUT', 'household/split/income', { monthly: 3456.78 });
  const html = renderSplit(d, st(), h, '2026-12-10');
  assert.doesNotMatch(html, /3456|3,456/);
  assert.match(html, /Missing/); assert.match(html, /Declared/);
  assert.match(html, /to be computed/);                                                    // bob's income is missing: not a silent 50/50
  assert.doesNotMatch(JSON.stringify(Object.keys(d.expenses[0])), /categor|merchant|account/);
  demoAct('PUT', 'household/split/income', { monthly: null });
  demoAct('PUT', 'household/split/settings', { kind: 'equal', cadence: 'monthly' });
});

test('a rule waiting for the other adult says so and offers the agreement only to who has not agreed', () => {
  const d = demoAct('PUT', 'household/split/settings', { kind: 'by-category', cadence: 'quarterly', shares: { home: { alice: 70, bob: 30 } } });
  const html = renderSplit(d, st(), h);
  assert.match(html, /Waiting for bob to agree/); assert.match(html, /By category/); assert.match(html, /quarterly/);
  assert.match(html, /data-fx-pct="home\|alice" [^>]*value="70"/);
  const mine = { ...d, rule: { ...d.rule, waiting_for: ['alice'] } };
  assert.match(renderSplit(mine, st(), h), /data-fx-split-agree="\d+"/);
  assert.doesNotMatch(renderSplit(d, st(), h), /data-fx-split-agree/);
  demoAct('POST', 'household/split/settings/agree', { rev: 1 });
  demoAct('PUT', 'household/split/settings', { kind: 'equal', cadence: 'monthly' });
  demoAct('POST', 'household/split/settings/agree', { rev: 1 });
});

test('names from the data are escaped and the screen renders in Italian too', () => {
  const d = demoGet('household/split');
  d.expenses[0].note = '<img src=x onerror=alert(1)>'; d.expenses[0].paid_by = 'a<b';
  const html = renderSplit(d, st(), h);
  assert.doesNotMatch(html, /<img src=x/); assert.match(html, /&lt;img src=x/);
  const it = renderSplit(demoGet('household/split'), st(), hi);
  clean(it); assert.match(it, /Chi deve cosa a chi/); assert.match(it, /Spesa alimentare/);
});

test('an empty list, a settled balance and a balance that cannot be computed disable the settle button', () => {
  const d = demoGet('household/split');
  assert.doesNotMatch(renderSplit(d, st(), h), /data-fx-split-settle="[^"]*" disabled/);
  assert.match(renderSplit({ ...d, expenses: [], balance: { ...d.balance, open: 0, transfers: [] } }, st(), h), /data-fx-split-settle="[^"]*" disabled/);
  assert.match(renderSplit({ ...d, balance: { ...d.balance, computed: false } }, st(), h), /data-fx-split-settle="[^"]*" disabled/);
  assert.match(renderSplit({ ...d, rule: { ...d.rule, agreed: false, waiting_for: ['bob'] } }, st(), h), /data-fx-split-settle="[^"]*" disabled/);
});

// ── the actions, with a fake DOM ─────────────────────────────────────────────────────────────────

function fakeDoc(values, checked = 'equal', pcts = []) {
  return {
    getElementById: id => (id in values ? { value: values[id] } : null),
    querySelector: () => ({ value: checked }),
    querySelectorAll: () => pcts.map(([b, p, v]) => ({ value: v, dataset: { fxPct: `${b}|${p}` } })),
  };
}
function actions(values, extra = {}) {
  const calls = [], state = { split: null }, s = st();
  const client = { act: async (m, n, b) => { calls.push([m, n, b]); if (extra.fail) throw extra.fail; return demoGet('household/split'); } };
  let painted = 0;
  const sp = createSplit({ client, st: s, h, setData: d => { state.split = d; }, repaint: () => { painted++; }, doc: fakeDoc(values, extra.kind, extra.pcts) });
  return { sp, calls, s, state, painted: () => painted };
}

test('sharing an expense sends the day, the amount, the bucket and the note, nothing else; a bad amount sends nothing', async () => {
  const a = actions({ 'fx-ex-day': '2026-12-10', 'fx-ex-amount': '42,5', 'fx-ex-bucket': 'home', 'fx-ex-note': 'plumber' });
  await a.sp.add();
  assert.deepEqual(a.calls, [['POST', 'household/common', { day: '2026-12-10', amount: 42.5, bucket: 'home', note: 'plumber' }]]);
  const b = actions({ 'fx-ex-amount': '0' });
  await b.sp.add();
  assert.equal(b.calls.length, 0); assert.match(b.s.splitError, /above zero/);
});

test('settle quotes the balance it was shown; reopen and remove name an id; income and rule go as typed', async () => {
  const a = actions({ 'fx-income': '2500', 'fx-rule-cad': 'weekly', 'fx-rule-buckets': 'Home, Pets ,', 'fx-income-x': '' }, { kind: 'by-category', pcts: [['home', 'alice', '60'], ['home', 'bob', '40'], ['pets', 'alice', ''], ['zzz', 'alice', '5']] });
  await a.sp.settle('abc123'); await a.sp.reopen('7'); await a.sp.remove('3'); await a.sp.agree('2'); await a.sp.income('set'); await a.sp.income('clear'); await a.sp.propose();
  assert.deepEqual(a.calls, [
    ['POST', 'household/split/settle', { balance_id: 'abc123' }], ['DELETE', 'household/split/settle/7', undefined], ['DELETE', 'household/common/3', undefined],
    ['POST', 'household/split/settings/agree', { rev: 2 }], ['PUT', 'household/split/income', { monthly: 2500 }], ['PUT', 'household/split/income', { monthly: null }],
    ['PUT', 'household/split/settings', { kind: 'by-category', cadence: 'weekly', buckets: ['home', 'pets'], shares: { home: { alice: 60, bob: 40 } } }],
  ]);
});

test('a refusal of the server is said under the title and the screen is not changed', async () => {
  const a = actions({}, { fail: Object.assign(new Error('the balance changed: read it again'), { status: 422 }) });
  await a.sp.settle('x');
  assert.equal(a.s.splitError, 'the balance changed: read it again'); assert.equal(a.state.split, null); assert.equal(a.painted(), 1);
  const b = actions({}, { fail: Object.assign(new Error('boom'), { status: 500 }) });
  await b.sp.settle('x'); assert.match(b.s.splitError, /Could not save/);
});

test('the demo client runs the whole settle-up without a server', async () => {
  fresh();
  const c = createClient({ demo: true });
  const before = await c.get('household/split');
  const after = await c.act('POST', 'household/split/settle', { balance_id: before.balance.id });
  assert.equal(after.expenses.length, 0); assert.equal(after.settlements.length, 1); assert.equal(after.balance.transfers.length, 0);
  await assert.rejects(c.act('POST', 'household/split/settle', { balance_id: 'stale' }), /changed|nothing/);
  const added = await c.act('POST', 'household/common', { day: '2026-12-10', amount: 20, bucket: 'groceries' });
  assert.equal(added.expenses.length, 1);
  await assert.rejects(c.act('POST', 'household/nope', {}), /no such write/);
});
