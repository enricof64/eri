// SPDX-License-Identifier: MPL-2.0
// ERI Finance web, the plan layer (SPEC 943, slice B6): limits, month charts, transfers, subscriptions, affordability. Invented data only.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { makeH } from './_finance-h.mjs';
import { demoGet } from '../js/finance/demo.js';
import { renderBudget, renderShell } from '../js/finance/screens.js';
import { viewPath } from '../js/finance/contract.js';
import { renderRollover, dayMovements, renderLimits, renderHeatmap, renderWaterfall, renderTransfers, renderSubscriptions, renderAfford, planViews, waterfallSteps, affordSteps } from '../js/finance/plan-screens.js';
import { stackBar, paceBar, elapsedShare, heatLevel, stepChart } from '../js/finance/plan-charts.js';
import * as F from './_finance-plan-fixtures.mjs';

const h = makeH('en'), hi = makeH('it');
const CAPS = { envelopes: true, daily_spend: true, transfer_links: true, subscriptions: true, affordability: true };
const st = (o = {}) => ({ view: 'budget', bd: 'limits', month: '2026-12', cat: '', caps: CAPS, ...o });
const clean = (s, what) => assert.ok(!/NaN|undefined|\[object|>null<|Infinity/.test(s), `${what}: bad token in ${s.match(/.{0,40}(NaN|undefined|\[object|>null<|Infinity).{0,40}/)?.[0]}`);
const sha = s => createHash('sha256').update(s).digest('hex').slice(0, 16);

/* ── flag off: today's screens, byte for byte ───────────────────────────────────────────────────── */

// The hashes were taken from the screens BEFORE slice B6 touched them (the base commit's screens.js, the same demo data, the same state).
// Money, percentages and days go through a plain formatter so the hash cannot move with the Node/ICU version, the locale data or the time zone:
// what is pinned is the MARKUP the Budget draws, which is what B6 could have changed.
const BASELINE = {
  en: { overview: 'ce008a9e32fce3af', categories: '12eeb2b9d9ec1ec3', flows: 'b5c8a9b35ae294c8', recurring: '7d9aac7fe02988b4', shell: 'f8a3d5e494bb3adb' },
  it: { overview: 'ddc10a11c0a1db4f', categories: 'b2e9c04708055c38', flows: '490950dbb0a3f544', recurring: 'b0229fd18d42ed04', shell: 'f5015e3a9a68d018' },
};
const plain = hh => ({ ...hh,
  money: (v, o = {}) => (o.signed && v > 0 ? '+' : '') + (o.compact ? Math.round(v) : Number(v).toFixed(o.decimals ?? 0)) + ' EUR',
  pct: (r, o = {}) => (o.signed !== false && r > 0 ? '+' : '') + (r * 100).toFixed(o.digits ?? 2) + '%',
  day: (iso, style) => String(iso) + ':' + style });
test('flag off (no plan capability, or all false): the Budget and its shell are byte-identical to before B6', () => {
  const d = { budget: demoGet('budget', { month: '2026-12' }), cashflow: demoGet('cashflow', {}), sankey: demoGet('sankey', { dal: '2026-12-01', al: '2026-12-28' }), recurring: demoGet('recurring', {}) };
  for (const [lang, want] of Object.entries(BASELINE)) {
    const hh = plain(makeH(lang));
    for (const caps of [undefined, {}, { envelopes: false, daily_spend: false, transfer_links: false, subscriptions: false, affordability: false }]) {
      for (const bd of ['overview', 'categories', 'flows', 'recurring']) assert.equal(sha(renderBudget(d, { view: 'budget', bd, month: '2026-12', cat: '', caps }, hh)), want[bd], `${lang} ${bd}`);
      assert.equal(sha(renderShell({ view: 'budget', caps: caps || {} }, d.budget, hh)), want.shell);
    }
    assert.ok(!/data-fx-bd="(limits|month|transfers|subscriptions|afford)"/.test(renderBudget(d, { view: 'budget', bd: 'limits', month: '2026-12', cat: '', caps: {} }, hh)), 'a stale view name falls back to the overview');
  }
});

test('each plan view appears only with its own capability', () => {
  assert.deepEqual(planViews({}), []);
  assert.deepEqual(planViews({ envelopes: true }), ['limits']);
  assert.deepEqual(planViews(CAPS), ['limits', 'month', 'transfers', 'subscriptions', 'afford']);
  const only = renderBudget({ budget: F.budget, plan: {} }, st({ caps: { subscriptions: true }, bd: 'overview' }), h);
  assert.match(only, /data-fx-bd="subscriptions"/); assert.ok(!/data-fx-bd="limits"|data-fx-bd="transfers"/.test(only));
});

test('the contract lets the plan reads through with their keys, and nothing else', () => {
  assert.equal(viewPath('envelopes', { month: '2026-12', x: 1 }), '/v1/finance/view/envelopes?month=2026-12');
  assert.equal(viewPath('daily-spend', { month: '2026-12' }), '/v1/finance/view/daily-spend?month=2026-12');
  assert.equal(viewPath('waterfall', { month: '2026-12' }), '/v1/finance/view/waterfall?month=2026-12');
  assert.equal(viewPath('affordability', { amount: '50.00', date: '', evil: 'x' }), '/v1/finance/view/affordability?amount=50.00');
  assert.equal(viewPath('transfers'), '/v1/finance/view/transfers');
  assert.equal(viewPath('plan/write'), '/v1/finance/view/plan/write');
  assert.equal(viewPath('daily-spend/day', { day: '2026-12-03', x: 1 }), '/v1/finance/view/daily-spend/day?day=2026-12-03');
  assert.equal(viewPath('plan/setting'), '/v1/finance/view/plan/setting');
  assert.throws(() => viewPath('plan/other'));
});

/* ── charts, pure ───────────────────────────────────────────────────────────────────────────────── */

test('elapsedShare: past month 1, future 0, this month from the server date', () => {
  assert.equal(elapsedShare('2026-11', '2026-12-15'), 1); assert.equal(elapsedShare('2027-01', '2026-12-15'), 0);
  assert.ok(Math.abs(elapsedShare('2026-12', '2026-12-15') - 15 / 31) < 1e-9);
  assert.equal(elapsedShare('x', '2026-12-15'), null);
});

test('paceBar: a limit, its tick, the pace marker; an overspent bar is hatched; no limit and no spending draws nothing', () => {
  const ok = paceBar({ target: 100, carried_in: 20, spent: 60 }, 0.5, { label: 'x', gid: 'a' });
  assert.match(ok, /role="img"/); assert.match(ok, /class="fx-tick"/); assert.match(ok, /class="fx-marker"/); assert.match(ok, /class="fx-carried"/); assert.ok(!/url\(#a\)/.test(ok));
  const over = paceBar({ target: 100, carried_in: 0, spent: 140 }, 0.2, { gid: 'b' });
  assert.match(over, /url\(#b\)/); clean(ok + over, 'bars');
  assert.equal(paceBar({ target: 0, carried_in: 0, spent: 0 }, 0.5), '');
  assert.equal(paceBar({}, null), '');
});

test('heatLevel: 0 only for nothing, 4 for the maximum, never NaN', () => {
  assert.equal(heatLevel(0, 100), 0); assert.equal(heatLevel(100, 100), 4); assert.equal(heatLevel(1, 100), 1); assert.equal(heatLevel(5, 0), 0); assert.equal(heatLevel(NaN, 5), 0);
});

test('stepChart: floating steps, a buffer line, nothing for no steps', () => {
  const s = stepChart([{ label: 'a', value: 10, kind: 'total' }, { label: 'b', value: -4, kind: 'delta' }, { label: 'c', value: 6, kind: 'total' }], { label: 'l', line: { value: 3, label: 'buf' }, valueText: x => String(x.value) });
  assert.equal((s.match(/<rect /g) || []).length, 3); assert.match(s, /class="fx-buffer"/); clean(s, 'steps');
  assert.equal(stepChart([]), '');
});

/* ── limits ─────────────────────────────────────────────────────────────────────────────────────── */

test('Limits: a bar per limit with a pace marker, left or over WITH an arrow, the table underneath, suggestions, escaped names', () => {
  const html = renderLimits(F.envelopes, F.budget, st(), h);
  clean(html, 'limits');
  assert.equal((html.match(/class="fx-chart fx-pace"/g) || []).length, 3);
  assert.match(html, /aria-label="Groceries: spent €230\.00 of €400\.00"/);
  assert.match(html, /▲ €220\.00 left/); assert.match(html, /▼ €40\.00 over/);
  assert.match(html, /▲ 55 points ahead of the calendar/); assert.match(html, /▼ 50 points behind the calendar/);
  assert.match(html, /<table class="fx-sr"><caption>Limits against spending/);
  assert.match(html, /<th scope="row">Eating out &lt;b&gt;<\/th>/); assert.ok(!html.includes('Eating out <b>'));
  assert.match(html, /data-fx-sugcat="Leisure" data-fx-sugtarget="120"/);
  assert.match(html, /Transfers between your own accounts that you linked are left out/);
});

test('Limits: loading, error with retry, and none are three different states', () => {
  const loading = renderLimits(undefined, F.budget, st(), h), err = renderLimits({ __error: 'timeout' }, F.budget, st(), h), none = renderLimits({ month: '2026-12', envelopes: [], suggested: [] }, F.budget, st(), h);
  assert.match(loading, /aria-busy="true"/); assert.match(err, /role="alert"/); assert.match(err, /data-fx-retry/);
  assert.match(none, /No limits yet/); assert.ok(!/aria-busy|role="alert"/.test(none));
});

/* ── month: heatmap and waterfall ───────────────────────────────────────────────────────────────── */

test('Heatmap: a button per day with its own label, a legend with ranges, a hint, the table, linked transfers noted', () => {
  const html = renderHeatmap(F.daily, st({ bd: 'month' }), h);
  clean(html, 'heatmap');
  assert.equal((html.match(/class="fx-hm-d /g) || []).length, 31);
  assert.match(html, /aria-label="Dec 3, 2026: €80\.00 in 2 payments"/); assert.match(html, /aria-label="Dec 1, 2026: nothing spent"/);
  assert.match(html, /fx-hm-legend/); assert.match(html, /nothing/); assert.match(html, /Choose a day/);
  assert.match(html, /<table class="fx-sr"><caption>Spending by day/); assert.match(html, /linked/);
  assert.match(renderHeatmap(F.daily, st({ bd: 'month', day: '2026-12-03' }), h), /aria-pressed="true"[^>]*aria-label="Dec 3, 2026/);
  assert.match(renderHeatmap({ ...F.daily, days: F.daily.days.map(d => ({ ...d, spent: 0, count: 0 })), total: 0, max: 0, empty_days: 31 }, st(), h), /No spending recorded/);
});

test('Waterfall: income down to what is left, every step signed with an arrow, a deficit says so, the table has the same numbers', () => {
  const html = renderWaterfall(F.waterfall, st({ bd: 'month' }), h);
  clean(html, 'waterfall');
  assert.match(html, /role="img"[^>]*aria-label="From income to what is left"/);
  assert.match(html, /<th scope="row">Income<\/th><td>▲ \+€3,000\.00<\/td>/); assert.match(html, /<th scope="row">Fixed<\/th><td>▼ -€800\.00<\/td>/);
  assert.match(html, /<th scope="row">Groceries<\/th>/); assert.match(html, /<th scope="row">Other expenses<\/th>/);
  const deficit = renderWaterfall({ ...F.waterfall, remaining: -5000, steps: [...F.waterfall.steps.slice(0, -1), { id: 'deficit', cents: -5000 }] }, st(), h);
  assert.match(deficit, /<th scope="row">Shortfall<\/th><td>▼ -€50\.00<\/td>/);
  assert.match(renderWaterfall({ month: '2026-12', income: 0, remaining: 0, steps: [{ id: 'income', cents: 0 }] }, st(), h), /Not enough movements/);
  assert.equal(waterfallSteps(F.waterfall, h).length, 7);
});

/* ── transfers ──────────────────────────────────────────────────────────────────────────────────── */

test('Transfers: the queue shows BOTH legs side by side with link / not-the-same buttons, linked list with undo, rules, unmatched card settlements', () => {
  const html = renderTransfers(F.transfers, st({ bd: 'transfers' }), h);
  clean(html, 'transfers');
  assert.match(html, /To review \(1\)/); assert.match(html, /class="fx-legs"/); assert.match(html, /Everyday/); assert.match(html, /Savings/);
  assert.match(html, /▼ -€250\.00/); assert.match(html, /▲ \+€250\.00/);
  assert.match(html, /data-fx-plan="transfer_link" data-fx-out="t1" data-fx-in="t2"/); assert.match(html, /data-fx-plan="transfer_reject" data-fx-out="t1" data-fx-in="t2"/);
  assert.match(html, /match 72%/); assert.match(html, /fee €1\.50/);
  assert.match(html, /Linked \(1\)/); assert.match(html, /data-fx-plan="transfer_unlink" data-fx-link="7"/); assert.match(html, /linked by ERI/);
  assert.match(html, /Rules \(1\)/); assert.match(html, /data-fx-plan="transfer_rule_set" data-fx-rule="3"/);
  assert.match(html, /Card settlements not matched \(1\)/);
  assert.match(html, /<table class="fx-sr"><caption>Transfers between your accounts/);
});

test('Transfers: nothing to review and nothing linked say so; a write result is announced, a refusal too', () => {
  const none = renderTransfers({ ...F.transfers, queue: [], linked: [], rules: [], unallocated_card_settlements: [], counts: { linked: 0 } }, st(), h);
  assert.match(none, /Nothing to review/); assert.match(none, /No linked transfers yet/); assert.match(none, /No rules learned yet/);
  assert.match(renderTransfers(F.transfers, st({ planMsg: { text: '' } }), h), /aria-live="polite">Done\./);
  assert.match(renderTransfers(F.transfers, st({ planMsg: { error: true, text: 'x' } }), h), /Could not save the change\. x/);
});

/* ── subscriptions ──────────────────────────────────────────────────────────────────────────────── */

test('Subscriptions: yearly total, bills calendar grouped by day, ranking bars with the amounts, a price timeline with arrow and sign, events, maybe', () => {
  const html = renderSubscriptions(F.subs, st({ bd: 'subscriptions' }), h);
  clean(html, 'subs');
  assert.match(html, /About €215\.88 a year/);
  assert.match(html, /<ol class="fx-bills"[^>]*><li><span class="fx-bill-d">Dec 20, 2026<\/span>[^]*Cloudbox[^]*Streamly/);
  assert.match(html, /▼ -€12\.99/);
  assert.ok(html.indexOf('Streamly') < html.indexOf('Cloudbox', html.indexOf('fx-rank')), 'ranked by yearly cost');
  assert.match(html, /class="fx-chart fx-ptl"[^>]*aria-label="Streamly: from €9\.99 to €12\.99"/); assert.match(html, /▲ \+€3\.00/);
  assert.match(html, /Price went up/); assert.match(html, /Maybe recurring \(1\)/); assert.match(html, /never cancels, pauses or contacts/);
  assert.match(html, /<table class="fx-sr"><caption>Subscriptions and recurring payments/);
  assert.match(renderSubscriptions({ ...F.subs, items: [], maybe: [], events: [] }, st(), h), /No recurring payments detected/);
});

/* ── affordability ──────────────────────────────────────────────────────────────────────────────── */

test('Affordability: the form, the verdict with a mark, the steps chart with the buffer as a line, the table, the notices', () => {
  const html = renderAfford(F.afford, st({ bd: 'afford', afAmount: '500' }), h);
  clean(html, 'afford');
  assert.match(html, /id="fx-af-amount"[^>]*value="500"/); assert.match(html, /Yes, but tight/); assert.match(html, /class="fx-buffer"/);
  assert.match(html, /Left after the purchase: ▲ \+€120\.00, until Dec 31, 2026/);
  assert.match(html, /<th scope="row">What you have<\/th><td>▲ \+€1,500\.00<\/td>/); assert.match(html, /<th scope="row">The purchase<\/th><td>▼ -€500\.00<\/td>/);
  assert.match(html, /Some data is older/); assert.match(html, /not financial advice/);
  const s = affordSteps(F.afford, h); assert.equal(s.buffer, 500); assert.equal(s.steps.at(-1).value, 620);
  assert.match(renderAfford(undefined, st({ bd: 'afford' }), h), /Type an amount/);
  assert.match(renderAfford(F.afford, st({ bd: 'afford', afBusy: true }), h), /aria-busy="true"/);
  assert.match(renderAfford({ __error: 'error' }, st({ bd: 'afford' }), h), /role="alert"/);
  assert.match(renderAfford({ ...F.afford, verdict: 'unknown', steps: [], after: null, missing: ['no balance of a spendable account is available'] }, st(), h), /Cannot tell/);
});

/* ── the whole budget screen, both languages ────────────────────────────────────────────────────── */

test('every plan view renders inside the Budget in English and Italian, with no missing key and no private data', () => {
  const plan = { envelopes: F.envelopes, daily: F.daily, waterfall: F.waterfall, transfers: F.transfers, subs: F.subs, afford: F.afford };
  for (const hh of [h, hi]) for (const bd of ['limits', 'month', 'transfers', 'subscriptions', 'afford']) {
    const html = renderBudget({ budget: F.budget, plan }, st({ bd }), hh);
    clean(html, bd); assert.match(html, new RegExp(`data-fx-bd="${bd}" aria-pressed="true"`));
    assert.equal(/data-fx-month="prev"/.test(html), bd === 'limits' || bd === 'month', `${bd}: the month bar belongs to the month views`);
  }
  assert.match(renderBudget({ budget: F.budget, plan }, st({ bd: 'limits' }), hi), /Limiti del mese/);
});

test('no bank name, logo or personal data sits in the new files', () => {
  for (const f of ['../js/finance/plan-screens.js', '../js/finance/plan-charts.js', './_finance-plan-fixtures.mjs']) {
    const src = readFileSync(new URL(f, import.meta.url), 'utf8');
    assert.ok(!/<img|\.png|\.svg\b|logo/i.test(src.replace(/no logos|logos/gi, '')), f);
    assert.ok(!/\bIBAN\b|FR76|IT\d\d[A-Z]\d{10}/.test(src), f);
  }
});

test('Limits: a target field and a save button for every limit except the system pot', () => {
  const html = renderLimits(F.envelopes, F.budget, st(), h);
  assert.match(html, /id="fx-lim-e1"[^>]*value="400"/); assert.match(html, /data-fx-plan="limit_set" data-fx-envid="e3"/);
  const sys = renderLimits({ ...F.envelopes, envelopes: [{ id: '_uncategorised', name: 'uncategorised', kind: 'system', target: 0, carried_in: 0, spent: 5, available: -5, pace: null, projected: 5, rollover: 'none', category_ids: [] }] }, F.budget, st(), h);
  assert.ok(!/data-fx-envid/.test(sys));
});

test('Transfers: the auto-link switch says its state and what pressing it does; the offer shows only while off with pairs waiting', () => {
  const off = renderTransfers(F.transfers, st({ bd: 'transfers' }), h);
  assert.match(off, /data-fx-autolink="on" aria-pressed="false">Off/); assert.match(off, /pairs waiting/);
  const on = renderTransfers({ ...F.transfers, auto_link: true, offer_auto_link: false }, st(), h);
  assert.match(on, /data-fx-autolink="off" aria-pressed="true">On/); assert.ok(!/pairs waiting/.test(on));
});

test('Rollover picture: only limits that carry over, a hatched start for a negative carried-in, a table, none and error states', () => {
  const html = renderRollover(F.envelopesRoll, h);
  clean(html, 'rollover');
  assert.equal((html.match(/class="fx-chart fx-stack"/g) || []).length, 2);
  assert.match(html, /aria-label="Holiday fund: carried in €-30\.00|aria-label="Holiday fund: carried in -€30\.00/);
  assert.match(html, /url\(#sb1\)/); assert.ok(!/url\(#sb0\)/.test(html));
  assert.match(html, /<table class="fx-sr"><caption>Carried in, limit and spent/); assert.match(html, /▼ -€30\.00/);
  assert.match(renderRollover({ month: 'x', envelopes: [{ ...F.envelopes.envelopes[2] }] }, h), /No limit carries over yet/);
  assert.match(renderRollover({ __error: 'error' }, h), /role="alert"/); assert.match(renderRollover(undefined, h), /aria-busy/);
  assert.equal(stackBar({ target: 0, carried_in: 0, spent: 0 }), '');
});

test('Day movements: loading, error, none, a list with signs, escaped descriptions, the table, a count beyond the cap', () => {
  const ok = dayMovements(F.dayMov, '2026-12-03', h);
  clean(ok, 'day'); assert.match(ok, /▼ -€50\.00/); assert.match(ok, /Market &lt;i&gt;stall/); assert.ok(!ok.includes('<i>stall'));
  assert.match(ok, /<table class="fx-sr">/);
  assert.match(dayMovements(undefined, '2026-12-03', h), /aria-busy="true"/); assert.match(dayMovements({ __error: 'x' }, '2026-12-03', h), /role="alert"/);
  assert.match(dayMovements({ items: [], count: 0, total: 0 }, '2026-12-03', h), /Nothing spent on this day/);
  assert.match(dayMovements({ ...F.dayMov, count: 5 }, '2026-12-03', h), /3 more not shown/);
  assert.match(renderHeatmap(F.daily, st({ bd: 'month', day: '2026-12-03' }), h, F.dayMov), /Spending on Dec 3, 2026/);
});

test('CF8: while the Allocation answers for the month the amounts are read only here, with a link; definitions and other months stay as they were', () => {
  const on = renderLimits(F.envelopes, F.budget, st({ allocReadonly: true }), h), off = renderLimits(F.envelopes, F.budget, st(), h);
  assert.ok(!/data-fx-plan="limit_set"/.test(on) && !/data-fx-plan="limits_apply_suggested"/.test(on), 'no amount editor');
  assert.match(on, /href="#\/flows\/month"/); assert.match(on, /Open the Allocation/);
  assert.match(renderLimits(F.envelopes, F.budget, st({ allocReadonly: true }), hi), /Apri la Ripartizione/);
  assert.match(off, /data-fx-plan="limit_set"/); assert.ok(!/Open the Allocation/.test(off), 'flag off: the old editable behaviour');
  assert.match(on, /fx-env/); assert.match(on, /<table/, 'the amounts are still shown, with their table');
});
