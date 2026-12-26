// SPDX-License-Identifier: MPL-2.0
import test from 'node:test';
import assert from 'node:assert/strict';
import { demoGet } from '../js/finance/demo.js';
import { viewPath } from '../js/finance/contract.js';
import { flows } from '../js/finance-app/view-budget.js';
import { views } from '../js/finance-app/views.js';
import { parseRoute, routeHref, navFor } from '../js/finance-app/router.js';
import { shellHtml } from '../js/finance-app/shell.js';
import { spendableModel, monthBar, envelopeSplit, regularityModel, occurrencesModel, occurrenceActions, addDays } from '../js/finance-app/cash-model.js';
import { planWrite, settingWrite, writeFailure } from '../js/finance-app/cash-write.js';
import { makeApp } from './_finance-app-h.mjs';

const clone = x => JSON.parse(JSON.stringify(x));
const client = (over = {}) => ({ get: async (name, params) => { if (over[name]) return over[name](params); return clone(demoGet(name, params)); } });
const rej = (kind, status = 404) => async () => { throw Object.assign(new Error(kind), { kind, status }); };
const prefs = (p = {}) => ({ hidden: false, person: 'me', range: '1Y', ...p });
const ctxFor = (lang, p, extra = {}) => ({ h: makeApp(lang, { hidden: !!(p && p.hidden) }), width: 1000, ...extra });
const loadCtx = (over, extra = {}) => ({ client: client(over), prefs: prefs(), route: { name: 'flows', id: 'month' }, caps: { cashflow: true }, signal: undefined, ...extra });

test('router: the zone has two tab ids, anything else is the default tab', () => {
  assert.deepEqual(parseRoute('#/flows/cash'), { name: 'flows', id: 'cash' });
  assert.deepEqual(parseRoute('#/flows/month'), { name: 'flows', id: 'month' });
  assert.deepEqual(parseRoute('#/flows/<x>'), { name: 'flows', id: '' });
  assert.deepEqual(parseRoute('#/flows'), { name: 'flows', id: '' });
  assert.equal(routeHref('flows', 'cash'), '#/flows/cash');
  assert.equal(navFor({ name: 'flows' }), 'flows');
});

test('the web menu says «Budget e cassa» and the phone tab bar says «Budget» (decision 2026-12-23)', () => {
  const it = makeApp('it'), en = makeApp('en');
  const html = shellHtml(it, { name: 'overview', id: '' }, prefs(), {});
  const side = html.split('class="fa-tabbar"')[0], bar = html.split('class="fa-tabbar"')[1];
  assert.match(side, /fa-nav-link[^>]*>.*?<span>Budget e cassa<\/span>/s);
  assert.match(bar, /<span>Budget<\/span>/);
  assert.ok(!/Flussi e budget|Flussi<\/span>/.test(html));
  assert.match(shellHtml(en, { name: 'overview', id: '' }, prefs(), {}), /<span>Budget and cash<\/span>/);
});

test('contract: the nine cash-flow reads and the setting are known paths; the forecast takes only days', () => {
  for (const p of ['status', 'spendable', 'reserves', 'recurring', 'occurrences', 'roles', 'transfers', 'period']) assert.equal(viewPath('cashflow/' + p, { x: 1 }), '/v1/finance/view/cashflow/' + p);
  assert.equal(viewPath('cashflow/forecast', { days: 60, evil: 'x' }), '/v1/finance/view/cashflow/forecast?days=60');
  assert.equal(viewPath('native/plan/setting'), '/v1/finance/view/native/plan/setting');
  assert.throws(() => viewPath('cashflow/write'));
});

test('model: the spendable answer in cents becomes two figures; zero terms are not listed; a missing cash figure stays null', () => {
  const m = spendableModel(demoGet('cashflow/spendable'));
  assert.equal(m.month.spendable, 60000);
  assert.equal(m.month.income, 240000);
  assert.deepEqual(m.month.lines.map(l => l.key), ['fixed_recurring', 'household_contribution', 'reserve_set_aside', 'goals', 'debt_minimums']);
  assert.equal(m.balance, 164000);
  assert.ok(m.taken.every(t => t.cents > 0) && m.taken.map(t => t.key).join('') === 'RSGD');
  assert.equal(m.until.allowance, Math.floor(m.until.safe / 16));
  const bare = spendableModel({ terms: {}, until_payday: null, month: null });
  assert.equal(bare.until, null); assert.equal(bare.month, null); assert.equal(bare.balance, null); assert.deepEqual(bare.taken, []);
  assert.equal(spendableModel(null), null);
});

test('model: the bar is the picture of the lines: shares of the income, spendable last, no negative or empty segment', () => {
  const segs = monthBar(spendableModel(demoGet('cashflow/spendable')).month);
  assert.equal(segs[segs.length - 1].key, 'spendable');
  assert.ok(segs.every(s => s.cents > 0 && s.share > 0 && s.share <= 1));
  assert.ok(Math.abs(segs.reduce((a, s) => a + s.share, 0) - 1) < 1e-9);
  assert.deepEqual(monthBar({ spendable: null, lines: [], income: 0 }), []);
  const over = monthBar({ spendable: -5000, income: 100000, lines: [{ key: 'goals', cents: 90000 }, { key: 'debt_minimums', cents: 15000 }] });
  assert.ok(!over.some(s => s.key === 'spendable'));
});

test('model: the envelope split compares the flexible limits with the spendable amount; over is a word, not only a colour', () => {
  const m = spendableModel(demoGet('cashflow/spendable'));
  const s = envelopeSplit(demoGet('envelopes'), m.month);
  assert.equal(s.assigned, 60500); assert.equal(s.pool, 60000); assert.equal(s.remainder, -500); assert.equal(s.over, true);
  assert.equal(s.rows[0].target, 18000); assert.ok(s.rows[0].ratio > 0 && s.rows[0].ratio < 1);
  assert.equal(envelopeSplit(null, m.month), null);
  const noBlock = envelopeSplit({ month: '2026-12', envelopes: [{ name: 'A', kind: 'flexible', target: 100, spent: 10, available: 90 }, { name: 'B', kind: 'fixed', target: 50, spent: 50, available: 0 }] }, m.month);
  assert.equal(noBlock.assigned, 10000); assert.equal(noBlock.rows[1].kind, 'fixed');
});

test('model: regularity groups the items by class with the evidence, names come from the other reads', () => {
  const r = regularityModel(demoGet('cashflow/recurring'), demoGet('cashflow/occurrences'));
  assert.equal(r.total, 6);
  assert.deepEqual(r.counts, { regular: 2, drifting: 2, irregular_timing: 1, at_risk: 1, new: 0, stopped: 0 });
  assert.equal(r.items.find(i => i.sid === 's-ins').label, 'Home insurance');
  assert.equal(r.items.find(i => i.sid === 's-power').driftBp, 620);
  assert.equal(regularityModel({}, null), null);
  assert.equal(regularityModel({ regularity: [{ sid: 's1', class: 'regular', label: 'Streambox' }, { sid: 's2', class: 'regular' }] }, null).items.map(i => i.label).join('|'), 'Streambox|');   // the server names its own profiles
});

test('model: occurrences are cents, soonest first, with the actions each state allows; late and waiting ones are always shown', () => {
  const o = occurrencesModel(demoGet('cashflow/occurrences'), { days: 20 });
  assert.ok(o.rows.every((r, i) => i === 0 || o.rows[i - 1].due <= r.due));
  assert.ok(o.rows.some(r => r.state === 'late' && r.due < o.asOf), 'the late one is kept although it is in the past');
  assert.ok(!o.rows.some(r => r.sid === 's-rent'), 'beyond 20 days, not shown');
  const power = o.rows.find(r => r.sid === 's-power');
  assert.equal(power.expected, 15000); assert.equal(power.low, 13800); assert.deepEqual(power.actions, ['mark_paid', 'skip']);
  assert.deepEqual(o.rows.find(r => r.state === 'suggested').actions, ['confirm', 'reject']);
  assert.deepEqual(occurrenceActions({ state: 'suggested' }), []);
  assert.deepEqual(occurrenceActions({ state: 'manual_paid' }), ['undo']);
  assert.deepEqual(occurrenceActions({ state: 'paid' }), []);
  assert.equal(addDays('2026-12-30', 3), '2027-01-02');
});

test('the Questo mese tab renders the four cards from the demo data, in both languages, with the table alternative', async () => {
  const data = await flows.load(loadCtx());
  for (const lang of ['en', 'it']) {
    const html = flows.render(data, ctxFor(lang));
    for (const id of ['fa-cash-month', 'fa-cash-until', 'fa-cash-alloc', 'fa-cash-reg'] /* CF8: the Allocation editor takes the split card's place while its read answers */) assert.match(html, new RegExp(`id="${id}"`), `${lang} ${id}`);
    assert.match(html, /aria-current="page"[^>]*>(This month|Questo mese)</);
    assert.match(html, /href="#\/flows\/cash"/); assert.match(html, /href="#\/legacy"[^>]*>(Flows|Flussi)</);
    assert.match(html, /<details class="fa-tbl">/);
    assert.ok(!/undefined|NaN|\[object/.test(html), lang);
  }
  const en = flows.render(data, ctxFor('en'));
  assert.match(en, /600/); assert.match(en, /Spendable this month/); assert.match(en, /Available until payday/);
  assert.match(en, /over the spendable amount/);            // the demo split is 5 over: said in words
});

test('hidden amounts: no figure is in the markup, only the mask and a plain phrase', async () => {
  const data = await flows.load(loadCtx());
  const html = flows.render(data, ctxFor('en', { hidden: true }));
  assert.ok(!/\b600\b|1,640|1640|164,000/.test(html.replace(/<[^>]+>/g, ' ')), 'no amount in the text');
  assert.match(html, /••••/); assert.match(html, /amount hidden/);
});

test('a part that fails says so in place; the rest of the tab stays', async () => {
  const data = await flows.load(loadCtx({ envelopes: rej('disabled'), 'cashflow/allocation': rej('disabled'), 'cashflow/recurring': rej('provider', 502) }));
  const html = flows.render(data, ctxFor('en'));
  assert.match(html, /id="fa-cash-month"/);
  assert.match(html, /This part is not turned on for you yet\./);
  assert.match(html, /This part could not be loaded\./);
});

test('feature off and family person: a quiet explanation with a way out, never an empty chart', async () => {
  const off = await flows.load(loadCtx({}, { caps: {} }));
  assert.equal(off.off, true);
  assert.match(flows.render(off, ctxFor('en')), /not turned on here/);
  const allOff = await flows.load(loadCtx({ 'cashflow/spendable': rej('disabled'), 'cashflow/recurring': rej('disabled'), 'cashflow/occurrences': rej('disabled') }));
  assert.equal(allOff.off, true);
  const fam = await flows.load(loadCtx({}, { prefs: prefs({ person: 'family' }) }));
  assert.match(flows.render(fam, ctxFor('it')), /personale/);
  assert.equal(views.flows, flows);
});

test('writes: prepare then write with the frozen revision; failures are stable words', async () => {
  const calls = [];
  const c = { post: async (n, b) => { calls.push([n, b]); return n === 'plan/prepare' ? { rev: 'r9' } : { ok: true }; } };
  assert.deepEqual(await planWrite(c, 'occurrence_set', { sid: 'x', due: '2027-01-01', action: 'skip' }), { ok: true });
  assert.deepEqual(calls.map(x => x[0]), ['plan/prepare', 'plan/write']);
  assert.equal(calls[1][1].args.rev, 'r9');
  assert.deepEqual(await planWrite(c, 'wipe_everything', {}), { ok: false, failure: 'invalid' });
  assert.equal(calls.length, 2, 'an unknown operation sends nothing');
  const bad = status => ({ post: async () => { throw Object.assign(new Error('x'), { status }); }, put: async () => { throw Object.assign(new Error('x'), { status }); } });
  assert.equal((await planWrite(bad(403), 'role_set', {})).failure, 'cards');
  assert.equal((await planWrite(bad(409), 'role_set', {})).failure, 'stale');
  assert.equal((await planWrite(bad(422), 'role_set', {})).failure, 'invalid');
  assert.equal((await planWrite(bad(404), 'role_set', {})).failure, 'off');
  assert.equal((await settingWrite(bad(500), { notify_trend: true })).failure, 'error');
  assert.equal(writeFailure({ code: 'finance.invalid' }), 'invalid');
  await assert.rejects(planWrite({ post: async () => { throw Object.assign(new Error('a'), { name: 'AbortError' }); } }, 'role_set', {}), /a/);
});
