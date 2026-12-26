// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPost } from '../js/finance/demo.js';
import { roles } from '../js/finance-app/view-roles.js';
import { views } from '../js/finance-app/views.js';
import { parseRoute, routeHref, navFor } from '../js/finance-app/router.js';
import { tabsHtml } from '../js/finance-app/cash-parts.js';
import { rolesModel, pairsModel, periodModel, confidenceWord, toggleRole, ROLES } from '../js/finance-app/cash-model.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const mk = (over = {}, calls = []) => ({
  get: async (name, params) => { calls.push(['get', name]); if (over[name]) return over[name](params); return clone(demoGet(name, params)); },
  post: async (name, body) => { calls.push(['post', name, body]); return clone(demoPost(name, body)); },
});
const rej = (kind, status = 404) => async () => { throw Object.assign(new Error(kind), { kind, status }); };
const lc = (client, extra = {}) => ({ client, prefs: { hidden: false, person: 'me', range: '1Y' }, route: { name: 'roles', id: '' }, caps: { cashflow: true }, signal: undefined, ...extra });
const rc = (lang = 'en', hidden = false, extra = {}) => ({ h: makeApp(lang, { hidden }), width: 1000, ...extra });
const text = html => html.replace(/<[^>]+>/g, ' ');

test('router: «Conti e ruoli» is a section that lights up «Budget e cassa»', () => {
  assert.deepEqual(parseRoute('#/roles'), { name: 'roles', id: '' });
  assert.equal(routeHref('roles'), '#/roles');
  assert.equal(navFor({ name: 'roles' }), 'flows');
  assert.equal(views.roles, roles);
  assert.match(tabsHtml(makeApp('en'), 'month', '2026-12-11'), /href="#\/roles"[^>]*>Accounts and roles</);
});

test('the roles model: tags for the confirmed, a suggestion with its reasons, the rest open; a suggestion is never a confirmed role', () => {
  const m = rolesModel(demoGet('cashflow/roles'), demoGet('accounts'));
  assert.deepEqual(m.confirmed.map(r => r.roles), [['income'], ['spending'], ['side_activity'], ['savings']]);
  assert.ok(m.suggestions.some(s => s.account === 'c3' && s.roles[0] === 'shared_household' && s.reasons.length === 2 && s.confidence > 0.85));
  assert.ok(m.rows.find(r => r.account === 'c3').roles.length === 0 && m.rows.find(r => r.account === 'c3').kind === 'suggested');
  assert.ok(m.open.some(o => o.account === 'c6'));
  assert.ok(m.rows.every((r, i) => i === 0 || m.rows[i - 1].name.localeCompare(r.name) <= 0));
  const multi = rolesModel({ roles: [{ account: 'x', name: 'Joint', role: 'spending', roles: ['spending', 'savings', 'bogus'], origin: 'person' }], suggestions: [], unassigned: [] }, null);
  assert.deepEqual(multi.confirmed[0].roles, ['spending', 'savings']);
  assert.equal(rolesModel({}, null), null);
  assert.equal(confidenceWord(0.91), 'high'); assert.equal(confidenceWord(0.7), 'medium'); assert.equal(confidenceWord(null), 'low');
});

test('toggleRole keeps the server order, ignores unknown roles and never duplicates', () => {
  assert.deepEqual(toggleRole(['savings'], 'income', true), ['income', 'savings']);
  assert.deepEqual(toggleRole(['income', 'savings'], 'income', false), ['savings']);
  assert.deepEqual(toggleRole(['income'], 'income', true), ['income']);
  assert.deepEqual(toggleRole(['income'], 'wallet', true), ['income']);
  assert.deepEqual(toggleRole(null, '', true), []);
  assert.deepEqual(ROLES, ['income', 'spending', 'shared_household', 'side_activity', 'savings', 'other']);
});

test('the pairs model: the ambiguous queue lists every option and chooses none; amounts are cents', () => {
  const m = pairsModel(demoGet('cashflow/transfers'));
  assert.equal(m.queue.length, 1); assert.equal(m.queue[0].amount, 30000); assert.equal(m.queue[0].options.length, 2);
  assert.deepEqual(m.queue[0].options.map(o => o.in), ['tx-i-1', 'tx-i-2']);
  assert.equal(m.auto[0].outName, 'Salary account'); assert.equal(m.auto[0].amount, 41000);
  assert.deepEqual(m.confirmed, []);
  assert.equal(pairsModel(null), null);
  assert.equal(periodModel(demoGet('cashflow/period')).daysLeft, 16);
  assert.equal(periodModel({}), null);
});

test('the screen renders in both languages: suggestions, accounts as role tags, period, pairs queue with every option', async () => {
  const data = await roles.load(lc(mk()));
  for (const lang of ['en', 'it']) {
    const html = roles.render(data, rc(lang));
    for (const id of ['fa-roles-sug', 'fa-roles-period', 'fa-roles-acc', 'fa-roles-pairs']) assert.match(html, new RegExp(`id="${id}"`), `${lang} ${id}`);
    assert.match(html, /data-roles-act="confirm"[^>]*data-account="c3"[^>]*data-roles="shared_household"/);
    assert.match(html, /data-roles-act="pair-confirm"[^>]*data-out="tx-o-1"[^>]*data-in="tx-i-1"/);
    assert.match(html, /data-roles-act="pair-confirm"[^>]*data-in="tx-i-2"/);
    assert.match(html, /data-roles-act="pair-clear"/);
    assert.match(html, /fa-chip-warn"><span class="ms"[^>]*>warning<\/span>(several options|più opzioni)/);
    assert.ok(!/undefined|NaN|\[object/.test(html), lang);
  }
  const en = text(roles.render(data, rc('en')));
  assert.match(en, /Salary account/); assert.match(en, /Income/); assert.match(en, /Side activity/); assert.match(en, /Option 2/);
  assert.match(en, /Nothing is paired for you/);
});

test('the role editor is a group of checkboxes, one per role, with what each role means; several may be ticked', async () => {
  const data = await roles.load(lc(mk()));
  data.open = 'c5';
  const html = roles.render(data, rc('en'));
  assert.equal((html.match(/<input type="checkbox" name="role"/g) || []).length, 6);
  assert.match(html, /name="role" value="savings" checked/);
  assert.match(html, /<legend class="fa-sr">Edit the roles of Savings account<\/legend>/);
  assert.match(html, /several roles/);
  assert.match(html, /data-roles-act="clear"/);
});

test('hidden amounts: the pair amounts and the typical income are masked', async () => {
  const data = await roles.load(lc(mk()));
  const plain = text(roles.render(data, rc('en', true)));
  assert.ok(!/\d[\d.,]*\s?€|€\s?\d/.test(plain));
  assert.match(plain, /••••/);
});

test('off, family and failing parts: a way out and an honest line, never an empty box', async () => {
  const off = await roles.load(lc(mk(), { caps: {} }));
  assert.match(roles.render(off, rc('en')), /not turned on here/);
  const allOff = await roles.load(lc(mk({ 'cashflow/roles': rej('disabled'), 'cashflow/transfers': rej('disabled') })));
  assert.equal(allOff.off, true);
  const fam = await roles.load(lc(mk(), { prefs: { hidden: false, person: 'family', range: '1Y' } }));
  assert.match(roles.render(fam, rc('it')), /personale/);
  const part = await roles.load(lc(mk({ 'cashflow/transfers': rej('provider', 502), 'cashflow/period': rej('disabled') })));
  const html = roles.render(part, rc('en'));
  assert.match(html, /id="fa-roles-acc"/); assert.match(html, /could not be loaded/); assert.match(html, /not turned on for you yet/);
});

/* the wiring, with a fake of the DOM the handlers need */
function fakeEl(spec) {
  const mkEl = d => ({ dataset: d.dataset, checked: d.checked, value: d.value, handlers: {}, disabled: false, addEventListener(t, f) { (this.handlers[t] ||= []).push(f); } });
  const list = spec.map(s => ({ sel: s.sel, el: mkEl(s) }));
  return { list, querySelector: () => null, querySelectorAll(sel) { return list.filter(x => x.sel === sel).map(x => x.el); } };
}

test('confirm a suggestion: role_set with the suggested roles, then the page is read again and shows the account as confirmed', async () => {
  const calls = [];
  const client = mk({}, calls);
  const data = await roles.load(lc(client));
  let rerender = 0;
  const ctx = { ...lc(client), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => { rerender++; } };
  const el = fakeEl([{ sel: '[data-roles-act="confirm"]', dataset: { account: 'c3', roles: 'shared_household' } }]);
  roles.after(el, data, ctx);
  calls.length = 0;
  await el.list[0].el.handlers.click[0]();
  assert.deepEqual(calls.filter(c => c[0] === 'post').map(c => c[1]), ['plan/prepare', 'plan/write']);
  assert.deepEqual(calls[0][2], { operation: 'role_set', args: { account: 'c3', roles: ['shared_household'] } });
  assert.ok(calls.some(c => c[1] === 'cashflow/roles'));
  assert.equal(rerender, 1);
  const m = rolesModel(data.roles.ok, data.accounts.ok);
  assert.deepEqual(m.confirmed.find(r => r.account === 'c3').roles, ['shared_household']);
  assert.match(roles.render(data, rc('en')), />Done\.</);
});

test('the pair buttons call pair_confirm and pair_clear with exactly the two movement ids; a refusal of the service is said in words', async () => {
  const calls = [];
  const client = mk({}, calls);
  const data = await roles.load(lc(client));
  const ctx = { ...lc(client), h: makeApp('en'), main: { querySelector: () => null }, rerender: () => {} };
  const el = fakeEl([{ sel: '[data-roles-act="pair-confirm"]', dataset: { out: 'tx-o-1', in: 'tx-i-2' } }, { sel: '[data-roles-act="pair-clear"]', dataset: { out: 'tx-o-9', in: 'tx-i-9' } }]);
  roles.after(el, data, ctx);
  calls.length = 0;
  await el.list[0].el.handlers.click[0]();
  assert.deepEqual(calls.find(c => c[1] === 'plan/prepare')[2], { operation: 'pair_confirm', args: { out_tx: 'tx-o-1', in_tx: 'tx-i-2' } });
  assert.equal(pairsModel(data.transfers.ok).confirmed.length, 1);
  assert.equal(pairsModel(data.transfers.ok).queue.length, 0, 'the ambiguous entry is decided');
  const stale = { ...client, post: async () => { throw Object.assign(new Error('x'), { status: 409 }); } };
  const ctx2 = { ...ctx, client: stale };
  roles.after(el, data, ctx2);
  await el.list[1].el.handlers.click[1]();
  assert.equal(data.msg.key, 'finance.cash.msg.fail.stale');
  assert.match(roles.render(data, rc('it')), /dati sono cambiati/);
});
