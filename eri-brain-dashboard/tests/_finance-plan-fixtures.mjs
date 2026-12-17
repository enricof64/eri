// SPDX-License-Identifier: MPL-2.0
// INVENTED data for the plan screens (SPEC 943, B6): shapes copied from the server's routes, names and amounts made up.
export const budget = { meta: { provider: 'native', as_of: '2026-12-15', currency: 'EUR', capabilities: {} }, month: '2026-12', money_in: 3000, money_out: 1200, savings: 1800, savings_ratio: 0.6, recurring: 90, categories: [], envelopes: [], basis: {} };

export const envelopes = {
  month: '2026-12',
  envelopes: [
    { id: 'e1', name: 'Groceries', kind: 'flexible', target: 400, carried_in: 50, spent: 230, available: 220, pace: 0.0, projected: 410, rollover: 'carry', category_ids: ['groceries'], remaining_ratio: 0.49 },
    { id: 'e2', name: 'Eating out <b>', kind: 'flexible', target: 100, carried_in: 0, spent: 140, available: -40, pace: 0.55, projected: 260, rollover: 'none', category_ids: ['dining'], remaining_ratio: -0.4 },
    { id: 'e3', name: 'Rent', kind: 'fixed', target: 800, carried_in: 0, spent: 0, available: 800, pace: -0.5, projected: 800, rollover: 'none', category_ids: ['rent'], remaining_ratio: 1 },
  ],
  suggested: [{ category: 'Leisure', suggested: 120, current: null }],
  basis: ['spent = net outflows of the limit categories; linked transfers excluded'],
};

const days = Array.from({ length: 31 }, (_, i) => {
  const d = i + 1, spent = d === 3 ? 8000 : d === 10 ? 2500 : d % 7 === 0 ? 1200 : 0;
  return { day: `2026-12-${String(d).padStart(2, '0')}`, spent, count: spent ? 2 : 0, weekday: (1 + i) % 7 };   // 1 Dec 2026 is a Tuesday: column 1
});
export const daily = { month: '2026-12', week_start: 1, first_column: 1, days, total: days.reduce((a, d) => a + d.spent, 0), max: 8000, empty_days: days.filter(d => !d.count).length, basis: 'booked outflows of the month; linked transfers between own accounts excluded' };

export const waterfall = {
  month: '2026-12', income: 300000, remaining: 50000,
  steps: [{ id: 'income', cents: 300000 }, { id: 'fixed', cents: -80000 }, { id: 'recurring', cents: -9000 }, { id: 'variable', label: 'Groceries', cents: -40000 },
    { id: 'variable', label: 'other', cents: -21000 }, { id: 'invested', cents: -100000 }, { id: 'remaining', cents: 50000 }],
  basis: 'booked movements of the month; linked transfers excluded',
};

const leg = (id, day, amount, account, description) => ({ id, day, amount, account, description });
export const transfers = {
  basis: 'pairs of movements of your own accounts',
  auto_link: false, offer_auto_link: true,
  linked: [{ id: 7, status: 'linked', kind: 'internal', score: 0.95, decided_by: 'engine', amount: '100.00', out_day: '2026-12-03', in_day: '2026-12-04', out_account: 'Everyday', in_account: 'Savings', one_sided: false, fee: null, reason: [] }],
  recent_undone: [],
  queue: [{ why: 'review', options: [[{ out: leg('t1', '2026-12-08', '-250.00', 'Everyday', 'Move'), in: leg('t2', '2026-12-09', '250.00', 'Savings', 'Move in'), score: 0.72, kind: 'internal', reason: [], fee: '1.50' }]] }],
  rules: [{ id: 3, from: 'Everyday', to: 'Savings', text: 'monthly move', amount: '100.00', cadence: 'monthly', kind: 'internal', review_only: false }],
  unallocated_card_settlements: [leg('t9', '2026-12-05', '-60.00', 'Everyday', 'Card settlement')],
  counts: { linked: 1, queue: 1, rules: 1, stale: 0 },
};

export const subs = {
  as_of: '2026-12-15',
  items: [
    { sid: 's1', name: 'Streamly', merchant: 'Streamly', kind: 'streaming', cadence: 'monthly', amount: 12.99, yearly: 155.88, direction: 'out', next_due: '2026-12-20', state: 'active', tier: 'active', price_history: [['2026-09-20', 9.99], ['2026-10-20', 9.99], ['2026-11-20', 12.99]] },
    { sid: 's2', name: 'Cloudbox', merchant: 'Cloudbox', kind: 'storage', cadence: 'annual', amount: 60, yearly: 60, direction: 'out', next_due: '2026-12-20', state: 'active', tier: 'active', price_history: [['2025-12-20', 60]] },
  ],
  maybe: [{ sid: 's3', name: 'Gymfit', cadence: 'monthly', amount: 30, yearly: 360, direction: 'out', tier: 'maybe', state: 'active', price_history: [] }],
  income: [], profiles: [], optimisation: null,
  events: [{ kind: 'price_up', sid: 's1', basis: 'Streamly: last charge differs from the median of the previous ones', from: 9.99, to: 12.99 }],
  yearly_total: 215.88, basis: 'Detected from the booked payments of your accounts.',
};

export const afford = {
  verdict: 'tight', text: 'Tight.', notices: ['Some data is older than 3 days (Everyday): the answer may be out of date.'], missing: [], assumptions: [],
  horizon: '2026-12-31', after: 12000, safe_to_spend: 62000, as_of: '2026-12-15', reserve: 0, envelope: null,
  steps: [
    { term: 'L', label: 'liquidity', cents: 150000 }, { term: 'B', label: 'buffer', cents: -50000 }, { term: 'R', label: 'recurring', cents: -9000 },
    { term: 'E', label: 'limits', cents: -20000 }, { term: 'V', label: 'variable', cents: -9000 }, { term: 'C', label: 'cards', cents: 0 },
    { term: 'safe', label: 'safe', cents: 62000 }, { term: 'X', label: 'the amount', cents: -50000 }, { term: 'after', label: 'after', cents: 12000 },
  ],
};

export const dayMov = { day: '2026-12-03', items: [
  { id: 'm1', amount_cents: 5000, description: 'Market <i>stall</i>', category: 'groceries', account: 'Everyday' },
  { id: 'm2', amount_cents: 3000, description: 'Bakery', category: null, account: 'Everyday' }], total: 8000, count: 2,
  basis: 'booked outflows of the day; linked transfers between own accounts excluded' };

export const envelopesRoll = { ...envelopes, envelopes: [
  ...envelopes.envelopes,
  { id: 'e4', name: 'Holiday fund', kind: 'flexible', target: 100, carried_in: -30, spent: 20, available: 50, pace: 0.1, projected: 80, rollover: 'cap', category_ids: ['travel'], remaining_ratio: 0.7 }] };
