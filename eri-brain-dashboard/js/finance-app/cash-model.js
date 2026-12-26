// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), "Budget e cassa": the adapters from the cash-flow reads (`cashflow/*`, docs/dev/eri-finance-cashflow.md)
 * to the small models the screens draw. Pure: no DOM, no I/O. The server computes every number; nothing here derives a figure
 * the server did not send, it only reshapes, sums what the screen shows next to each other, and keeps the units straight.
 *
 * Units: `spendable`, `forecast`, `occurrences` of the screens are WHOLE CENTS where the field name ends in `_cents`; the
 * reserves read, the occurrences read and the recurring queue speak in euros (decimals). Every model here returns CENTS
 * (integers) so the screens format one way: `h.f.money(c / 100)`.
 *
 * A missing number is `null`, never zero: a part the server does not send is reported as missing.
 */

const isNum = v => typeof v === 'number' && Number.isFinite(v);
const cents = (euros) => (isNum(euros) ? Math.round(euros * 100) : null);
const num = v => (isNum(v) ? v : null);

/** The money lines of the month plan, in the order the screen draws them (income first, then what is already taken out). */
export const MONTH_LINES = ['fixed_recurring', 'household_contribution', 'reserve_set_aside', 'goals', 'debt_minimums'];
/** The terms of «available until payday»: `L` is the balance, the others are taken out of it. */
export const UNTIL_TERMS = ['R', 'S', 'G', 'D', 'E', 'C', 'P'];

/** `cashflow/spendable` → the two figures («spendable this month», «available until payday») with their terms. `null` for no answer. */
export function spendableModel(sp) {
  if (!sp || typeof sp !== 'object') return null;
  const t = sp.terms || {};
  const per = sp.period || null;
  const u = sp.until_payday || null;
  const m = sp.month || null;
  const lines = m ? MONTH_LINES.map(key => ({ key, cents: num(m.lines && m.lines[key]) || 0 })) : [];
  const income = m ? (num(m.lines && m.lines.income_expected) || 0) + (num(m.lines && m.lines.activity_sweep) || 0) : 0;
  const counts = sp.lines || {};
  return {
    asOf: sp.as_of || '',
    estimate: sp.estimate !== false,
    notes: Array.isArray(sp.notes) ? sp.notes : [],
    stale: Array.isArray(sp.stale) ? sp.stale : [],
    missing: Array.isArray(sp.missing) ? sp.missing : [],
    setAside: num(sp.set_aside_this_payday_cents),
    period: per ? { start: per.start, end: per.end, daysTotal: per.days_total, daysElapsed: per.days_elapsed, daysLeft: per.days_left, basis: per.basis } : null,
    until: u ? {
      safe: num(u.safe_to_spend_cents), shortfall: !!u.shortfall, allowance: num(u.daily_allowance_cents), remainder: num(u.allowance_remainder_cents),
      periodUsedBp: num(u.period_used_bp), spendUsedBp: num(u.spend_used_bp),
      pace: u.pace ? { median: num(u.pace.median_daily_cents), usual: num(u.pace.usual_until_payday_cents), leftOrShort: num(u.pace.left_or_short_cents) } : null,
    } : null,
    // the balance and what is taken out of it, only the terms the server sent; zero terms are dropped from the table (a row of «0» says nothing)
    balance: num(t.L),
    taken: UNTIL_TERMS.map(key => ({ key, cents: num(t[key]) })).filter(r => r.cents !== null && r.cents !== 0),
    month: m ? {
      month: m.month, spendable: num(m.spendable_month_cents), income, paydays: num(m.paydays), why: m.why_it_differs || '',
      variable: num(m.actual_variable_cents), lines,
    } : null,
    lockedCount: { bills: (counts.R && Array.isArray(counts.R.bills) ? counts.R.bills.length : 0), reserves: (counts.S && Array.isArray(counts.S.reserves) ? counts.S.reserves.length : 0),
      goals: Array.isArray(counts.G) ? counts.G.length : 0, debts: Array.isArray(counts.D) ? counts.D.length : 0 },
    goals: Array.isArray(counts.G) ? counts.G.map(g => ({ id: g.id, name: g.name, cents: num(g.cents), kind: g.kind })) : [],
    debts: Array.isArray(counts.D) ? counts.D.map(d => ({ id: d.id, label: d.label, cents: num(d.cents), due: d.due || '' })) : [],
  };
}

/**
 * The segments of the month bar: each line of the plan as a share of the income, then what is left to spend. Shares are of
 * `max(income, sum of lines)`, never above 1; a line with no money is dropped. The bar is decoration, the lines are the content.
 */
export function monthBar(month) {
  if (!month || month.spendable === null) return [];
  const taken = month.lines.reduce((a, l) => a + l.cents, 0);
  const whole = Math.max(month.income, taken + Math.max(0, month.spendable), 1);
  const segs = month.lines.filter(l => l.cents > 0).map(l => ({ key: l.key, cents: l.cents, share: l.cents / whole }));
  if (month.spendable > 0) segs.push({ key: 'spendable', cents: month.spendable, share: month.spendable / whole });
  return segs;
}

/**
 * `envelopes` (contract read) → the split of the month by envelope, next to the spendable amount. `flexible` limits are what the
 * month spends from; `fixed` and `system` ones are listed but are not part of the comparison (the plan already took the fixed costs out).
 * `assigned` / `over` come from the server's own `spendable` block when it sent one, else from the flexible targets here.
 */
export function envelopeSplit(env, month) {
  if (!env || !Array.isArray(env.envelopes)) return null;
  const rows = env.envelopes.map(e => ({
    id: e.id || '', name: String(e.name || ''), kind: e.kind || 'flexible', target: cents(e.target), spent: cents(e.spent), available: cents(e.available),
    pace: num(e.pace), ratio: isNum(e.target) && e.target > 0 && isNum(e.spent) ? Math.max(0, e.spent / e.target) : null,
  }));
  const flex = rows.filter(r => r.kind === 'flexible');
  const block = env.spendable || null;
  const assigned = block && isNum(block.allocated_flexible_cents) ? block.allocated_flexible_cents : flex.reduce((a, r) => a + (r.target || 0), 0);
  const pool = block && isNum(block.spendable_month_cents) ? block.spendable_month_cents : month && month.spendable !== null ? month.spendable : null;
  const diff = pool === null ? null : pool - assigned;
  return { month: env.month || '', rows, assigned, pool, remainder: diff, over: diff !== null && diff < 0 };
}

export const REG_CLASSES = ['regular', 'drifting', 'irregular_timing', 'at_risk', 'new', 'stopped'];

/**
 * The regularity of the active recurring items (`cashflow/recurring`.regularity), grouped by class with the evidence of each item. The label of an item comes from
 * the occurrences read or the candidate rows (a profile carries only the item id). Facts only: the model has no «cancel» anywhere.
 */
export function regularityModel(rec, occ) {
  if (!rec || !Array.isArray(rec.regularity)) return null;
  const label = new Map();
  for (const c of [...(rec.candidates || []), ...(rec.irregular || [])]) if (c && c.sid) label.set(c.sid, c.display || '');
  for (const o of (occ && occ.occurrences) || []) if (o && o.sid && o.label) label.set(o.sid, o.label);
  const items = rec.regularity.map(r => ({
    sid: r.sid, label: (typeof r.label === 'string' && r.label) || label.get(r.sid) || '', cls: REG_CLASSES.includes(r.class) ? r.class : 'new', n: num(r.n), driftBp: num(r.drift_bp), rises: num(r.rises) || 0,
    spreadDays: num(r.date_spread_days), cv: num(r.amount_cv), late: (num(r.late_n) || 0), missing: (num(r.missing_n) || 0),
  }));
  const counts = Object.fromEntries(REG_CLASSES.map(c => [c, items.filter(i => i.cls === c).length]));
  return { items, counts, total: items.length };
}

/** Occurrence states and the actions the person may take on each (`occurrence_set`): mark paid, skip, confirm or refuse a proposed movement, undo. */
export const OCC_STATES = ['expected', 'paid', 'changed', 'early', 'late', 'missing', 'duplicate', 'skipped', 'manual_paid', 'suggested', 'review'];

export function occurrenceActions(o) {
  if (!o) return [];
  switch (o.state) {
    case 'expected': case 'late': case 'missing': return ['mark_paid', 'skip'];
    case 'manual_paid': case 'skipped': return ['undo'];
    case 'suggested': case 'review': return o.tx ? ['confirm', 'reject'] : [];
    default: return [];
  }
}

/** `cashflow/occurrences` → rows in cents, soonest first, with the actions each one allows. `days` keeps the ones due within that many days of `asOf` plus every late/missing/waiting one. */
export function occurrencesModel(occ, { days = 30 } = {}) {
  if (!occ || !Array.isArray(occ.occurrences)) return null;
  const asOf = occ.as_of || '';
  const limit = asOf ? addDays(asOf, days) : '';
  const rows = occ.occurrences.map(o => ({
    occ: o.occ || '', sid: o.sid, label: o.label || '', due: o.due, state: OCC_STATES.includes(o.state) ? o.state : 'expected', direction: o.direction === 'in' ? 'in' : 'out',
    expected: cents(o.expected), low: cents(o.low), high: cents(o.high), delta: cents(o.delta), tx: o.tx || '', daysLate: num(o.days_late), manualPaid: cents(o.manual_paid_amount),
  }));
  const open = new Set(['late', 'missing', 'suggested', 'review']);
  const shown = rows.filter(r => open.has(r.state) || (r.due >= asOf && (!limit || r.due <= limit)))
    .sort((a, b) => (a.due < b.due ? -1 : a.due > b.due ? 1 : a.label.localeCompare(b.label)));
  return { asOf, rows: shown.map(r => ({ ...r, actions: occurrenceActions(r) })), counts: occ.counts || {}, auto: !!occ.auto };
}

/** ISO day plus `n` days, in UTC so the daylight-saving shift never moves a date. */
export function addDays(iso, n) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
  if (!m) return '';
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + n));
  return d.toISOString().slice(0, 10);
}

/* ═════════ «Cassa e anno» ═════════ */

/**
 * `cashflow/forecast` → the personal pool as rows in cents (low = p10, mid = p50, high = p90), the lowest day with its words, the first day under the buffer,
 * the assumptions and the calendar by week. `bands: false` means the engine only had the central line (low = mid = high): the screen says so.
 */
export function forecastModel(fc) {
  if (!fc || !Array.isArray(fc.pools)) return null;
  const pool = fc.pools.find(p => p.id === 'personal') || fc.pools[0];
  if (!pool || !Array.isArray(pool.series) || pool.series.length < 2) return { asOf: fc.as_of || '', empty: true };
  const rows = pool.series.map(r => ({ date: r.date, low: r.low_cents, mid: r.expected_cents, high: r.high_cents })).filter(r => isNum(r.low) && isNum(r.mid) && isNum(r.high));
  const low = pool.lowest_day || null;
  const w = pool.warning || { level: 'none' };
  const fb = pool.first_below_buffer;
  const a = fc.assumptions || {};
  return {
    asOf: fc.as_of || '', rows, bands: fc.bands !== false && num(a.paths) !== 0,
    lowest: low ? { date: low.date, mid: num(low.p50_cents), low: num(low.p10_cents) } : null,
    level: ['below_zero', 'below_buffer', 'may_dip'].includes(w.level) ? w.level : 'none',
    firstBelow: fb && fb.date ? { date: fb.date, probabilityBp: num(fb.probability_bp) } : null,
    end: pool.end ? { date: pool.end.date, mid: num(pool.end.expected_cents) } : null,
    assumptions: { paths: num(a.paths), seed: num(a.seed), historyDays: num(a.variable_history_days), horizon: num(a.horizon_days) },
    earmarked: num(fc.earmarked_cents), notes: Array.isArray(fc.notes) ? fc.notes : [], stale: Array.isArray(fc.stale) ? fc.stale : [], gaps: Array.isArray(fc.data_gaps) ? fc.data_gaps : [],
    weeks: (fc.calendar || []).map(wk => ({ start: wk.week_start, balanceAfter: num(wk.balance_after_cents), items: (wk.items || []).map(i => ({
      date: i.date, label: i.label || '', kind: i.kind || 'transfer', state: i.state || 'expected', expected: num(i.expected_cents), low: num(i.low_cents), high: num(i.high_cents), probabilityBp: num(i.probability_bp) })) })),
  };
}

/** The rows of the forecast table: every `step`-th day plus the first, the last and the lowest day (so the table never skips the one that matters). */
export function tableRows(model, step = 7) {
  if (!model || !model.rows) return [];
  const keep = new Set([model.rows[0].date, model.rows[model.rows.length - 1].date]);
  if (model.lowest) keep.add(model.lowest.date);
  return model.rows.filter((r, i) => i % step === 0 || keep.has(r.date));
}

/** `cashflow/reserves` (euros) → rows in cents, with the earmarked stock and the set-aside of this payday, the irregular buckets and their cap. */
export function reservesModel(rs) {
  if (!rs || !Array.isArray(rs.reserves)) return null;
  const t = rs.totals || {};
  return {
    rows: rs.reserves.map(r => ({ sid: r.sid, label: r.label || '', due: r.due, planned: cents(r.planned), funded: cents(r.funded), need: cents(r.need), thisPayday: cents(r.set_aside_this_payday),
      earmarked: cents(r.earmarked_so_far), perMonth: cents(r.per_month), status: ['ahead', 'on_track', 'behind'].includes(r.status) ? r.status : 'on_track', catchUp: !!r.catch_up, runway: num(r.runway_periods) })),
    buckets: (rs.buckets || []).map(b => ({ sid: b.sid, label: b.label || '', annualised: cents(b.annualised), perMonth: cents(b.per_month), reserved: !!b.reserved })),
    totals: { thisPayday: cents(t.set_aside_this_payday), earmarked: cents(t.earmarked_so_far), irregularPerMonth: cents(t.irregular_per_month), cap: cents(t.irregular_cap), overCap: !!t.over_cap },
    paydays: Array.isArray(rs.paydays) ? rs.paydays : [],
  };
}

/** What the person decides in the recurring review: the candidates not accepted yet, split into annual/semiannual and irregular; the accepted ones are listed apart. */
export function reviewModel(rec, reserves) {
  if (!rec || !Array.isArray(rec.candidates)) return null;
  const withReserve = new Set(((reserves && reserves.rows) || []).map(r => r.sid).concat(((reserves && reserves.buckets) || []).map(b => b.sid)));
  const dated = rec.candidates.map(c => ({
    sid: c.sid, label: c.display || '', cadence: c.cadence || '', kind: c.kind || '', accepted: !!c.accepted, confidenceBp: num(c.confidence_bp), driftBp: num(c.drift_bp),
    expected: num(c.range && c.range.expected_cents), low: num(c.range && c.range.low_cents), high: num(c.range && c.range.high_cents), planned: num(c.planned_cents), yearly: num(c.yearly_cents),
    month: num(c.season && c.season.month), day: num(c.season && c.season.day), next: c.next_due || '', seen: Array.isArray(c.occurrences) ? c.occurrences.length : 0, hasReserve: withReserve.has(c.sid),
  }));
  const irregular = (rec.irregular || []).map(c => ({ sid: c.sid, label: c.display || '', cadence: 'irregular', kind: c.kind || '', accepted: !!c.accepted, annualised: num(c.annualised_cents), perMonth: num(c.per_month_cents),
    seen: Array.isArray(c.occurrences) ? c.occurrences.length : 0, hasReserve: withReserve.has(c.sid) }));
  return { waiting: [...dated.filter(c => !c.accepted), ...irregular.filter(c => !c.accepted)], accepted: [...dated.filter(c => c.accepted), ...irregular.filter(c => c.accepted)] };
}

/**
 * The year of big expenses: reserves (their due date and planned amount) and accepted recurring items that are not a reserve, in the 12 months from `asOf`.
 * Months with nothing are kept at zero so the strip is a full year. Amounts in cents.
 */
export function yearModel(reserves, review, asOf) {
  const m = /^(\d{4})-(\d{2})/.exec(String(asOf || ''));
  if (!m) return null;
  const y0 = Number(m[1]), m0 = Number(m[2]) - 1;
  const months = Array.from({ length: 12 }, (_, i) => { const t = y0 * 12 + m0 + i; return { key: `${Math.floor(t / 12)}-${String((t % 12) + 1).padStart(2, '0')}`, value: 0 }; });
  const items = [];
  const put = (date, label, value, source) => {
    const k = String(date || '').slice(0, 7);
    const slot = months.find(x => x.key === k);
    if (slot && isNum(value) && value > 0) { slot.value += value; items.push({ date, label, value, source }); }
  };
  for (const r of (reserves && reserves.rows) || []) put(r.due, r.label, r.planned, 'reserve');
  const seen = new Set(((reserves && reserves.rows) || []).map(r => r.sid));
  for (const c of (review && review.accepted) || []) if (!seen.has(c.sid) && c.cadence !== 'irregular') put(c.next, c.label, c.planned, 'recurring');
  items.sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0));
  return { months, items, total: months.reduce((a, x) => a + x.value, 0) };
}

/** The person's own switches for the trend alerts (`native/plan/setting`). Quiet hours are `HH:MM`. */
export function alertsModel(setting) {
  if (!setting || typeof setting !== 'object') return null;
  const hhmm = v => (typeof v === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(v) ? v : '');
  return { on: setting.notify_trend === true, from: hhmm(setting.quiet_from) || '21:00', to: hhmm(setting.quiet_to) || '07:00' };
}

export const isHHMM = v => typeof v === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(v);

/* ═════════ account roles and own-transfer pairs ═════════ */

/** The roles an account may carry, in the server's order (an account may carry several: they are tags). */
export const ROLES = ['income', 'spending', 'shared_household', 'side_activity', 'savings', 'other'];

/**
 * `cashflow/roles` (+ the `accounts` read for the names of accounts nobody has proposed anything for) → one row per account: the roles the person
 * confirmed (tags), or ERI's suggestion with its reasons, or nothing yet. A suggestion is never applied here: it is a row the person confirms.
 */
export function rolesModel(roles, accounts) {
  if (!roles || !Array.isArray(roles.roles)) return null;
  const names = new Map(((accounts && accounts.accounts) || []).map(a => [a.id, a.name || a.id]));
  const clean = list => (Array.isArray(list) ? list.filter(r => ROLES.includes(r)) : []);
  const confirmed = roles.roles.map(r => ({ account: r.account, name: r.name || names.get(r.account) || r.account, roles: clean(r.roles).length ? clean(r.roles) : clean([r.role]), origin: r.origin || 'person', resolved: r.resolved || '' }));
  const have = new Set(confirmed.map(r => r.account));
  const suggestions = (roles.suggestions || []).filter(s => !have.has(s.account)).map(s => ({ account: s.account, name: s.name || names.get(s.account) || s.account,
    roles: clean(s.roles).length ? clean(s.roles) : clean([s.role]), confidence: num(s.confidence), reasons: Array.isArray(s.reasons) ? s.reasons.map(String) : [] }));
  const sug = new Set(suggestions.map(s => s.account));
  const open = (roles.unassigned || []).filter(a => !have.has(a) && !sug.has(a)).map(a => ({ account: a, name: names.get(a) || a }));
  const rows = [
    ...confirmed.map(r => ({ ...r, kind: 'confirmed' })),
    ...suggestions.map(s => ({ account: s.account, name: s.name, roles: [], suggested: s.roles, kind: 'suggested' })),
    ...open.map(o => ({ account: o.account, name: o.name, roles: [], kind: 'open' })),
  ].sort((a, b) => a.name.localeCompare(b.name));
  return { rows, confirmed, suggestions, open };
}

/** The strength of a suggestion in words (never colour alone): ≥ 0.85 high, ≥ 0.6 medium, else low. */
export function confidenceWord(c) { return !isNum(c) ? 'low' : c >= 0.85 ? 'high' : c >= 0.6 ? 'medium' : 'low'; }

/** The role set after ticking or unticking one role; the order is the server's, and an empty set is not a set (the caller clears instead). */
export function toggleRole(current, role, on) {
  const set = new Set((current || []).filter(r => ROLES.includes(r)));
  if (!ROLES.includes(role)) return [...set].sort((a, b) => ROLES.indexOf(a) - ROLES.indexOf(b));
  if (on) set.add(role); else set.delete(role);
  return [...set].sort((a, b) => ROLES.indexOf(a) - ROLES.indexOf(b));
}

/**
 * `cashflow/transfers` → what the person reviews: the pairs ERI made on its own (unambiguous, neutral from now on), the confirm queue (several possible legs: every
 * option, none chosen) and the pairs the person already confirmed. Amounts in cents. Nothing is paired for the person when more than one movement could be the other leg.
 */
export function pairsModel(tr) {
  if (!tr || typeof tr !== 'object') return null;
  const pair = p => ({ out: p.out, in: p.in, outName: p.out_name || '', inName: p.in_name || '', amount: cents(p.amount) ?? num(p.amount_cents), outDay: p.out_day || '', inDay: p.in_day || '', days: num(p.days), kind: p.kind || 'internal' });
  return {
    auto: (tr.pairs || []).map(pair),
    queue: (tr.queue || []).map(q => ({ amount: cents(q.amount) ?? num(q.amount_cents), truncated: !!q.truncated, options: (q.options || []).map(o => ({ out: o.out, in: o.in, days: num(o.days) })) })),
    confirmed: (tr.confirmed || []).map(c => ({ out: c.out_tx, in: c.in_tx, outName: c.out_name || '', inName: c.in_name || '', amount: cents(c.amount), outDay: c.out_day || '', inDay: c.in_day || '', kind: c.kind || 'internal' })),
    window: num(tr.window_days),
  };
}

/** `cashflow/period` → the pay period and the income streams it came from. */
export function periodModel(pr) {
  if (!pr || !pr.period) return null;
  const p = pr.period;
  return {
    start: p.start, end: p.end, daysLeft: num(p.days_left), daysTotal: num(p.days_total), basis: p.basis || '', confidence: num(p.confidence),
    streams: (pr.streams || []).map(s => ({ id: s.id, label: s.label || '', rule: s.rule || '', next: s.next || '', last: s.last || '', typical: cents(s.typical), primary: !!s.primary, occurrences: num(s.occurrences), confidence: num(s.confidence) })),
  };
}

/* ═════════ CF8 · «Ripartizione»: the Allocation of the spendable month ═════════ */

/**
 * `cashflow/allocation` → the editor's model, all in whole cents. The pool is the spendable month the server sent (`null` when it cannot be computed or the month is not the
 * current one: nothing is then compared and the reduction is not offered). A positive remainder is «unassigned» and is fine; only `over > 0` raises the banner, and its words
 * are the screen's, never the server's English sentence. A suggestion is a set of numbers to PUT INTO THE FORM: nothing here writes.
 */
export function allocationModel(a) {
  if (!a || typeof a !== 'object' || !Array.isArray(a.flexible)) return null;
  const rows = a.flexible.map(f => ({ id: String(f.id || ''), name: String(f.name || ''), target: num(f.target_cents), spent: num(f.spent_cents), available: num(f.available_cents), suggested: num(f.suggested_cents) }));
  const reduce = a.banner && Array.isArray(a.banner.choices) ? a.banner.choices.find(c => c && c.kind === 'reduce_proportionally') : null;
  const pool = num(a.pool_cents);
  return {
    month: String(a.month || ''), current: a.current === true, pool, allocated: num(a.allocated_cents) || 0, remainder: num(a.remainder_cents), unassigned: num(a.unassigned_cents),
    over: pool === null ? 0 : (num(a.over_cents) || 0), rows, hasSuggestion: pool !== null && !!a.suggestion && rows.some(r => r.suggested !== null),
    suggestionScaled: !!(a.suggestion && a.suggestion.scaled),
    // the one-tap reduction, with the plan the person sees BEFORE approving it (a row that does not move is not listed)
    reduce: reduce && pool !== null ? {
      fits: reduce.fits !== false, unfit: num(reduce.unfit_cents) || 0,
      preview: (Array.isArray(reduce.preview) ? reduce.preview : []).map(p => ({ id: String(p.id || ''), name: (rows.find(r => r.id === p.id) || {}).name || '', target: num(p.target_cents), next: num(p.new_cents) })),
    } : null,
    editable: a.current === true,
  };
}

/** The `targets` of `allocation_set` from the typed values: `{id: text}` → only the envelopes whose value is a valid amount AND differs from the current target. `null` when a typed value is invalid. */
export function allocationTargets(model, typed) {
  if (!model) return [];
  const out = [];
  for (const r of model.rows) {
    const t = typed && Object.prototype.hasOwnProperty.call(typed, r.id) ? String(typed[r.id]).trim() : '';
    if (t === '') continue;
    const c = amountToCents(t);
    if (c === null) return null;
    if (c !== r.target) out.push({ id: r.id, target_cents: c });
  }
  return out;
}

/** «12,50» or «12.5» → 1250 (whole cents; no sign, at most two decimals), else `null`. */
export function amountToCents(text) {
  const m = /^(\d{1,7})(?:[.,](\d{1,2}))?$/.exec(String(text || '').trim());
  return m ? Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0') || 0) : null;
}

/** What the form would hold if the person asked for the suggested split: `{id: 'euros'}` (never written by itself). */
export function suggestedFill(model) {
  const out = {};
  if (model && model.hasSuggestion) for (const r of model.rows) if (r.suggested !== null) out[r.id] = centsToText(r.suggested);
  return out;
}

/** Whole cents as the text of an input: `12050` → `120.50`, `12000` → `120`. */
export function centsToText(c) {
  if (!isNum(c)) return '';
  const whole = Math.trunc(c / 100), frac = Math.abs(c % 100);
  return frac ? `${whole}.${String(frac).padStart(2, '0')}` : String(whole);
}

/** The pool, the sum of the targets as typed and what would remain: the live line of the form (a typed value that is not an amount counts as the current target). */
export function allocationLive(model, typed) {
  if (!model || model.pool === null) return null;
  let sum = 0;
  for (const r of model.rows) {
    const t = typed && Object.prototype.hasOwnProperty.call(typed, r.id) ? String(typed[r.id]).trim() : '';
    const c = t === '' ? null : amountToCents(t);
    sum += c === null ? (r.target || 0) : c;
  }
  return { allocated: sum, remainder: model.pool - sum, over: Math.max(0, sum - model.pool) };
}

/* ═════════ CF9 · the monthly report and the best month ═════════ */

/**
 * `cashflow/report` → the report's model, whole cents. A month that is not `full` (the current one, or one the history does not cover) is shown as partial and never wins; the
 * best month is the server's. `share` is null when there was no income. The set-aside belongs to the current month only and is NOT part of `kept`.
 */
export function reportModel(r) {
  if (!r || typeof r !== 'object' || !Array.isArray(r.months)) return null;
  const months = r.months.map(m => ({
    month: String(m.month || ''), full: m.full === true, current: m.current === true, income: num(m.in_cents) || 0, bills: num(m.bills_cents) || 0, spending: num(m.spending_cents) || 0,
    kept: num(m.kept_cents) || 0, shareBp: num(m.recurring_share_bp), setAside: num(m.set_aside_cents),
    parts: (Array.isArray(m.by_envelope) ? m.by_envelope : []).map(p => ({ id: String(p.id || ''), name: String(p.name || ''), cents: num(p.cents) || 0 })),
  }));
  const best = r.best_month && typeof r.best_month.month === 'string' ? { month: r.best_month.month, kept: num(r.best_month.kept_cents) || 0 } : null;
  const parts = r.donut && Array.isArray(r.donut.parts) ? r.donut.parts.map(p => ({ id: String(p.id || ''), name: String(p.name || ''), cents: num(p.cents) || 0, shareBp: num(p.share_bp) })) : [];
  return {
    asOf: String(r.as_of || ''), months, best,
    donut: { total: r.donut ? (num(r.donut.total_cents) || 0) : 0, parts }, hasData: months.some(m => m.income || m.bills || m.spending),
    partial: months.filter(m => !m.full).map(m => m.month),
  };
}
