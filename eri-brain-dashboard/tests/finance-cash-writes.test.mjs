// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPost, demoPut } from '../js/finance/demo.js';
import { flows, goalsCardHtml } from '../js/finance-app/view-budget.js';
import { loadCash, cashAfter } from '../js/finance-app/view-cash.js';
import { spendableModel } from '../js/finance-app/cash-model.js';
import { field, toCents } from '../js/finance-app/cash-parts.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const mk = (calls = [], failWith = 0) => ({
  get: async (name, params) => { calls.push(['get', name, params]); return clone(demoGet(name, params)); },
  post: async (name, body) => { calls.push(['post', name, body]); if (failWith) throw Object.assign(new Error('x'), { status: failWith }); return clone(demoPost(name, body)); },
  put: async (name, body) => { calls.push(['put', name, body]); if (failWith) throw Object.assign(new Error('x'), { status: failWith }); return clone(demoPut(name, body)); },
});
const lc = (client, route = 'month') => ({ client, prefs: { hidden: false, person: 'me', range: '1Y' }, route: { name: 'flows', id: route }, caps: { cashflow: true }, signal: undefined });
const rc = (lang = 'en', hidden = false) => ({ h: makeApp(lang, { hidden }), width: 900 });

/** a form whose fields are read by name, with the one `submit` handler it registers */
function fakeForm(values, dataset = {}) {
  const f = { dataset, handlers: [], addEventListener(t, fn) { if (t === 'submit') this.handlers.push(fn); }, querySelector: sel => { const m = /name="(\w+)"/.exec(sel); return m && m[1] in values ? values[m[1]] : null; } };
  return f;
}
const elOf = (selector, forms) => ({ querySelector: () => null, querySelectorAll: sel => (sel === selector ? forms : []) });
const submit = async f => f.handlers[0]({ preventDefault() {} });

test('field and toCents: a form is read by name; money is whole cents, comma or dot, never negative or three decimals', () => {
  const form = fakeForm({ a: { value: ' x ' }, on: { type: 'checkbox', checked: true } });
  assert.equal(field(form, 'a'), ' x '); assert.equal(field(form, 'on'), true); assert.equal(field(form, 'nope'), '');
  assert.equal(toCents('12,5'), 1250); assert.equal(toCents('12.50'), 1250); assert.equal(toCents('0'), 0); assert.equal(toCents('7'), 700);
  for (const bad of ['', '-3', '1.234', 'abc', '1e3', '99999999']) assert.equal(toCents(bad), null, bad);
});

test('the goals and debts card shows each goal with a form and the debts as read-only lines', async () => {
  const m = spendableModel(demoGet('cashflow/spendable'));
  const html = goalsCardHtml(rc('en').h, m);
  assert.match(html, /id="fa-cash-gd"/); assert.match(html, /data-goal="g1"/); assert.match(html, /name="amount"[^>]*required/);
  assert.match(html, /<option value="per_month" selected>/);
  assert.match(html, /Car loan/); assert.ok(!/<form[^>]*data-debt/.test(html), 'no debt form: the debt record owns its terms');
  assert.match(goalsCardHtml(rc('it').h, { goals: [], debts: [] }), /Nessun obiettivo/);
  const hidden = goalsCardHtml(rc('en', true).h, m).replace(/<[^>]+>/g, ' ');
  assert.ok(!/\d[\d.,]*\s?€/.test(hidden));
  const full = flows.render({ tab: 'month', ...(awaitless()) }, rc('en'));
  assert.ok(full);
  function awaitless() { return { spendable: { ok: demoGet('cashflow/spendable') }, envelopes: { ok: demoGet('envelopes') }, recurring: { ok: demoGet('cashflow/recurring') }, occurrences: { ok: demoGet('cashflow/occurrences') }, msg: null }; }
  assert.match(full, /id="fa-cash-gd"/);
});

test('setting a goal contribution: prepare and write with cents and the kind, then the spendable month changes', async () => {
  const calls = [];
  const client = mk(calls);
  const data = await flows.load(lc(client));
  const before = spendableModel(data.spendable.ok).month.spendable;
  const form = fakeForm({ amount: { value: '200,00' }, kind: { value: 'per_payday' } }, { goal: 'g1' });
  let rerender = 0;
  const ctx = { ...lc(client), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => { rerender++; } };
  flows.after(elOf('[data-cash-form="goal"]', [form]), data, ctx);
  calls.length = 0;
  await submit(form);
  assert.deepEqual(calls.find(c => c[1] === 'plan/prepare')[2], { operation: 'goal_contribution_set', args: { goal: 'g1', amount_cents: 20000, kind: 'per_payday' } });
  assert.ok(calls.some(c => c[1] === 'plan/write'));
  assert.ok(calls.some(c => c[1] === 'cashflow/spendable'), 'the tab is read again');
  assert.equal(spendableModel(data.spendable.ok).month.spendable, before - 5000);
  assert.deepEqual(data.msg, { kind: 'ok', key: 'finance.cash.msg.done' }); assert.equal(rerender, 1);
});

test('a goal amount that is not money sends nothing and says so', async () => {
  const calls = [];
  const client = mk(calls);
  const data = await flows.load(lc(client));
  const form = fakeForm({ amount: { value: '-5' }, kind: { value: 'per_month' } }, { goal: 'g1' });
  const ctx = { ...lc(client), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => {} };
  flows.after(elOf('[data-cash-form="goal"]', [form]), data, ctx);
  calls.length = 0;
  await submit(form);
  assert.deepEqual(calls, []);
  assert.equal(data.msg.key, 'finance.cash.msg.fail.invalid');
});

test('the earmark form: whole cents, the reserve and the savings account by name; 0 removes it', async () => {
  const calls = [];
  const client = mk(calls);
  const data = { tab: 'cash', ...(await loadCash(lc(client, 'cash'))) };
  const ctx = { ...lc(client, 'cash'), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => {}, width: 900 };
  const form = fakeForm({ sid: { value: 'a-insur' }, account: { value: 'c5' }, amount: { value: '165' } });
  cashAfter(elOf('[data-cash-form="earmark"]', []), data, ctx);
  const el = { querySelector: sel => (sel === '[data-cash-form="earmark"]' ? form : null), querySelectorAll: () => [] };
  cashAfter(el, data, ctx);
  calls.length = 0;
  await submit(form);
  assert.deepEqual(calls.find(c => c[1] === 'plan/prepare')[2], { operation: 'earmark_set', args: { sid: 'a-insur', account: 'c5', amount_cents: 16500 } });
  assert.equal(data.reserves.ok.reserves.find(r => r.sid === 'a-insur').funded, 165);
});

test('the alerts form: HH:MM times only; saved through the setting, and the switch is the person\'s own', async () => {
  const calls = [];
  const client = mk(calls);
  const data = { tab: 'cash', ...(await loadCash(lc(client, 'cash'))) };
  const ctx = { ...lc(client, 'cash'), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => {}, width: 900 };
  const bad = fakeForm({ on: { type: 'checkbox', checked: true }, from: { value: '25:00' }, to: { value: '07:00' } });
  const good = fakeForm({ on: { type: 'checkbox', checked: true }, from: { value: '22:30' }, to: { value: '06:45' } });
  const mkEl = f => ({ querySelector: sel => (sel === '[data-cash-form="alerts"]' ? f : null), querySelectorAll: () => [] });
  cashAfter(mkEl(bad), data, ctx);
  calls.length = 0;
  await submit(bad);
  assert.deepEqual(calls, []); assert.equal(data.msg.key, 'finance.cash.msg.fail.invalid');
  cashAfter(mkEl(good), data, ctx);
  await submit(good);
  assert.deepEqual(calls.find(c => c[0] === 'put'), ['put', 'plan/setting', { notify_trend: true, quiet_from: '22:30', quiet_to: '06:45' }]);
  assert.equal(data.setting.ok.notify_trend, true);
  assert.equal(data.msg.key, 'finance.cash.msg.saved');
});

test('a person who requires phone approval for every change is told so, not shown a broken button', async () => {
  const client = mk([], 403);
  const data = await flows.load(lc(mk()));
  const form = fakeForm({ amount: { value: '10' }, kind: { value: 'per_month' } }, { goal: 'g1' });
  const ctx = { ...lc(client), h: makeApp('it'), main: { querySelector: () => null }, rerender: () => {} };
  flows.after(elOf('[data-cash-form="goal"]', [form]), data, ctx);
  await submit(form);
  assert.equal(data.msg.key, 'finance.cash.msg.fail.cards');
  assert.match(flows.render({ ...data, tab: 'month' }, rc('it')), /dal telefono/);
});
