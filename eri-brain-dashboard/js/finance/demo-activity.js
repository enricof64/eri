// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), DEMO DATA of the activity ledger («Attività», docs/dev/eri-finance-cashflow.md 23). Pure, no imports; every name and amount is INVENTED. Shaped like the
 * answers of `cashflow/activities*` and `cashflow/role-report` (whole cents), and the writes change an in-memory copy so the screen can be tried end to end.
 * Served only on a development host (`client.js` never lets the demo in elsewhere).
 */

const fail = (status, code, msg) => Object.assign(new Error(msg), { status, code });
const MONTHS = ['2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12'];
const state = {
  next: 2,
  acts: [{ id: 1, label: 'Flat by the park', kind: 'rental', state: 'active', categories: [{ key: 'rent', kind: 'income' }, { key: 'repairs', kind: 'cost' }, { key: 'property_tax', kind: 'cost' }],
    rules: [{ id: 1, category_key: 'repairs', priority: 100, conditions: { merchant: 'plumber' } }], tax: { method: 'percent_of_net', rate_bp: 1500, amount_cents: 0 } }],
};

function ledger() {
  const months = MONTHS.map((m, i) => { const cost = i === 3 ? 60000 : 4000; return { month: m, income_cents: 90000, cost_cents: cost, net_cents: 90000 - cost, capital_cents: 0, tax_reserve_cents: Math.floor(((90000 - cost) * 1500 + 5000) / 10000), movements: 2, by_category: [] }; });
  const sum = k => months.reduce((s, r) => s + r[k], 0);
  return { activity: { id: 1, label: state.acts[0].label, kind: 'rental' }, from: '2026-07-01', to: '2026-12-11', months, accounts: 1,
    years: [{ year: '2026', income_cents: sum('income_cents'), cost_cents: sum('cost_cents'), net_cents: sum('net_cents'), capital_cents: 0, tax_reserve_cents: sum('tax_reserve_cents') }], tax_method: state.acts[0].tax.method, notes: [], unit: 'cents', estimate: true };
}

function plan() {
  return { capability: 'cashflow', unit: 'cents', estimate: true, accounts: 1, tax_method: 'percent_of_net',
    reserves: { window_months: 12, categories: [{ key: 'property_tax', total_cents: 120000, months_with_cost: 1, lumpy: true, per_month_cents: 10000 }], set_aside_per_month_cents: 10000, tax: { method: 'percent_of_net', ytd_cents: 63000 }, history_months: 6 },
    forecast: { basis_months: 6, avg_income_cents: 45000, avg_net_cents: 37500, tax_per_month_cents: 5625, reserves_per_month_cents: 10000, sweepable_per_month_cents: 31875,
      months: [{ month: '2027-01', net_cents: 37500, tax_reserve_cents: 5625, cash_cents: 537500, held_cents: 5625, free_cents: 531875 }], notes: ['less than three months of this activity\'s movements: the averages are rough'] } };
}

function roleReport() {
  return { capability: 'cashflow', unit: 'cents', month: '2026-12', roles: [
    { role: 'income', accounts: 1, in_cents: 300000, out_cents: 0, net_cents: 300000, transfers_cents: 50000, movements: 1 },
    { role: 'spending', accounts: 1, in_cents: 50000, out_cents: 180000, net_cents: -130000, transfers_cents: 0, movements: 24 },
    { role: 'side_activity', accounts: 1, in_cents: 90000, out_cents: 4000, net_cents: 86000, transfers_cents: 0, movements: 2 }],
    notes: [], activities: state.acts.map(a => ({ id: a.id, label: a.label, income_cents: 90000, cost_cents: 4000, net_cents: 86000, tax_reserve_cents: 12900 })) };
}

/** GET of a `cashflow/activities*` / `cashflow/role-report` name; `null` when the demo has no such path. */
export function activityGet(name) {
  if (name === 'cashflow/activities') return { capability: 'cashflow', activities: state.acts.map(a => JSON.parse(JSON.stringify(a))) };
  if (name === 'cashflow/role-report') return roleReport();
  const m = /^cashflow\/activities\/(\d+)\/(ledger|plan)$/.exec(name);
  if (!m) return null;
  if (!state.acts.some(a => a.id === Number(m[1]))) throw fail(404, 'finance.not_found', 'no such activity');
  return m[2] === 'ledger' ? ledger() : plan();
}

const KINDS = ['rental', 'self_employed', 'other'];
const CAT = ['income', 'cost', 'tax_reserve', 'capital'];
const find = id => { const a = state.acts.find(x => x.id === id); if (!a) throw fail(422, 'finance.invalid', 'no such activity'); return a; };

/** The writes on the in-memory copy; `undefined` for an operation that is not an activity one. */
export function activityPlan(operation, a) {
  switch (operation) {
    case 'activity_create':
      if (!a.label || !KINDS.includes(a.kind)) throw fail(422, 'finance.invalid', 'bad activity');
      if (!state.acts.some(x => x.label.toLowerCase() === String(a.label).toLowerCase())) state.acts.push({ id: state.next++, label: a.label, kind: a.kind, state: 'active', categories: [], rules: [], tax: { method: 'none', rate_bp: 0, amount_cents: 0 } });
      return { ok: true, message: 'Done' };
    case 'activity_category_set': {
      const x = find(a.activity);
      if (!CAT.includes(a.kind)) throw fail(422, 'finance.invalid', 'bad kind');
      x.categories = x.categories.filter(c => c.key !== a.key).concat([{ key: a.key, kind: a.kind }]);
      return { ok: true, message: 'Done' };
    }
    case 'activity_rule_set': {
      const x = find(a.activity);
      if (!a.conditions) throw fail(422, 'finance.invalid', 'bad rule');
      x.rules.push({ id: (x.rules.reduce((n, r) => Math.max(n, r.id), 0)) + 1, category_key: a.category_key || '', priority: 100, conditions: a.conditions });
      return { ok: true, message: 'Done' };
    }
    case 'activity_rule_clear': { const x = find(a.activity); x.rules = x.rules.filter(r => r.id !== a.rule); return { ok: true, message: 'Done' }; }
    case 'activity_tax_set': { const x = find(a.activity); x.tax = { method: a.method, rate_bp: a.rate_bp || 0, amount_cents: a.amount_cents || 0 }; return { ok: true, message: 'Done' }; }
    default: return undefined;
  }
}
