// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), DEMO DATA of the cash-flow layer («Budget e cassa»). Pure, no imports. Every name, date and amount is INVENTED
 * (`alice`, round figures). Shaped like the answers of `cashflow/*` (docs/dev/eri-finance-cashflow.md): the spendable, forecast and
 * occurrence reads speak in whole cents where the field says `_cents`; reserves, occurrences, the recurring queue and the transfers
 * queue speak in euros, exactly like the server. Writes change an in-memory copy so the screens can be tried end to end.
 *
 * Served only on a development host (`client.js` never lets the demo in elsewhere), like the rest of the demo.
 */

import { activityGet, activityPlan } from './demo-activity.js';

const TODAY = '2026-12-11';

const addDays = (iso, n) => new Date(Date.UTC(+iso.slice(0, 4), +iso.slice(5, 7) - 1, +iso.slice(8, 10) + n)).toISOString().slice(0, 10);

const ROLES = ['income', 'spending', 'shared_household', 'side_activity', 'savings', 'other'];
const ACC = [
  { id: 'c1', name: 'Salary account', roles: ['income'], origin: 'person' },
  { id: 'c2', name: 'Card account', roles: ['spending'], origin: 'person' },
  { id: 'c3', name: 'Shared home account', roles: [], origin: '' },
  { id: 'c4', name: 'Rental flat account', roles: ['side_activity'], origin: 'person' },
  { id: 'c5', name: 'Savings account', roles: ['savings'], origin: 'person' },
  { id: 'c6', name: 'Old current account', roles: [], origin: '' },
];
const SUGGESTED = {
  c3: { roles: ['shared_household'], confidence: 0.91, reasons: ['two holders', 'regular transfers from two people'] },
  c2: { roles: ['spending'], confidence: 0.94, reasons: ['settles your card', 'many small payments'] },
};

const state = {
  roles: ACC.filter(a => a.roles.length).map(a => ({ ...a })),
  pairsRefused: new Set(),
  pairsConfirmed: [],
  decisions: {},                  // `${sid}|${due}` → action
  accepted: new Set(['a-insur', 'a-tax', 'i-garage']),
  ignored: new Set(),
  reserves: { 'a-insur': { on: true, earmark: 0 }, 'a-tax': { on: true, earmark: 190 }, 'i-garage': { on: true, earmark: 0 } },
  goalContribution: 150,
  debtMin: 120,
  setting: { cashflow_enabled: true, notify_trend: false, quiet_from: '21:00', quiet_to: '07:00', period_mode: 'auto', period_day: 27, min_runway_periods: 3, irregular_cap_bp: 1500, require_cards: false },
};

function name(id) { const a = ACC.find(x => x.id === id); return a ? a.name : ''; }

/* ── the status ─────────────────────────────────────────────────────────────────────────────────────── */
export function cfStatus() {
  return { capability: 'cashflow', parts: { roles: true, reserves: true, forecast: true, year: true, alerts: true, plan: true, activity: false, income: false, tax: false, appendix: false },
    setting: { period_mode: state.setting.period_mode, notify_trend: state.setting.notify_trend, quiet_from: state.setting.quiet_from, quiet_to: state.setting.quiet_to } };
}

export function cfSetting() { return { available: true, features: { cashflow: true }, ...state.setting }; }

/* ── CF5: the spendable amount, in cents ────────────────────────────────────────────────────────────── */
export function cfSpendable() {
  const goal = state.goalContribution * 100;
  const debt = state.debtMin * 100;
  const fixed = 128600, house = 13000, reserve = 11400;
  const income = 240000;
  const month = income - fixed - house - reserve - goal - debt;
  const L = 164000, R = 26000, S = 42000, G = goal + 12000, D = debt + 15000;
  const safe = L - R - S - G - D;
  return {
    capability: 'cashflow', unit: 'cents', as_of: TODAY, estimate: true, engine: 'python',
    period: { start: '2026-11-27', end: '2026-12-27', days_total: 30, days_elapsed: 14, days_left: 16, basis: 'schedule' },
    until_payday: { safe_to_spend_cents: safe, shortfall: safe < 0, daily_allowance_cents: Math.max(0, safe) / 16 | 0, allowance_remainder_cents: Math.max(0, safe) % 16, period_used_bp: 4666, spend_used_bp: 3100,
      pace: { median_daily_cents: 2400, usual_until_payday_cents: 38400, left_or_short_cents: safe - 38400 } },
    terms: { L, R, E: 0, S, G, D, C: 0, P: 0 },
    lines: { R: { bills: [{ id: 'b1', label: 'Streaming', due: '2026-12-16', state: 'expected', expected_cents: 4800, funded_cents: 0, cents: 4800, reserve: false }, { id: 'b2', label: 'Power and gas', due: '2026-12-18', state: 'expected', expected_cents: 15000, funded_cents: 0, cents: 15000, reserve: false }, { id: 'b3', label: 'Internet and phone', due: '2026-12-20', state: 'manual_paid', expected_cents: 6200, funded_cents: 0, cents: 6200, reserve: false }], household: 0, household_basis: 'transfer' },
      S: { reserves: [{ id: 'a-insur', label: 'Car insurance', due: '2027-10-12', cents: 16500, set_aside_cents: 5500 }, { id: 'i-garage', label: 'Service and tyres', due: '2027-12-01', cents: 6500, set_aside_cents: 3300 }], irregular: 0 },
      G: [{ id: 'g1', name: 'Trip', cents: goal + 12000, kind: 'per_month' }], D: [{ id: '1', label: 'Car loan', cents: debt + 15000, due: '2026-12-25' }], P: [] },
    set_aside_this_payday_cents: 11400, notes: [], stale: [], missing: [],
    month: { month: TODAY.slice(0, 7), spendable_month_cents: month, lines: { income_expected: income, activity_sweep: 0, fixed_recurring: fixed, household_contribution: house, reserve_set_aside: reserve, goals: goal, debt_minimums: debt },
      actual_variable_cents: 33600, paydays: 1, why_it_differs: 'the month is an income-based plan; «until payday» is cash-based' },
    basis: 'Computed once, on the cash side, from the accounts of your personal pool.',
  };
}

export function cfEnvelopes() {
  const rows = [['food', 'Groceries', 18000, 7400], ['eat', 'Restaurants', 22500, 4800], ['move', 'Transport', 4000, 1200], ['gift', 'Gifts', 5000, 0], ['fun', 'Leisure', 6000, 2200], ['care', 'Health', 3000, 0], ['rest', 'Other', 2000, 900]];
  const flex = rows.reduce((a, r) => a + r[2], 0);
  return { month: TODAY.slice(0, 7), envelopes: rows.map(([id, n, t, s]) => ({ id, name: n, kind: 'flexible', target: t / 100, carried_in: 0, spent: s / 100, available: (t - s) / 100, pace: null, projected: null, rollover: 'none', category_ids: [] })),
    spendable: { spendable_month_cents: cfSpendable().month.spendable_month_cents, allocated_flexible_cents: flex, remainder_cents: cfSpendable().month.spendable_month_cents - flex, source: 'cashflow/spendable', estimate: true } };
}

/* ── CF6: the forecast: cents, p10/p50/p90 ──────────────────────────────────────────────────────────── */
export function cfForecast(days = 60) {
  const n = Math.max(7, Math.min(120, Number(days) || 60));
  const events = { '2026-12-16': -4800, '2026-12-18': -15000, '2026-12-20': -6200, '2026-12-25': -27000, '2026-12-27': 240000, '2027-01-01': -82000, '2027-01-03': -19000, '2027-01-16': -4800, '2027-01-18': -15000, '2027-01-27': 240000 };
  let bal = 164000;
  const series = [];
  for (let i = 0; i <= n; i++) {
    const d = addDays(TODAY, i);
    if (i > 0) bal += (events[d] || 0) - 2400;
    const spread = Math.round(1800 * Math.sqrt(i));
    series.push({ date: d, low_cents: bal - spread, expected_cents: bal, high_cents: bal + spread });
  }
  const low = series.reduce((m, r) => (r.expected_cents < m.expected_cents ? r : m), series[0]);
  const personal = {
    id: 'personal', kind: 'personal', series, lowest_day: { date: low.date, p50_cents: low.expected_cents, p10_cents: low.low_cents }, lowest_day_period: { date: low.date, p50_cents: low.expected_cents, p10_cents: low.low_cents },
    first_below_buffer: null, end: series[series.length - 1], warning: { level: low.low_cents < 80000 ? 'may_dip' : 'none', date: low.date, text: '' },
  };
  const calendar = [];
  for (let w = 0; w * 7 < n; w++) {
    const start = addDays('2026-12-07', w * 7);
    const items = Object.keys(events).filter(d => d >= start && d < addDays(start, 7) && d >= TODAY).sort().map(d => ({ date: d, label: events[d] > 0 ? 'Salary' : 'Bill', kind: events[d] > 0 ? 'income' : 'bill', pool: 'personal', source: 'recurring', state: 'expected',
      expected_cents: Math.abs(events[d]), low_cents: Math.abs(events[d]), high_cents: Math.abs(events[d]), probability_bp: events[d] > 0 ? 9800 : 10000 }));
    if (items.length) calendar.push({ week_start: start, items, balance_after_cents: (series.find(r => r.date === addDays(start, 6)) || series[series.length - 1]).expected_cents });
  }
  return { capability: 'cashflow', unit: 'cents', as_of: TODAY, engine: 'python', bands: true, estimate: true, assumptions: { paths: 2000, seed: 7, horizon_days: n, weekday_aware: true, variable_history_days: 365 },
    pools: [personal], calendar, earmarked_cents: 42000, stale: [], data_gaps: [], notes: [], basis: 'Built from your bills, income and usual variable spending. It is a projection with its assumptions, not a promise.' };
}

/* ── CF3/CF4: occurrences and reserves, in euros ────────────────────────────────────────────────────── */
const OCC = [
  { sid: 's-stream', label: 'Streaming', due: '2026-12-16', expected: 48, low: 48, high: 48, direction: 'out', state: 'expected' },
  { sid: 's-power', label: 'Power and gas', due: '2026-12-18', expected: 150, low: 138, high: 162, direction: 'out', state: 'expected' },
  { sid: 's-net', label: 'Internet and phone', due: '2026-12-20', expected: 62, low: 62, high: 62, direction: 'out', state: 'expected' },
  { sid: 's-loan', label: 'Car loan', due: '2026-12-25', expected: 120, low: 120, high: 120, direction: 'out', state: 'expected' },
  { sid: 's-pay', label: 'Salary', due: '2026-12-27', expected: 2400, low: 2400, high: 2400, direction: 'in', state: 'expected' },
  { sid: 's-rent', label: 'Rent', due: '2027-01-01', expected: 820, low: 820, high: 820, direction: 'out', state: 'expected' },
  { sid: 's-ins', label: 'Home insurance', due: '2026-12-04', expected: 31, low: 31, high: 31, direction: 'out', state: 'late', days_late: 7 },
  { sid: 's-club', label: 'Sports club', due: '2026-12-09', expected: 40, low: 40, high: 40, direction: 'out', state: 'suggested', tx: 'tx-demo-1', delta: 2, score: 0.82 },
];
export function cfOccurrences() {
  const rows = OCC.map(o => {
    const dec = state.decisions[`${o.sid}|${o.due}`];
    const r = { occ: `${o.sid}:${o.due}`, window: { from: o.due, to: o.due }, ...o };
    if (dec === 'mark_paid') { r.state = 'manual_paid'; r.manual_paid_amount = o.expected; }
    else if (dec === 'skip') r.state = 'skipped';
    else if (dec === 'confirm') r.state = 'paid';
    else if (dec === 'reject') { r.state = 'late'; delete r.tx; }
    return r;
  });
  const counts = {};
  for (const r of rows) counts[r.state] = (counts[r.state] || 0) + 1;
  return { capability: 'cashflow', as_of: TODAY, engine: 'python', auto: false, occurrences: rows, counts, basis: 'Derived from your active recurring items and the booked payments of your accounts.' };
}

export function cfReserves() {
  const defs = [
    { sid: 'a-insur', label: 'Car insurance', due: '2027-10-12', planned: 660, funded: 0, per_month: 55, status: 'on_track', catch_up: false, runway_periods: 10 },
    { sid: 'a-tax', label: 'Vehicle tax', due: '2027-02-03', planned: 190, funded: 190, per_month: 0, status: 'ahead', catch_up: false, runway_periods: 2 },
    { sid: 'i-garage', label: 'Service and tyres', due: '2027-12-01', planned: 396, funded: 0, per_month: 33, status: 'on_track', catch_up: false, runway_periods: 12 },
  ];
  const out = defs.filter(d => state.reserves[d.sid] && state.reserves[d.sid].on).map(d => {
    const funded = state.reserves[d.sid].earmark || d.funded;
    const need = Math.max(0, d.planned - funded);
    return { sid: d.sid, label: d.label, due: d.due, planned: d.planned, funded, need, set_aside_this_payday: d.per_month, next_payday: '2026-12-27', earmarked_so_far: need ? Math.round(need / 4) : 0,
      per_month: d.per_month, status: need === 0 ? 'ahead' : d.status, catch_up: d.catch_up, runway_periods: d.runway_periods, schedule: [{ payday: '2026-12-27', set_aside: d.per_month }] };
  });
  const sum = k => out.reduce((a, r) => a + r[k], 0);
  return { capability: 'cashflow', as_of: TODAY, engine: 'python', estimate: true, reserves: out, buckets: [{ sid: 'i-garage', label: 'Service and tyres', annualised: 396, per_month: 33, reserved: true, reason: '' }],
    totals: { set_aside_this_payday: sum('set_aside_this_payday'), earmarked_so_far: sum('earmarked_so_far'), irregular_per_month: 33, irregular_uncapped_per_month: 33, irregular_cap: 120, discretionary_monthly: 800, over_cap: false },
    paydays: ['2026-12-27', '2027-01-27'], basis: 'An estimate from your accepted recurring items, your next paydays and your own earmarks.' };
}

/* ── CF2: the review queue of recurring costs, in euros ─────────────────────────────────────────────── */
export function cfRecurring() {
  const cand = [
    { sid: 'a-insur', display: 'Car insurance', cadence: 'annual', kind: 'insurance', last_amount_cents: 64000, range: { low_cents: 59000, expected_cents: 64000, high_cents: 69000 }, planned_cents: 66000, yearly_cents: 64000, drift_bp: 390, confidence_bp: 9100,
      season: { month: 10, day: 12 }, next_due: '2027-10-12', first_seen: '2024-10-12', last_seen: '2026-10-12', occurrences: [{ date: '2024-10-12', amount: 590 }, { date: '2025-10-13', amount: 612 }, { date: '2026-10-12', amount: 640 }] },
    { sid: 'a-tax', display: 'Vehicle tax', cadence: 'annual', kind: 'tax', last_amount_cents: 19000, range: { low_cents: 18000, expected_cents: 19000, high_cents: 20000 }, planned_cents: 19000, yearly_cents: 19000, drift_bp: 0, confidence_bp: 8800,
      season: { month: 2, day: 3 }, next_due: '2027-02-03', first_seen: '2025-02-03', last_seen: '2026-02-03', occurrences: [{ date: '2025-02-03', amount: 190 }, { date: '2026-02-03', amount: 190 }] },
    { sid: 'a-dental', display: 'Dental check-up', cadence: 'semiannual', kind: 'health', last_amount_cents: 9000, range: { low_cents: 8000, expected_cents: 9000, high_cents: 12000 }, planned_cents: 10000, yearly_cents: 18000, drift_bp: 0, confidence_bp: 6800,
      season: { month: 5, day: 14 }, next_due: '2027-05-14', first_seen: '2025-11-14', last_seen: '2026-11-14', occurrences: [{ date: '2025-11-14', amount: 80 }, { date: '2026-05-14', amount: 90 }, { date: '2026-11-14', amount: 90 }] },
  ].map(c => ({ ...c, accepted: state.accepted.has(c.sid) })).filter(c => !state.ignored.has(c.sid));
  const irregular = [{ sid: 'i-garage', display: 'Service and tyres', cadence: 'irregular', kind: 'car', annualised_cents: 39600, per_month_cents: 3300, first_seen: '2025-03-01', last_seen: '2026-09-20', occurrences: [{ date: '2025-03-01', amount: 210 }, { date: '2026-09-20', amount: 186 }], accepted: state.accepted.has('i-garage') }]
    .filter(c => !state.ignored.has(c.sid));
  const regularity = [
    { sid: 's-rent', class: 'regular', n: 12, date_spread_days: 0, amount_cv: 0, drift_bp: 0, rises: 0, late_n: 0, missing_n: 0 },
    { sid: 's-net', class: 'regular', n: 12, date_spread_days: 1, amount_cv: 0, drift_bp: 0, rises: 0, late_n: 0, missing_n: 0 },
    { sid: 's-power', class: 'drifting', n: 12, date_spread_days: 1, amount_cv: 0.04, drift_bp: 620, rises: 4, late_n: 0, missing_n: 0 },
    { sid: 's-club', class: 'irregular_timing', n: 12, date_spread_days: 6, amount_cv: 0, drift_bp: 0, rises: 0, late_n: 3, missing_n: 0 },
    { sid: 's-ins', class: 'at_risk', n: 12, date_spread_days: 1, amount_cv: 0, drift_bp: 0, rises: 0, late_n: 1, missing_n: 1 },
    { sid: 'a-insur', class: 'drifting', n: 3, date_spread_days: 1, amount_cv: 0.03, drift_bp: 390, rises: 2, late_n: 0, missing_n: 0 },
  ];
  return { capability: 'cashflow', as_of: TODAY, engine: 'python', candidates: cand, irregular, regularity, basis: 'Detected from the booked payments of your accounts. A candidate is listed, never counted, until you accept it.' };
}

/* ── CF1: roles and the own-transfer pairs ──────────────────────────────────────────────────────────── */
export function cfRoles() {
  const mine = state.roles.map(r => ({ account: r.id, name: name(r.id), role: r.roles[0], roles: [...r.roles].sort((a, b) => ROLES.indexOf(a) - ROLES.indexOf(b)), origin: r.origin || 'person', resolved: r.roles[0] }));
  const have = new Set(mine.map(r => r.account));
  const suggestions = Object.entries(SUGGESTED).filter(([id]) => !have.has(id)).map(([id, s]) => ({ account: id, name: name(id), role: s.roles[0], roles: s.roles, confidence: s.confidence, reasons: s.reasons }));
  const sug = new Set(suggestions.map(s => s.account));
  return { capability: 'cashflow', as_of: TODAY, engine: 'python', roles: mine, suggestions, unassigned: ACC.filter(a => !have.has(a.id) && !sug.has(a.id)).map(a => a.id), note: 'Nothing is applied until you confirm a role.' };
}

export function cfTransfers() {
  const queue = [{ outs: ['tx-o-1'], ins: ['tx-i-1', 'tx-i-2'], amount_cents: 30000, amount: 300, truncated: false,
    options: [{ out: 'tx-o-1', in: 'tx-i-1', days: 1 }, { out: 'tx-o-1', in: 'tx-i-2', days: 3 }] }].filter(q => !state.pairsRefused.has(q.outs[0]) && !state.pairsConfirmed.some(p => p.out_tx === q.outs[0]));
  const pairs = [{ out: 'tx-o-9', in: 'tx-i-9', amount_cents: 41000, amount: 410, out_account: 'c1', in_account: 'c2', out_name: name('c1'), in_name: name('c2'), out_day: '2026-12-01', in_day: '2026-12-01', days: 0, kind: 'internal', state: 'auto',
    reasons: ['same amount, opposite sign', 'both your own accounts', '0 day(s) apart'] }];
  return { capability: 'cashflow', as_of: TODAY, pairs, queue, neutral: ['tx-o-9', 'tx-i-9'], window_days: 5, engine: 'python',
    confirmed: state.pairsConfirmed.map(p => ({ out_tx: p.out_tx, in_tx: p.in_tx, kind: 'internal', status: 'confirmed', amount: 300, out_name: name('c1'), in_name: name('c5'), out_day: '2026-12-02', in_day: '2026-12-03' })),
    note: 'Both legs of a pair are left out of income, spending, spendable, budget, flows and reserves.' };
}

export function cfPeriod() {
  return { capability: 'cashflow', as_of: TODAY, engine: 'python', period: { start: '2026-11-27', end: '2026-12-27', days_total: 30, days_left: 16, basis: 'schedule', confidence: 0.96 }, streams: [], income_accounts: ['c1'], estimate: false, basis: 'Derived from the credits of your income accounts.' };
}

/** GET of a `cashflow/*` name (or the setting). `null` when the demo has no such path. */
export function cfGet(name_, params = {}) {
  switch (name_) {
    case 'cashflow/status': return cfStatus();
    case 'cashflow/spendable': return cfSpendable();
    case 'cashflow/forecast': return cfForecast(params.days);
    case 'cashflow/reserves': return cfReserves();
    case 'cashflow/recurring': return cfRecurring();
    case 'cashflow/occurrences': return cfOccurrences();
    case 'cashflow/roles': return cfRoles();
    case 'cashflow/transfers': return cfTransfers();
    case 'cashflow/period': return cfPeriod();
    case 'native/plan/setting': return cfSetting();
    case 'envelopes': return cfEnvelopes();
    default: return activityGet(name_);
  }
}

const fail = (status, code, msg) => Object.assign(new Error(msg), { status, code });

/** The two steps of a plan edit on the in-memory demo state. `prepare` validates and returns a revision, `write` applies. */
export function cfPlan(step, operation, args = {}) {
  if (step === 'prepare') {
    if (!args || typeof args !== 'object') throw fail(422, 'finance.invalid', 'bad args');
    return { operation, args, rev: 'demo-rev', preview: 'demo' };
  }
  const a = { ...args }; delete a.rev;
  switch (operation) {
    case 'role_set': {
      const roles = Array.isArray(a.roles) ? a.roles : [a.role];
      if (!ACC.some(x => x.id === a.account) || !roles.length || roles.some(r => !ROLES.includes(r))) throw fail(422, 'finance.invalid', 'bad role');
      state.roles = state.roles.filter(r => r.id !== a.account).concat([{ id: a.account, roles, origin: 'person' }]);
      return { ok: true, message: 'Done' };
    }
    case 'role_clear': state.roles = state.roles.filter(r => r.id !== a.account); return { ok: true, message: 'Done' };
    case 'pair_confirm': state.pairsConfirmed.push({ out_tx: a.out_tx, in_tx: a.in_tx }); return { ok: true, message: 'Done' };
    case 'pair_clear': state.pairsRefused.add(a.out_tx); state.pairsConfirmed = state.pairsConfirmed.filter(p => p.out_tx !== a.out_tx); return { ok: true, message: 'Done' };
    case 'occurrence_set': if (a.action === 'undo') delete state.decisions[`${a.sid}|${a.due}`]; else state.decisions[`${a.sid}|${a.due}`] = a.action; return { ok: true, message: 'Done' };
    case 'recurring_set': if (a.action === 'ignore') state.ignored.add(a.sid); else state.accepted.add(a.sid); return { ok: true, message: 'Done' };
    case 'reserve_set': if (a.action === 'clear') delete state.reserves[a.sid]; else state.reserves[a.sid] = { on: true, earmark: 0 }; return { ok: true, message: 'Done' };
    case 'earmark_set': if (state.reserves[a.sid]) state.reserves[a.sid].earmark = Math.round((a.amount_cents || 0) / 100); return { ok: true, message: 'Done' };
    case 'goal_contribution_set': state.goalContribution = Math.round((a.amount_cents || 0) / 100); return { ok: true, message: 'Done' };
    case 'debt_terms_set': if (a.action !== 'close') state.debtMin = Math.round((a.min_payment_cents || 0) / 100); return { ok: true, message: 'Done' };
    default: {
      const r = activityPlan(operation, a);
      if (r) return r;
      throw fail(422, 'finance.invalid', 'unknown operation');
    }
  }
}

/** PUT plan/setting on the demo state. */
export function cfSettingPut(body) {
  const ok = ['notify_trend', 'quiet_from', 'quiet_to', 'cashflow_enabled', 'period_mode', 'period_day', 'min_runway_periods', 'irregular_cap_bp'];
  for (const k of Object.keys(body || {})) if (!ok.includes(k)) throw fail(422, 'finance.invalid', 'unknown field');
  Object.assign(state.setting, body);
  return { ...state.setting };
}
