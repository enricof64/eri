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
    sid: r.sid, label: label.get(r.sid) || '', cls: REG_CLASSES.includes(r.class) ? r.class : 'new', n: num(r.n), driftBp: num(r.drift_bp), rises: num(r.rises) || 0,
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
