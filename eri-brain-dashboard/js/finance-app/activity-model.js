// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the pure model of the activity page (docs/dev/eri-finance-cashflow.md 23, CF15): what the server answered, shaped for the screen. Money stays in whole
 * cents until the last moment; nothing is computed here that the server did not give, and a figure it did not give (`null`) stays `null`, never a zero.
 */

export const KINDS = ['rental', 'self_employed', 'other'];
export const CATEGORY_KINDS = ['income', 'cost', 'tax_reserve', 'capital'];
export const TAX_METHODS = ['none', 'percent_of_net', 'fixed_per_period', 'computed'];
const int = v => (typeof v === 'number' && Number.isFinite(v) ? Math.trunc(v) : null);

/** `cashflow/activities` → the list, each with its categories, rules and tax rule (any of them may be absent on an older server). */
export function activitiesModel(res) {
  const list = res && Array.isArray(res.activities) ? res.activities : null;
  if (!list) return null;
  return list.filter(a => a && Number.isInteger(a.id)).map(a => ({
    id: a.id, label: String(a.label || ''), kind: KINDS.includes(a.kind) ? a.kind : 'other', closed: a.state === 'closed',
    categories: (a.categories || []).filter(c => c && c.key && CATEGORY_KINDS.includes(c.kind)).map(c => ({ key: String(c.key), kind: c.kind })),
    rules: (a.rules || []).filter(r => r && Number.isInteger(r.id)).map(r => ({ id: r.id, category: String(r.category_key || ''), priority: int(r.priority) ?? 100, text: ruleText(r.conditions) })),
    tax: { method: a.tax && TAX_METHODS.includes(a.tax.method) ? a.tax.method : 'none', rateBp: int(a.tax && a.tax.rate_bp) || 0, amountCents: int(a.tax && a.tax.amount_cents) || 0 },
  }));
}

/** A rule's condition as `{ field, value }` for the two shapes this page writes (a merchant, a word of the description); any other tree is `{ field: 'other' }`. */
export function ruleText(c) {
  if (c && typeof c === 'object') {
    if (typeof c.merchant === 'string') return { field: 'merchant', value: c.merchant };
    if (c.text && typeof c.text.contains === 'string') return { field: 'contains', value: c.text.contains };
  }
  return { field: 'other', value: '' };
}

/** The conditions the rule form sends: the server's rule engine validates them again. */
export function ruleConditions(field, value) {
  const v = String(value || '').trim();
  if (!v || v.length > 80) return null;
  if (field === 'merchant') return { merchant: v };
  if (field === 'contains') return { text: { contains: v } };
  return null;
}

/** «15,5» or «15.50» (percent) → basis points 1550; anything else (negative, text, more than two decimals, above 100) → null. Integer arithmetic only. */
export function toBasisPoints(text) {
  const m = /^(\d{1,3})(?:[.,](\d{1,2}))?$/.exec(String(text || '').trim());
  if (!m) return null;
  const bp = Number(m[1]) * 100 + Number((m[2] || '').padEnd(2, '0') || 0);
  return bp >= 1 && bp <= 10000 ? bp : null;
}

/** Basis points → «15.5» (percent) for a field. */
export function bpText(bp) {
  const n = int(bp) || 0;
  const whole = Math.trunc(n / 100), frac = n % 100;
  return frac ? `${whole}.${String(frac).padStart(2, '0').replace(/0$/, '')}` : String(whole);
}

/** `ledger` → the month rows and the year totals, in the server's order; `null` when it is not a ledger. */
export function ledgerModel(res) {
  if (!res || !Array.isArray(res.months)) return null;
  const row = m => ({ month: String(m.month), income: int(m.income_cents), cost: int(m.cost_cents), net: int(m.net_cents), capital: int(m.capital_cents), tax: int(m.tax_reserve_cents) });
  return { months: res.months.map(row), years: (res.years || []).map(y => ({ year: String(y.year), income: int(y.income_cents), cost: int(y.cost_cents), net: int(y.net_cents), capital: int(y.capital_cents), tax: int(y.tax_reserve_cents) })),
    notes: (res.notes || []).map(String), accounts: int(res.accounts) || 0 };
}

/** `plan` → the reserves and the forecast as the screen needs them; `null` when it is not a plan. */
export function planModel(res) {
  if (!res || !res.reserves || !res.forecast) return null;
  const r = res.reserves, f = res.forecast;
  return {
    categories: (r.categories || []).map(c => ({ key: String(c.key), lumpy: c.lumpy === true, total: int(c.total_cents), perMonth: int(c.per_month_cents) })),
    setAside: int(r.set_aside_per_month_cents), taxYtd: r.tax ? int(r.tax.ytd_cents) : null, taxMethod: r.tax ? String(r.tax.method) : 'none',
    avgNet: int(f.avg_net_cents), taxPerMonth: int(f.tax_per_month_cents), sweepable: int(f.sweepable_per_month_cents),
    months: (f.months || []).map(m => ({ month: String(m.month), net: int(m.net_cents), cash: int(m.cash_cents), held: int(m.held_cents), free: int(m.free_cents) })),
    notes: (f.notes || []).map(String), basisMonths: int(f.basis_months) || 0,
  };
}

/** `role-report` → per role and per activity. */
export function roleReportModel(res) {
  if (!res || !Array.isArray(res.roles)) return null;
  return { month: String(res.month || ''), roles: res.roles.map(r => ({ role: String(r.role), accounts: int(r.accounts) || 0, in: int(r.in_cents) || 0, out: int(r.out_cents) || 0, net: int(r.net_cents) || 0, transfers: int(r.transfers_cents) || 0 })),
    activities: (res.activities || []).map(a => ({ id: a.id, label: String(a.label || ''), income: int(a.income_cents) || 0, cost: int(a.cost_cents) || 0, net: int(a.net_cents) || 0 })), notes: (res.notes || []).map(String) };
}
