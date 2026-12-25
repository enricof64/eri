// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPut } from '../js/finance/demo.js';
import { settings, switchesModel, switchesPatch, switchesCardHtml } from '../js/finance-app/view-settings.js';
import { offReason } from '../js/finance-app/layer-off.js';
import { flows } from '../js/finance-app/view-budget.js';
import { roles } from '../js/finance-app/view-roles.js';
import { parseRoute, routeHref, navFor } from '../js/finance-app/router.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const fake = (setting, calls = []) => ({
  get: async (name) => { calls.push(['get', name]); if (name === 'native/plan/setting') { if (setting instanceof Error) throw setting; return clone(setting); } throw Object.assign(new Error('off'), { kind: 'disabled', status: 404 }); },
  put: async (name, body) => { calls.push(['put', name, body]); return {}; },
});
const SERVER_ON = { available: true, features: { cashflow: true }, enabled: false, cashflow_enabled: false };
const prefs = { hidden: false, person: 'me', range: '1Y' };
const rc = lang => ({ h: makeApp(lang), width: 900 });

test('router: the settings screen has its own route and lights up Budget e cassa', () => {
  assert.deepEqual(parseRoute('#/settings'), { name: 'settings', id: '' });
  assert.equal(routeHref('settings'), '#/settings');
  assert.equal(navFor({ name: 'settings' }), 'flows');
});

test('switchesModel and switchesPatch: both layers, the cash-flow layer forces the plan on', () => {
  assert.equal(switchesModel(null), null);
  assert.equal(switchesModel({ available: false }), null);
  assert.deepEqual(switchesModel({ available: true, features: { cashflow: true }, enabled: true, cashflow_enabled: true }), { plan: true, cashflow: true, cashflowOffered: true });
  assert.equal(switchesModel({ available: true, features: { cashflow: true }, enabled: false, cashflow_enabled: true }).cashflow, false);
  assert.equal(switchesModel({ available: true, features: {}, enabled: true }).cashflowOffered, false);
  assert.deepEqual(switchesPatch(false, true, true), { enabled: true, cashflow_enabled: true });
  assert.deepEqual(switchesPatch(true, false, true), { enabled: true, cashflow_enabled: false });
  assert.deepEqual(switchesPatch(false, false, true), { enabled: false, cashflow_enabled: false });
  assert.deepEqual(switchesPatch(true, true, false), { enabled: true }, 'no cash-flow key when the server does not offer the layer');
});

test('the settings card shows both toggles when offered, only the plan plus a plain line when not, in both languages', async () => {
  const data = await settings.load({ client: fake(SERVER_ON), prefs });
  for (const lang of ['en', 'it']) {
    const html = settings.render(data, rc(lang));
    assert.match(html, /name="plan"/); assert.match(html, /name="cashflow"/);
    assert.match(html, lang === 'en' ? /Budget and cash/ : /Budget e cassa/); assert.match(html, lang === 'en' ? /Planning/ : /Pianificazione/);
    assert.ok(!/checked/.test(html));
    assert.ok(!/undefined|NaN|\[object/.test(html), lang);
  }
  const noCf = await settings.load({ client: fake({ available: true, features: {}, enabled: true }), prefs });
  const html = settings.render(noCf, rc('en'));
  assert.match(html, /name="plan"[^>]*checked/); assert.ok(!/name="cashflow"/.test(html)); assert.match(html, /id="fa-set-cashflow-na"/);
  const none = await settings.load({ client: fake({ available: false }), prefs });
  assert.match(settings.render(none, rc('it')), /non è disponibile qui/);
  const down = await settings.load({ client: fake(Object.assign(new Error('x'), { kind: 'disabled' })), prefs });
  assert.ok(settings.render(down, rc('en')).length > 0);
  const fam = await settings.load({ client: fake(SERVER_ON), prefs: { ...prefs, person: 'family' } });
  assert.match(settings.render(fam, rc('en')), /personal/);
});

test('saving writes enabled and cashflow_enabled to plan/setting, then reads the setting again', async () => {
  const calls = [];
  const client = fake(SERVER_ON, calls);
  const data = await settings.load({ client, prefs });
  const vals = { plan: { type: 'checkbox', checked: false }, cashflow: { type: 'checkbox', checked: true } };
  const form = { handlers: [], addEventListener(t, fn) { this.handlers.push(fn); }, querySelector: sel => { const m = /name="(\w+)"/.exec(sel); return vals[m[1]] || null; }, querySelectorAll: () => [] };
  const el = { querySelector: () => form };
  let painted = 0;
  const ctx = { client, prefs, main: { querySelector: () => null }, rerender: () => { painted++; } };
  settings.after(el, data, ctx);
  await form.handlers[0]({ preventDefault() {} });
  assert.deepEqual(calls.find(c => c[0] === 'put'), ['put', 'plan/setting', { enabled: true, cashflow_enabled: true }]);
  assert.equal(data.msg.kind, 'ok'); assert.equal(painted, 1);
});

test('the demo server accepts the plan switch', () => {
  const r = demoPut('plan/setting', { enabled: false, cashflow_enabled: false });
  assert.equal(r.enabled, false);
  assert.equal(demoGet('native/plan/setting').enabled, false);
  demoPut('plan/setting', { enabled: true, cashflow_enabled: true });
});

test('offReason: the person\'s own switch is off, versus a server without the layer', async () => {
  assert.equal(await offReason({ client: fake(SERVER_ON) }), 'switch');
  assert.equal(await offReason({ client: fake({ ...SERVER_ON, enabled: true, cashflow_enabled: false }) }), 'switch');
  assert.equal(await offReason({ client: fake({ available: true, features: {}, enabled: false }) }), 'server');
  assert.equal(await offReason({ client: fake(Object.assign(new Error('404'), { status: 404 })) }), 'server');
});

test('the empty cash-flow pages say plainly to turn the switch on, with a button to Settings, never a dead end', async () => {
  const lc = client => ({ client, prefs, route: { name: 'flows', id: 'month' }, caps: {}, signal: undefined });
  for (const [screen, ctxOver] of [[flows, {}], [roles, { route: { name: 'roles', id: '' } }]]) {
    const data = await screen.load({ ...lc(fake(SERVER_ON)), ...ctxOver });
    assert.equal(data.off, true); assert.equal(data.why, 'switch');
    const en = screen.render(data, rc('en')), it = screen.render(data, rc('it'));
    assert.match(en, /Turn on Budget and cash in Settings/); assert.match(en, /href="#\/settings"[^>]*>Open Settings</);
    assert.match(it, /Attiva Budget e cassa nelle Impostazioni/); assert.match(it, /href="#\/settings"/);
    const server = await screen.load({ ...lc(fake({ available: true, features: {}, enabled: false })), ...ctxOver });
    assert.equal(server.why, 'server');
    assert.match(screen.render(server, rc('en')), /not turned on here/);
  }
});
