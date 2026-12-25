// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPost } from '../js/finance/demo.js';
import { activity, chooserHtml, ledgerHtml, planHtml, taxHtml, rulesHtml, reportHtml } from '../js/finance-app/view-activity.js';
import { activitiesModel, ledgerModel, planModel, roleReportModel, ruleConditions, toBasisPoints, bpText } from '../js/finance-app/activity-model.js';
import { views } from '../js/finance-app/views.js';
import { parseRoute, routeHref, navFor } from '../js/finance-app/router.js';
import { viewPath } from '../js/finance/contract.js';
import { CASH_OPS } from '../js/finance-app/cash-write.js';
import { flatCatalog, makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const text = html => html.replace(/<[^>]+>/g, ' ');
const mk = (calls = []) => ({
  get: async (name, params) => { calls.push(['get', name, params]); return clone(demoGet(name, params)); },
  post: async (name, body) => { calls.push(['post', name, body]); return clone(demoPost(name, body)); },
});
const settle = async v => ({ ok: v });

test('router and contract: the activity section lights up «Budget e cassa» and the reads are built from the allowed shapes only', () => {
  assert.deepEqual(parseRoute('#/activity/12'), { name: 'activity', id: '12' });
  assert.deepEqual(parseRoute('#/activity/x'), { name: 'activity', id: '' });
  assert.equal(routeHref('activity', '3'), '#/activity/3');
  assert.equal(navFor({ name: 'activity' }), 'flows');
  assert.equal(views.activity, activity);
  assert.equal(viewPath('cashflow/activities'), '/v1/finance/view/cashflow/activities');
  assert.equal(viewPath('cashflow/activities/12/ledger', { months: 12, junk: 1 }), '/v1/finance/view/cashflow/activities/12/ledger?months=12');
  assert.equal(viewPath('cashflow/role-report', { month: '2026-12' }), '/v1/finance/view/cashflow/role-report?month=2026-12');
  for (const bad of ['cashflow/activities/x/ledger', 'cashflow/activities/12', 'cashflow/activities/12/write', 'cashflow/activities/1234567890/plan']) assert.throws(() => viewPath(bad), /unknown path/);
  for (const op of ['activity_create', 'activity_category_set', 'activity_rule_set', 'activity_rule_clear', 'activity_tax_set']) assert.ok(CASH_OPS.includes(op), op);
});

test('both catalogs have every key the page uses, with the same placeholders', () => {
  const en = flatCatalog('en'), it = flatCatalog('it');
  const keys = Object.keys(en).filter(k => k.startsWith('finance.activity.') || k === 'finance.app.nav.activity');
  assert.ok(keys.length > 80);
  for (const k of keys) {
    assert.ok(k in it, 'missing it: ' + k);
    assert.deepEqual(String(en[k]).match(/\{\w+\}/g) || [], String(it[k]).match(/\{\w+\}/g) || [], k);
  }
});

test('the model: what the server answered, nothing invented', () => {
  const m = activitiesModel(demoGet('cashflow/activities'));
  assert.equal(m.length, 1);
  assert.deepEqual(m[0].tax, { method: 'percent_of_net', rateBp: 1500, amountCents: 0 });
  assert.deepEqual(m[0].rules[0].text, { field: 'merchant', value: 'plumber' });
  assert.equal(activitiesModel({}), null);
  const l = ledgerModel(demoGet('cashflow/activities/1/ledger'));
  assert.equal(l.months.length, 6); assert.equal(l.months[3].cost, 60000); assert.equal(l.years[0].net, l.months.reduce((s, r) => s + r.net, 0));
  assert.equal(ledgerModel({ months: [{ month: '2026-12', income_cents: 1, tax_reserve_cents: null }] }).months[0].tax, null);
  const p = planModel(demoGet('cashflow/activities/1/plan'));
  assert.equal(p.setAside, 10000); assert.equal(p.categories[0].lumpy, true); assert.equal(p.months[0].free, 531875);
  assert.equal(roleReportModel(demoGet('cashflow/role-report')).roles.length, 3);
  assert.equal(planModel({}), null);
});

test('the form helpers use whole numbers only', () => {
  assert.equal(toBasisPoints('15,5'), 1550); assert.equal(toBasisPoints('0.01'), 1); assert.equal(toBasisPoints('100'), 10000);
  for (const bad of ['', '0', '100.01', '-1', '1e2', '15.555', 'abc']) assert.equal(toBasisPoints(bad), null, bad);
  assert.equal(bpText(1550), '15.5'); assert.equal(bpText(1500), '15'); assert.equal(bpText(5), '0.05');
  assert.deepEqual(ruleConditions('merchant', ' plumber '), { merchant: 'plumber' });
  assert.deepEqual(ruleConditions('contains', 'repair'), { text: { contains: 'repair' } });
  assert.equal(ruleConditions('merchant', ''), null); assert.equal(ruleConditions('regex', 'a'), null); assert.equal(ruleConditions('merchant', 'x'.repeat(81)), null);
});

test('the cards say what they show, in both languages, and hide amounts when asked', () => {
  for (const lang of ['en', 'it']) {
    const h = makeApp(lang);
    const model = activitiesModel(demoGet('cashflow/activities'));
    const data = { list: { ok: demoGet('cashflow/activities') }, model, cur: model[0], ledger: { ok: demoGet('cashflow/activities/1/ledger') }, plan: { ok: demoGet('cashflow/activities/1/plan') }, report: { ok: demoGet('cashflow/role-report') } };
    const all = chooserHtml(h, data) + ledgerHtml(h, data) + planHtml(h, data) + taxHtml(h, model[0]) + rulesHtml(h, model[0]) + reportHtml(h, data);
    assert.match(text(all), /Flat by the park/);
    assert.match(all, /data-act-form="create"/); assert.match(all, /data-act-del="1"/); assert.match(all, /name="rate"[^>]*value="15"/);
    const hid = makeApp(lang, { hidden: true });
    assert.doesNotMatch(text(planHtml(hid, data) + ledgerHtml(hid, data)), /900|375|531/);
  }
  const h = makeApp('en');
  const none = { list: { error: 'disabled' }, ledger: { error: 'none' }, plan: { error: 'none' }, report: { error: 'disabled' } };
  assert.match(chooserHtml(h, none), /fa-card/);
  assert.match(ledgerHtml(h, { ...none, ledger: { ok: { months: [], accounts: 0 } } }), /Side activity/);
});

test('the screen: off while the cash-flow part is off, family has no page, writes go prepare then write and the page is read again', async () => {
  const h = makeApp('en');
  assert.deepEqual(await activity.load({ prefs: { person: 'family' }, caps: {} }), { family: true });
  assert.deepEqual(await activity.load({ prefs: { person: 'me' }, caps: {} }), { off: true });
  const off = { get: async () => { throw Object.assign(new Error('x'), { kind: 'disabled' }); }, post: async () => ({}) };
  assert.deepEqual(await activity.load({ client: off, prefs: { person: 'me' }, caps: { cashflow: true }, route: { id: '' } }), { off: true });
  assert.match(activity.render({ off: true }, { h }), /fa-msg|empty|Classic/i);
  const calls = [];
  const ctx = { client: mk(calls), prefs: { person: 'me' }, caps: { cashflow: true }, route: { id: '' }, h };
  const data = await activity.load(ctx);
  assert.equal(data.cur.id, 1);
  const html = activity.render(data, ctx);
  assert.match(html, /Income and costs by month/); assert.match(html, /Reserves and forecast/); assert.match(html, /Month by role/);
  assert.deepEqual(calls.filter(c => c[0] === 'get').map(c => c[1]).sort(), ['cashflow/activities', 'cashflow/activities/1/ledger', 'cashflow/activities/1/plan', 'cashflow/role-report']);
});

test('the demo writes: create is idempotent, a rule and a tax rule are applied and read back', async () => {
  const c = mk();
  await c.post('plan/write', { operation: 'activity_create', args: { label: 'Gig', kind: 'self_employed', rev: 'r' } });
  await c.post('plan/write', { operation: 'activity_create', args: { label: 'GIG', kind: 'self_employed', rev: 'r' } });
  assert.equal(demoGet('cashflow/activities').activities.filter(a => a.label.toLowerCase() === 'gig').length, 1);
  await c.post('plan/write', { operation: 'activity_tax_set', args: { activity: 1, method: 'fixed_per_period', amount_cents: 12000, rev: 'r' } });
  assert.deepEqual(demoGet('cashflow/activities').activities[0].tax, { method: 'fixed_per_period', rate_bp: 0, amount_cents: 12000 });
  await c.post('plan/write', { operation: 'activity_rule_set', args: { activity: 1, category_key: 'repairs', conditions: { text: { contains: 'repair' } }, rev: 'r' } });
  const rules = demoGet('cashflow/activities').activities[0].rules;
  assert.equal(rules.length, 2);
  await c.post('plan/write', { operation: 'activity_rule_clear', args: { activity: 1, rule: rules[1].id, rev: 'r' } });
  assert.equal(demoGet('cashflow/activities').activities[0].rules.length, 1);
  await assert.rejects(() => c.post('plan/write', { operation: 'activity_tax_set', args: { activity: 99, method: 'none', rev: 'r' } }), e => e.status === 422);
  assert.throws(() => demoGet('cashflow/activities/99/ledger'), e => e.status === 404);
});
