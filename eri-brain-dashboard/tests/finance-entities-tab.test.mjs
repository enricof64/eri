// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, participations and companies of SPEC 926: the list with invitations, one entity's page (register chart + table, what it holds),
// the blocks of a stake in an asset page, paths, actions. Invented data; the actions run against a fake client, no DOM.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { viewPath, classifyError } from '../js/finance/contract.js';
import { hasEntities, renderEntities, renderEntity, renderStakeBlocks, registerChart, createEntitiesTab } from '../js/finance/entities-tab.js';
import { renderDetail } from '../js/finance/assets-tab.js';

const h = makeH('en');
const hi = makeH('it');
const meta = { provider: 'eri', as_of: '2026-10-12', currency: 'EUR', capabilities: { assets: true, asset_valuations: true, entities: true } };
const basis = { includes: ['the register as the members typed it'], excludes: ['the entity content'], source: 'ERI entities', as_of: '2026-09-30', note: '' };
const row = (label, kind, percent) => ({ holder_label: label, kind, percent, third_party: kind === 'external' });
const mine = { id: 'ent_1', name: 'Alpha Works', kind: 'company', currency: 'EUR', status: 'active', role: 'owner', accepted: true, equity: 500000, equity_as_of: '2026-09-30',
  basis, register: [row('Holder One', 'external', 30), row('carol', 'me', 20)], unlisted_percent: 50, members: ['carol'] };
const invited = { id: 'ent_2', name: 'Beta Partners', kind: 'partnership', currency: 'EUR', status: 'active', role: 'member', accepted: false, register: [], members: [] };
const list = { meta, entities: [mine, invited], basis };

test('participations show only where the server declares them', () => {
  assert.equal(hasEntities({ meta }), true);
  assert.equal(hasEntities({ meta: { capabilities: { assets: true } } }), false);
  assert.equal(hasEntities(null), false);
});

test('the list: the invitation first with accept and decline, a row per entity with my share, a dash and a word instead of a missing figure', () => {
  const html = renderEntities(list, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Alpha Works', 'Beta Partners', 'Invitation', 'data-fx-en-accept="ent_2"', 'data-fx-en-decline="ent_2"', 'data-fx-en-open="ent_1"', 'data-fx-en-add']) assert.ok(html.includes(t), t);
  assert.match(html, /20(\.0)?%/);
  assert.doesNotMatch(html, /data-fx-en-open="ent_2"/);                                  // an invitation opens nothing
  assert.match(renderEntities({ meta, entities: [], basis }, {}, h), /No company yet/);
  assert.match(renderEntities(list, { en: { form: true } }, h), /fx-en-name/);
  assert.match(renderEntities(list, {}, hi), /Partecipazioni e società/);
  assert.equal(renderEntities(null, {}, h), '');
  assert.match(renderEntities({ meta, entities: [{ ...mine, equity: null, register: [] }], basis }, {}, h), /No equity declared/);
});

test('the register: a chart with a text alternative, the same numbers as a table, the rest shown as not listed, nothing normalised', () => {
  const html = renderEntity({ meta, entity: mine, look_through: null }, {}, h);
  assert.match(html, /<svg[^>]*role="img"[^>]*aria-label="Register of Alpha Works: Holder One 30%, carol 20%, Not listed: 50%"/);
  assert.match(html, /<table class="fx-sr"><caption>Register<\/caption>/);
  for (const t of ['Holder One', 'External holder', 'third party', 'You', 'Not listed: 50%', 'data-fx-en-myrow="ent_1"', 'data-fx-en-xrow="ent_1"', 'data-fx-en-invite="ent_1"', 'data-fx-en-leave="ent_1"']) assert.ok(html.includes(t), t);
  assert.equal(registerChart([], 100, 'x', h), '');
  const member = renderEntity({ meta, entity: { ...mine, role: 'member' } }, {}, h);
  assert.doesNotMatch(member, /data-fx-en-xrow|data-fx-en-invite|data-fx-en-equity/);       // an ERI member edits only their own row
  assert.match(member, /data-fx-en-myrow/);
});

test('what the entity holds: my items with their value, another member\'s as a neutral line, nothing summed into a personal total', () => {
  const look = { items: [{ kind: 'asset', id: 'ast_5', name: 'Company van', value: 30000, currency: 'EUR', mine: true }, { kind: 'account', id: '', mine: false }],
    totals: [{ currency: 'EUR', value: 30000, count: 1 }], basis };
  const html = renderEntity({ meta, entity: mine, look_through: look }, {}, h);
  for (const t of ['Company van', 'An item of another member', 'never added', 'data-fx-en-unhold="asset|ast_5"', 'Total (1 of yours)']) assert.ok(html.includes(t), t);
  assert.doesNotMatch(html, /NaN|undefined|>null</);
});

test('a stake: percent, basis, method, the once-only note, the estimate button, returns with dashes for null, loans listed apart', () => {
  const asset = { id: 'ast_9', name: 'My Alpha stake', category: 'equity_stake', currency: 'EUR', status: 'held', value: 100000, value_total: 100000, value_as_of: '2026-10-01', my_share_percent: 100, scope: 'person:carol',
    stake: { entity_id: 'ent_1', entity_name: 'Alpha Works', stake_percent: 20, cost_basis: 10950, valuation_method: 'net_equity', shareholders_summary: '2 holder(s) listed, 50% not listed' } };
  const d = { asset,
    stakeDetail: { meta, asset_id: 'ast_9', stake: asset.stake, net_equity_estimate: 100000, currency: 'EUR', basis },
    profitability: { meta: { ...meta, warnings: ['no confirmed movement in the period: distributions are not computed'] }, asset_id: 'ast_9', date_from: '2026-01-01', date_to: '2026-12-31', currency: 'EUR',
      distributions_received: null, yield_on_cost: null, total_gain: 3450, multiple: 1.2917, money_weighted_return: 9.85, n_confirmed: 0, basis },
    stakeLoans: { meta, asset_id: 'ast_9', currency: 'EUR', total_residual: 15000, basis, loans: [{ id: 'sln_1', asset_id: 'ast_9', principal_initial: 20000, principal_residual: 15000, residual_as_of: '2026-09-01', rate_annual: 3.5, subordinated: true, stale: true }] } };
  const html = renderStakeBlocks(d, {}, h);
  assert.doesNotMatch(html, /NaN|undefined|\[object|>null<|Infinity/);
  for (const t of ['Alpha Works', 'Net equity (an estimate you approve)', 'never times the stake percentage as well', 'data-fx-en-ne="ast_9"', 'Money-weighted return', '1.29×', 'Total gain',
    'not discounted', 'subordinated', 'residual overdue', 'data-fx-en-loandel="sln_1"', 'data-fx-en-loanadd', '2 holder(s) listed']) assert.ok(html.includes(t), t);
  assert.match(html, /20(\.0)?%/);
  assert.match(html, /—/);                                                              // a null yield is a dash, never a zero
  assert.equal(renderStakeBlocks({ asset: { id: 'a', name: 'x' } }, {}, h), '');
  assert.match(renderStakeBlocks(d, {}, hi), /Finanziamenti soci/);
  assert.match(renderDetail({ asset }, {}, h), /Stake in a company/);                    // the plain asset page knows the category
  assert.doesNotMatch(renderDetail({ asset }, {}, h), /data-fx-as-attach/);
});

test('the add form of plain assets does not offer a stake (it has its own operation)', async () => {
  const { renderList } = await import('../js/finance/assets-tab.js');
  const html = renderList({ assets: { meta, assets: [], totals: [], basis }, liabilities: null }, { as: { form: true } }, h);
  assert.doesNotMatch(html, /value="equity_stake"/);
  assert.match(html, /value="real_estate"/);
});

test('paths: the entity reads and the stake reads; nothing else', () => {
  assert.equal(viewPath('entities'), '/v1/finance/view/entities');
  assert.equal(viewPath('entities/ent_1'), '/v1/finance/view/entities/ent_1');
  assert.equal(viewPath('entities/ent_1/register'), '/v1/finance/view/entities/ent_1/register');
  assert.equal(viewPath('entities/ent_1/accounts'), '/v1/finance/view/entities/ent_1/accounts');
  assert.equal(viewPath('assets/ast_9/stake'), '/v1/finance/view/assets/ast_9/stake');
  assert.equal(viewPath('assets/ast_9/shareholder-loans'), '/v1/finance/view/assets/ast_9/shareholder-loans');
  assert.throws(() => viewPath('entities/a/b/c'));
  assert.throws(() => viewPath('entities/a/write'));
  assert.equal(classifyError({ code: 'finance.entity_disabled' }), 'disabled');
  assert.equal(classifyError({ code: 'finance.entity_not_found' }), 'not_found');
});

test('the actions: one assets/write each; a 409, a 403 and an over-100 register each say so; the screen reloads', async () => {
  const sent = []; let reloads = 0; const st = {};
  const mk = err => createEntitiesTab({ st, h, get: async () => ({}), reload: async () => { reloads++; },
    client: { post: async (name, body) => { sent.push([name, body]); if (err) throw Object.assign(new Error('x'), err); return { message: 'Register updated.' }; } } });
  const tab = mk(null);
  await tab.write('shareholder_set', { entity: 'ent_1', holder: 'eri_member', percent: '25' });
  assert.deepEqual(sent[0], ['assets/write', { operation: 'shareholder_set', args: { entity: 'ent_1', holder: 'eri_member', percent: '25' } }]);
  assert.equal(st.en.msg, 'Register updated.'); assert.equal(reloads, 1);
  await mk({ status: 409 }).write('x', {}); assert.match(st.en.msg, /changed meanwhile/);
  await mk({ status: 403 }).write('x', {}); assert.match(st.en.msg, /not yours/);
  await mk({ status: 422, code: 'finance.entity_register_invalid' }).write('x', {}); assert.match(st.en.msg, /more than 100%/);
  assert.equal(tab.handle({ target: { closest: () => null } }), false);
  const btn = { dataset: { fxEnAccept: 'ent_2' } };
  assert.equal(tab.handle({ target: { closest: sel => (sel === '[data-fx-en-accept]' ? btn : null) } }), true);
  await new Promise(r => setTimeout(r, 0));
  assert.deepEqual(sent.at(-1), ['assets/write', { operation: 'entity_accept', args: { entity: 'ent_2' } }]);
});

test('the reads of a stake page: returns, loans and the stake read, each failing on its own', async () => {
  const asked = [];
  const tab = createEntitiesTab({ st: {}, h, reload: async () => {}, client: {}, get: async (n, p) => { asked.push([n, p]); if (n.endsWith('/shareholder-loans')) throw Object.assign(new Error('x'), { status: 404 }); return { ok: n }; } });
  const got = await tab.loadStake({ id: 'ast_9' }, '2026-10-12');
  assert.deepEqual(asked.map(a => a[0]), ['assets/ast_9/profitability', 'assets/ast_9/shareholder-loans', 'assets/ast_9/stake']);
  assert.deepEqual(asked[0][1], { from: '2026-01-01' });
  assert.equal(got.stakeLoans, null); assert.equal(got.stakeDetail.ok, 'assets/ast_9/stake');
});
