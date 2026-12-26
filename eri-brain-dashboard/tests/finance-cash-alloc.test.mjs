// SPDX-License-Identifier: MPL-2.0
// CF8 (the Allocation editor) and CF9 (the monthly report and the best month) on the web screens. Invented demo data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet, demoPost } from '../js/finance/demo.js';
import { viewPath } from '../js/finance/contract.js';
import { flows } from '../js/finance-app/view-budget.js';
import { allocationCardHtml, reportCardHtml, wireAlloc } from '../js/finance-app/view-alloc.js';
import { spendableModel, allocationModel, allocationTargets, allocationLive, suggestedFill, amountToCents, centsToText, reportModel } from '../js/finance-app/cash-model.js';
import { cfResetAllocation } from '../js/finance/demo-cashflow.js';
import { CASH_OPS } from '../js/finance-app/cash-write.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const ok = x => ({ ok: clone(x) });
const rc = (lang = 'en', hidden = false) => ({ h: makeApp(lang, { hidden }), width: 900 });
const mk = (calls = []) => ({
  get: async (name, params) => { calls.push(['get', name, params]); const r = demoGet(name, params); if (r === null || r === undefined) throw Object.assign(new Error('off'), { kind: 'disabled', status: 404 }); return clone(r); },
  post: async (name, body) => { calls.push(['post', name, body]); return clone(demoPost(name, body)); },
});
const lc = client => ({ client, prefs: { hidden: false, person: 'me', range: '1Y' }, route: { name: 'flows', id: 'month' }, caps: { cashflow: true }, signal: undefined });

/** A form whose fields are read by name, with the handlers the Allocation wires. */
function fakeForm(values) {
  const inputs = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, { value: v, focused: false, focus() { this.focused = true; } }]));
  const f = { inputs, on: {}, addEventListener(t, fn) { this.on[t] = fn; }, querySelector(sel) { if (sel === 'input') return Object.values(inputs)[0]; const m = /name="([\w-]+)"/.exec(sel); return m ? inputs[m[1]] || null : null; } };
  return f;
}
function fakeEl(form) {
  const buttons = ['reduce', 'hand', 'suggest'].map(w => ({ dataset: { alloc: w }, disabled: false, handlers: [], addEventListener(t, fn) { this.handlers.push(fn); } }));
  const texts = { '#fa-alloc-live': { textContent: '' }, '#fa-alloc-status': { innerHTML: '' } };
  return { buttons, texts, querySelector: sel => (sel === '[data-cash-form="alloc"]' ? form : texts[sel] || null), querySelectorAll: sel => (sel === '[data-alloc]' ? buttons : sel === '#fa-cash-alloc button' ? buttons : []) };
}

test('contract: the two reads take only their own key; the two edits are screen ops', () => {
  assert.equal(viewPath('cashflow/allocation', { month: '2026-12', x: 1 }), '/v1/finance/view/cashflow/allocation?month=2026-12');
  assert.equal(viewPath('cashflow/report', { months: 6, evil: 'x' }), '/v1/finance/view/cashflow/report?months=6');
  assert.ok(CASH_OPS.includes('allocation_set') && CASH_OPS.includes('allocation_reduce'));
});

test('model: the allocation in cents, the banner from the numbers (never the server sentence), the plan of the reduction', () => {
  const m = allocationModel(demoGet('cashflow/allocation'));
  assert.equal(m.pool, 60000); assert.equal(m.over, 500); assert.equal(m.remainder, -500); assert.equal(m.editable, true);
  assert.equal(m.rows.length, 7);
  assert.equal(m.reduce.fits, true);
  assert.ok(m.reduce.preview.length && m.reduce.preview.every(p => p.next < p.target && p.name));
  assert.equal(m.reduce.preview.reduce((a, p) => a + p.target - p.next, 0), 500);
  assert.equal(allocationModel(null), null); assert.equal(allocationModel({}), null);
  // no pool: nothing is compared, nothing is offered
  const none = allocationModel({ ...demoGet('cashflow/allocation'), pool_cents: null, remainder_cents: null, unassigned_cents: null, over_cents: 0, banner: null });
  assert.equal(none.over, 0); assert.equal(none.reduce, null); assert.equal(none.hasSuggestion, false);
  // a positive remainder is «unassigned» and raises nothing
  const slack = allocationModel({ ...demoGet('cashflow/allocation'), pool_cents: 90000, remainder_cents: 29500, unassigned_cents: 29500, over_cents: 0, banner: null });
  assert.equal(slack.over, 0); assert.equal(slack.unassigned, 29500);
  assert.equal(allocationModel({ ...demoGet('cashflow/allocation'), current: false }).editable, false);
});

test('model: the typed targets become `allocation_set` targets with only the keys the validator accepts', () => {
  const m = allocationModel(demoGet('cashflow/allocation'));
  assert.deepEqual(allocationTargets(m, { food: '170,50', eat: '225', move: '' }), [{ id: 'food', target_cents: 17050 }]);   // eat is unchanged, move is left alone
  assert.ok(allocationTargets(m, { food: '170,50' }).every(t => Object.keys(t).sort().join() === 'id,target_cents' && Number.isInteger(t.target_cents)));
  for (const bad of ['-5', '1.234', 'abc', '1e3']) assert.equal(allocationTargets(m, { food: bad }), null, bad);
  assert.deepEqual(allocationTargets(m, {}), []);
  assert.equal(amountToCents('12,5'), 1250); assert.equal(centsToText(12050), '120.50'); assert.equal(centsToText(12000), '120');
  const live = allocationLive(m, { food: '100' });
  assert.equal(live.allocated, m.allocated - 18000 + 10000); assert.equal(live.over, 0); assert.equal(live.remainder, 60000 - live.allocated);
  assert.equal(allocationLive({ ...m, pool: null }, {}), null);
  const fill = suggestedFill(m);
  assert.equal(Object.keys(fill).length, 7);
  assert.ok(Object.values(fill).every(v => amountToCents(v) !== null));
  const sum = Object.values(fill).reduce((a, v) => a + amountToCents(v), 0);
  assert.ok(sum <= 60000, 'the suggestion is scaled to fit the pool');
});

test('screen: the editor shows the pool, the banner with both choices and the plan, in Italian and English; no server sentence', () => {
  const part = ok(demoGet('cashflow/allocation'));
  const m = allocationModel(part.ok);
  const derived = spendableModel(demoGet('cashflow/spendable')).month.lines;
  const en = allocationCardHtml(rc('en').h, m, part, derived), it = allocationCardHtml(rc('it').h, m, part, derived);
  // the derived part comes from the recurring costs, reserves, goals and debts: read only, no field for it
  assert.match(en, /Already taken out by your recurring costs/); assert.match(it, /Già tolto dalle tue spese ricorrenti/); assert.match(en, /fa-line fa-locked/);
  assert.ok(!/name="t-(fixed_recurring|reserve_set_aside|goals|debt_minimums)"/.test(en));
  assert.match(en, /Free margin/); assert.match(it, /Margine libero/);
  assert.match(en, /id="fa-cash-alloc"/); assert.match(en, /Allocation of the month/); assert.match(it, /Ripartizione del mese/);
  assert.match(en, /above your free margin/); assert.match(it, /supera di .*il margine libero/);
  assert.match(en, /data-alloc="reduce"/); assert.match(en, /data-alloc="hand"/); assert.match(en, /data-alloc="suggest"/);
  assert.match(en, /name="t-food"[^>]*value="180"/); assert.match(it, /Riduci in proporzione/);
  assert.ok(!/>demo</.test(en), 'the banner text of the server is not shown');
  assert.match(en, /<details class="fa-tbl">/);
  // a month that fits: no banner, the leftover is fine
  const fits = allocationModel({ ...part.ok, pool_cents: 90000, remainder_cents: 29500, unassigned_cents: 29500, over_cents: 0, banner: null });
  const h2 = allocationCardHtml(rc('en').h, fits, part);
  assert.ok(!/fa-banner-warn/.test(h2) && !/data-alloc="reduce"/.test(h2)); assert.match(h2, /still unassigned/);
  // another month: read only, no inputs
  const other = allocationCardHtml(rc('en').h, allocationModel({ ...part.ok, current: false, pool_cents: null, banner: null }), part);
  assert.ok(!/<input/.test(other)); assert.match(other, /Only the current month can be edited/);
  // a read that is off: the quiet line, no editor
  assert.match(allocationCardHtml(rc('en').h, null, { error: 'disabled' }), /not turned on for you/);
});

test('screen: with amounts hidden no figure reaches the text or a field', () => {
  const part = ok(demoGet('cashflow/allocation'));
  const html = allocationCardHtml(rc('en', true).h, allocationModel(part.ok), part);
  assert.ok(!/value="\d/.test(html), 'no field holds a real amount');
  assert.match(html, /disabled/);                                    // the suggestion would reveal numbers
  const text = html.replace(/<[^>]+>/g, ' ');
  assert.ok(!/\d[\d.,]*\s?€|€\s?\d/.test(text));
});

test('the card is the one editor: «Questo mese» shows it when the read answers and the old split card when it does not', async () => {
  const data = await flows.load(lc(mk()));
  assert.ok(data.alloc.ok && data.report.ok);
  const html = flows.render({ tab: 'month', ...data }, rc('en'));
  assert.match(html, /id="fa-cash-alloc"/); assert.ok(!/id="fa-cash-split"/.test(html)); assert.match(html, /id="fa-cash-report"/);
  const off = flows.render({ tab: 'month', ...data, alloc: { error: 'disabled' }, report: { error: 'disabled' } }, rc('en'));
  assert.match(off, /id="fa-cash-split"/); assert.ok(!/id="fa-cash-alloc"/.test(off)); assert.ok(!/id="fa-cash-report"/.test(off));
  const missing = await flows.load(lc({ get: async (name, p) => { if (name === 'cashflow/allocation' || name === 'cashflow/report') throw Object.assign(new Error('x'), { kind: 'not_found', status: 404 }); return clone(demoGet(name, p)); } }));
  assert.match(flows.render({ tab: 'month', ...missing }, rc('it')), /id="fa-cash-split"/);
});

test('writes: save sends only the changed targets, prepare then write with the revision; the banner is gone afterwards', async () => {
  cfResetAllocation();
  const calls = [];
  const client = mk(calls);
  const data = await flows.load(lc(client));
  const form = fakeForm({ 't-food': '170', 't-eat': '225', 't-move': '40', 't-gift': '50', 't-fun': '60', 't-care': '30', 't-rest': '20' });
  const el = fakeEl(form);
  let reloaded = null;
  wireAlloc(el, data, { ...lc(client), h: makeApp('en') }, { reload: async msg => { reloaded = msg; Object.assign(data, await flows.load(lc(client))); }, say() {} });
  calls.length = 0;
  await form.on.submit({ preventDefault() {} });
  const posts = calls.filter(c => c[0] === 'post');
  assert.deepEqual(posts.map(p => p[1]), ['plan/prepare', 'plan/write']);
  assert.equal(posts[0][2].operation, 'allocation_set');
  assert.deepEqual(posts[0][2].args, { targets: [{ id: 'food', target_cents: 17000 }] });
  assert.equal(posts[1][2].args.rev, 'demo-rev'); assert.ok(!('month' in posts[1][2].args));
  assert.deepEqual(reloaded, { kind: 'ok', key: 'finance.cash.msg.done' });
  assert.equal(allocationModel(data.alloc.ok).over, 0, '170 instead of 180 closes the 5.00 gap');
  assert.ok(!/fa-banner-warn/.test(allocationCardHtml(makeApp('en'), allocationModel(data.alloc.ok), data.alloc)), 'the banner is gone');
});

test('writes: nothing is written for an invalid or an unchanged form; the suggestion only fills the fields', async () => {
  cfResetAllocation();
  const calls = [];
  const client = mk(calls);
  const data = await flows.load(lc(client));
  const form = fakeForm({ 't-food': 'abc', 't-eat': '225', 't-move': '40', 't-gift': '50', 't-fun': '60', 't-care': '30', 't-rest': '20' });
  const el = fakeEl(form);
  wireAlloc(el, data, { ...lc(client), h: makeApp('en') }, { reload: async () => { throw new Error('no write expected'); }, say() {} });
  calls.length = 0;
  await form.on.submit({ preventDefault() {} });
  assert.match(el.texts['#fa-alloc-live'].textContent, /not valid/);
  form.inputs['t-food'].value = '180';
  await form.on.submit({ preventDefault() {} });
  assert.match(el.texts['#fa-alloc-live'].textContent, /no target changed/);
  el.buttons.find(b => b.dataset.alloc === 'suggest').handlers[0]();
  assert.notEqual(form.inputs['t-food'].value, '180');
  el.buttons.find(b => b.dataset.alloc === 'hand').handlers[0]();
  assert.equal(form.inputs['t-food'].focused, true);
  assert.equal(calls.filter(c => c[0] === 'post').length, 0, 'no write without a click on save or reduce');
});

test('writes: reduce in proportion calls allocation_reduce with no arguments and the targets fit afterwards; a stale answer is worded', async () => {
  cfResetAllocation();
  const calls = [];
  const client = mk(calls);
  const data = await flows.load(lc(client));
  const form = fakeForm({ 't-food': '180' });
  const el = fakeEl(form);
  let msg = null;
  wireAlloc(el, data, { ...lc(client), h: makeApp('en') }, { reload: async m => { msg = m; Object.assign(data, await flows.load(lc(client))); }, say() {} });
  calls.length = 0;
  await el.buttons.find(b => b.dataset.alloc === 'reduce').handlers[0]();
  const posts = calls.filter(c => c[0] === 'post');
  assert.deepEqual(posts.map(p => [p[1], p[2].operation]), [['plan/prepare', 'allocation_reduce'], ['plan/write', 'allocation_reduce']]);
  assert.deepEqual(posts[0][2].args, {});
  assert.deepEqual(msg, { kind: 'ok', key: 'finance.cash.msg.done' });
  const after = allocationModel(data.alloc.ok);
  assert.equal(after.over, 0); assert.ok(after.allocated <= after.pool);
  // a write the service refuses because the data moved is worded, never swallowed
  cfResetAllocation();
  const stale = { ...client, post: async () => { throw Object.assign(new Error('x'), { status: 409 }); } };
  const d2 = await flows.load(lc(stale));
  let msg2 = null;
  const el2 = fakeEl(form);
  wireAlloc(el2, d2, { ...lc(stale), h: makeApp('en') }, { reload: async m => { msg2 = m; }, say() {} });
  await el2.buttons.find(b => b.dataset.alloc === 'reduce').handlers[0]();
  assert.deepEqual(msg2, { kind: 'error', key: 'finance.cash.msg.fail.stale' });
});

test('model: the report in cents; the best month is the server\'s, a partial month is flagged, a missing share stays null', () => {
  const r = reportModel(demoGet('cashflow/report', { months: 12 }));
  assert.equal(r.months.length, 12); assert.equal(r.best.month, '2026-05'); assert.equal(r.best.kept, 63000);
  assert.equal(r.months[0].full, false); assert.equal(r.months[11].current, true);
  assert.deepEqual(r.partial, ['2026-01', '2026-12']);
  assert.equal(r.months[11].setAside, 11400); assert.equal(r.months[3].setAside, null);
  assert.equal(r.donut.parts[0].id, '_uncategorised');
  assert.equal(r.donut.parts.reduce((a, p) => a + p.cents, 0), r.donut.total);
  assert.equal(reportModel(null), null); assert.equal(reportModel({}), null);
  const noIncome = reportModel({ months: [{ month: '2026-11', full: true, in_cents: 0, bills_cents: 0, spending_cents: 500, kept_cents: -500, recurring_share_bp: null, by_envelope: [] }], best_month: null, donut: { total_cents: 0, parts: [] } });
  assert.equal(noIncome.months[0].shareBp, null); assert.equal(noIncome.best, null); assert.equal(noIncome.hasData, true);
  assert.equal(reportModel({ months: [], donut: { parts: [] } }).hasData, false);
});

test('screen: the report names the best month, flags the partial ones, keeps the set-aside out of «kept», and has the tables', () => {
  const part = ok(demoGet('cashflow/report', { months: 12 }));
  const rep = reportModel(part.ok);
  const en = reportCardHtml(rc('en').h, rep, part, rc('en'), 12), it = reportCardHtml(rc('it').h, rep, part, rc('it'), 12);
  assert.match(en, /id="fa-cash-report"/); assert.match(en, /Monthly report/); assert.match(it, /Resoconto mensile/);
  assert.match(en, /Best month<\/span> <b>May 26<\/b>|Best month<\/span> <b>[^<]*May[^<]*<\/b>/); assert.match(it, /Mese migliore/);
  assert.match(en, /\(partial\)/); assert.match(en, /\(in progress\)/); assert.match(it, /\(parziale\)/);
  assert.match(en, /<details class="fa-tbl">/); assert.match(en, /data-report-months="24"/); assert.match(en, /aria-pressed="true"[^>]*>12 months|data-report-months="12" aria-pressed="true"/);
  assert.match(en, /not counted in what you kept/); assert.match(en, /Uncategorised/); assert.match(en, /Where the money went, as a table/);
  assert.match(reportCardHtml(rc('en').h, reportModel({ ...part.ok, best_month: null }), part, rc('en'), 12), /No best month yet/);
  assert.match(reportCardHtml(rc('en').h, reportModel({ months: [], donut: { parts: [] } }), { ok: {} }, rc('en'), 12), /no movements|There are no movements/);
  assert.match(reportCardHtml(rc('en').h, null, { error: 'error' }, rc('en'), 12), /fa-missing/);
  const hidden = reportCardHtml(rc('en', true).h, rep, part, rc('en', true), 12).replace(/<[^>]+>/g, ' ');
  assert.ok(!/\d[\d.,]*\s?€|€\s?\d/.test(hidden), 'hidden amounts reach neither the text, the table nor the legend');
});

test('screen: the report chart axis is in currency units, not in cents', () => {
  const part = { ok: { as_of: '2026-12-20', months: [{ month: '2026-11', full: true, current: false, in_cents: 25000000, bills_cents: 6000000, spending_cents: 9000000, kept_cents: 10000000, recurring_share_bp: 2400, set_aside_cents: null, by_envelope: [] }],
    best_month: { month: '2026-11', kept_cents: 10000000 }, donut: { total_cents: 15000000, parts: [] } } };
  const html = reportCardHtml(rc('en').h, reportModel(part.ok), part, rc('en'), 12);
  const svg = html.slice(html.indexOf('<svg'), html.indexOf('</svg>'));
  const ticks = [...svg.matchAll(/<text[^>]*>([^<]*)<\/text>/g)].map(x => x[1]).join(' ');
  assert.ok(ticks, 'the axis has labels');
  assert.ok(!/\d\s?(M|Mln|Mio)\b/.test(ticks), `250 000 is not millions: ${ticks}`);
});

test('the report window is a read of its own and the demo window changes the months', async () => {
  const calls = [];
  const data = await flows.load(lc(mk(calls)));
  assert.deepEqual(calls.find(c => c[1] === 'cashflow/report')[2], { months: 12 });
  assert.equal(reportModel(demoGet('cashflow/report', { months: 6 })).months.length, 6);
});

test('the free margin is the engine\'s spendable month: income minus the derived lines, so derived plus allocated never exceeds the income unless the banner says so', () => {
  const sp = spendableModel(demoGet('cashflow/spendable')).month;
  const al = allocationModel(demoGet('cashflow/allocation'));
  assert.equal(al.pool, sp.spendable);
  assert.equal(sp.spendable, sp.income - sp.lines.reduce((a, l) => a + l.cents, 0));
  const total = sp.lines.reduce((a, l) => a + l.cents, 0) + al.allocated;
  assert.equal(total > sp.income, al.over > 0);          // over the income exactly when the banner is raised
});
