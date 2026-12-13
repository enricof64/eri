// SPDX-License-Identifier: AGPL-3.0-only
// ERI Finance web, the Budget screens (SPEC §903) on the demo data, in English and Italian.
import test from 'node:test';
import assert from 'node:assert/strict';
import { makeH } from './_finance-h.mjs';
import { demoGet } from '../js/finance/demo.js';
import { renderBudget } from '../js/finance/screens.js';

const h = makeH('en');
const st = (o = {}) => ({ view: 'budget', bd: 'overview', month: '2026-12', cat: '', ...o });
const clean = (s, what) => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), `${what}: bad token in ${s.match(/.{0,40}(NaN|undefined|\[object|>null<|Infinity).{0,40}/)?.[0]}`);
const data = (month = '2026-12') => ({ budget: demoGet('budget', { month }), cashflow: demoGet('cashflow', {}), sankey: demoGet('sankey', { dal: `${month}-01`, al: `${month}-28` }), recurring: demoGet('recurring', {}) });

test('the four views are there, the chosen one is pressed, the month bar names the month', () => {
  for (const bd of ['overview', 'categories', 'flows', 'recurring']) {
    const html = renderBudget(data(), st({ bd }), h);
    clean(html, bd);
    assert.match(html, new RegExp(`data-fx-bd="${bd}" aria-pressed="true"`));
    for (const other of ['overview', 'categories', 'flows', 'recurring']) assert.match(html, new RegExp(`data-fx-bd="${other}"`));
  }
  const o = renderBudget(data(), st(), h);
  assert.match(o, /<h2>December 2026<\/h2>/); assert.match(o, /data-fx-month="prev"/);
  assert.ok(!renderBudget(data(), st({ bd: 'recurring' }), h).includes('data-fx-month'), 'recurring is not about a month');
});

test('the month bar cannot go past the provider’s date', () => {
  const d = data('2026-12');
  assert.match(renderBudget(d, st(), h), /data-fx-month="next" aria-label="Next month" disabled aria-disabled="true"/);
  const past = data('2026-09');
  assert.ok(!/data-fx-month="next"[^>]*disabled/.test(renderBudget(past, st({ month: '2026-09' }), h)));
});

test('Overview: income, expenses and the saving with its share, the six-month bars with a data table, the basis', () => {
  const html = renderBudget(data(), st(), h);
  assert.match(html, /Income<\/p><p class="fx-score fx-num fx-up">€3,950/); assert.match(html, /Expenses<\/p><p class="fx-score fx-num">€1,843/);
  assert.match(html, /▲ \+€2,107/); assert.match(html, /\(53% of income\)/);
  assert.match(html, /Recurring payments this month: €657</);
  assert.match(html, /<svg class="fx-chart"[^>]*role="img"[^>]*aria-label="Income and expenses by month"/);
  assert.equal((html.match(/<rect /g) || []).length, 12);
  assert.match(html, /<table class="fx-sr">[^]*December 2026/);
  assert.match(html, /Monthly average: income €3,558, expenses €1,916/);
  assert.match(html, /<b>Leaves out:<\/b> transfers between your own accounts, investments are not expenses/);
});

test('Overview: a month that lost money says so with a sign and a down arrow, not just a colour', () => {
  const d = data(); d.budget.money_out = 5000; d.budget.savings = -1050; d.budget.savings_ratio = -0.2658;
  const html = renderBudget(d, st(), h);
  assert.match(html, /▼ -€1,050/); assert.match(html, /\(-27% of income\)/);
});

test('Overview: envelopes are «not available with this provider» when the provider has none, never an empty box', () => {
  const html = renderBudget(data(), st(), h);
  assert.match(html, /Envelopes<\/h2><\/div><p class="fx-hint" role="note"><span class="fx-hint-t">Envelopes<\/span> Not available with this provider/);
  const d = data(); d.budget.envelopes = [{ name: 'Groceries' }];
  assert.match(renderBudget(d, st(), h), /Groceries/);
});

test('Categories: the donut, a legend that is a list of buttons, the share and the amount, a trend row per category', () => {
  const html = renderBudget(data(), st({ bd: 'categories' }), h);
  clean(html, 'categories');
  assert.match(html, /class="fx-donut"[^>]*aria-label="Expenses by category"/);
  assert.match(html, /data-fx-cat="Casa" aria-pressed="false"/);
  assert.match(html, /Casa<\/span><span class="fx-num">\d+% · €\d/);
  assert.match(html, /Trend by category/); assert.match(html, /class="fx-spark"/);
  assert.match(html, /red and going down in green/);
  assert.ok(!html.includes('Loading the movements'));
});

test('Categories: spending up is the bad direction (red) and spending down the good one (green), always with an arrow and a sign', () => {
  const d = data();
  d.budget.categories = [{ category: 'Up', amount: 120, ratio: 0.5, previous: 100, change_ratio: 0.2, trend: [100, 120] }, { category: 'Down', amount: 80, ratio: 0.5, previous: 100, change_ratio: -0.2, trend: [100, 80] }, { category: 'New', amount: 5, ratio: 0, previous: 0, change_ratio: null, trend: [0, 5] }];
  const html = renderBudget(d, st({ bd: 'categories' }), h);
  assert.match(html, /fx-num fx-dn">▲ \+20%/); assert.match(html, /fx-num fx-up">▼ -20%/);
  assert.match(html, /<span class="fx-muted">—<\/span>/);                // no previous month: the dash, not 0 %
});

test('Categories: a chosen category opens its movements; loading, empty and loaded are three different states', () => {
  const d = data();
  assert.match(renderBudget({ ...d, drill: null }, st({ bd: 'categories', cat: 'Casa' }), h), /Loading the movements/);
  assert.match(renderBudget({ ...d, drill: [] }, st({ bd: 'categories', cat: 'Casa' }), h), /No movements found in your bank accounts for this category/);
  const drill = [{ id: 't', date: '2026-12-09', amount: -112, description: 'Gas <b>', category: 'Casa', account_name: 'Conto corrente 1', type: 'expense', account_id: 'c1' }];
  const html = renderBudget({ ...d, drill }, st({ bd: 'categories', cat: 'Casa' }), h);
  assert.match(html, /<h2>Casa<\/h2>/); assert.match(html, /data-fx-cat="Casa" aria-pressed="true"/);
  assert.match(html, /Gas &lt;b&gt;/); assert.ok(!html.includes('Gas <b>'));
  assert.match(html, /-€112\.00/); assert.match(html, /Show all categories/);
});

test('Categories: no expenses in the month is said', () => {
  const d = data(); d.budget.categories = [];
  assert.match(renderBudget(d, st({ bd: 'categories' }), h), /No expenses in this month/);
});

test('Flows: the Sankey, structural ids localised, the server’s own «other» bucket localised, a table of every flow, the note', () => {
  const html = renderBudget(data(), st({ bd: 'flows' }), h);
  clean(html, 'flows');
  assert.match(html, /<svg class="fx-chart"[^>]*role="img"[^>]*aria-label="Flow from income to expenses, investments and savings"/);
  assert.match(html, /Savings €1\.9K/); assert.match(html, /Spesa €545</); assert.match(html, /Invested €250/); assert.match(html, /Stipendio €3\.2K/);
  assert.match(html, /Stipendio → All income/); assert.match(html, /All income → Casa/); assert.match(html, /All income → Savings/);
  assert.ok(!/>hub</.test(html));
  assert.match(html, /Each band is proportional to its amount/);
  const d = data(); d.sankey.nodes.push({ id: 'out:other_expenses', label: 'Other', kind: 'expense' }); d.sankey.links.push({ source: 'hub', target: 'out:other_expenses', value: 50 });
  assert.match(renderBudget(d, st({ bd: 'flows' }), h), /Other expenses €50/);
});

test('Flows: a month that spent more than it earned shows the deficit node and says what it is', () => {
  const d = data(); d.sankey.nodes.push({ id: 'deficit', label: 'deficit', kind: 'deficit' }); d.sankey.links.push({ source: 'deficit', target: 'hub', value: 300 });
  const html = renderBudget(d, st({ bd: 'flows' }), h);
  assert.match(html, /Deficit €300/); assert.match(html, /spent more than it earned/);
  d.sankey = { ...d.sankey, nodes: [], links: [] };
  assert.match(renderBudget(d, st({ bd: 'flows' }), h), /No flows to show in this month/);
});

test('Recurring: sorted by the yearly cost, the cadence localised, the next charge, the yearly total, the honest note', () => {
  const html = renderBudget(data(), st({ bd: 'recurring' }), h);
  clean(html, 'recurring');
  assert.match(html, /Subscriptions and recurring payments/); assert.match(html, /€7,\d{3} a year/);
  const order = [...html.matchAll(/<span>([A-Za-z ]+)<\/span><span class="fx-muted">/g)].map(m => m[1]);
  assert.equal(order[0], 'Affitto o rata casa');                       // 610 x 12 is the biggest
  assert.match(html, /Trasporti · yearly · next Mar 15/); assert.match(html, /Abbonamenti · monthly · next Jan 3/);
  assert.match(html, /Found in the movements that repeat/);
  const d = data(); d.recurring.items = []; assert.match(renderBudget(d, st({ bd: 'recurring' }), h), /No recurring payments found/);
  d.recurring.items = [{ merchant: 'X', category: '', cadence: 'every full moon', amount: 1, fixed: false, yearly: 12, count: 2, last: '2026-01-01', next: null, active: true, joint: false }];
  assert.match(renderBudget(d, st({ bd: 'recurring' }), h), /every full moon/);       // an unknown cadence is shown as it came
});

test('names that come from the person’s data are escaped in every Budget view', () => {
  const d = data();
  d.budget.categories[0].category = '<img src=x onerror=1>';
  d.recurring.items[0].merchant = '"><script>1</script>';
  d.sankey.nodes.find(n => n.kind === 'income').label = '<i>x</i>';
  const html = ['categories', 'flows', 'recurring'].map(bd => renderBudget(d, st({ bd }), h)).join('');
  assert.ok(!html.includes('<img src=x') && !html.includes('<script>') && !html.includes('<i>x</i>'));
});

test('Italian renders every Budget view without a missing key, with the month and the numbers in Italian', () => {
  const hi = makeH('it');
  const html = ['overview', 'categories', 'flows', 'recurring'].map(bd => renderBudget({ ...data(), drill: [] }, st({ bd, cat: bd === 'categories' ? 'Casa' : '' }), hi)).join('');
  clean(html, 'it');
  assert.match(html, /dicembre 2026/); assert.match(html, /Entrate/); assert.match(html, /Tendenza per categoria/); assert.match(html, /mensile/); assert.match(html, /Disavanzo|Risparmio/);
});
