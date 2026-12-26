// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (new web UI), the data adapters: pure functions from the responses of the read contract
 * (`/v1/finance/view/*`, see finance/contract.js) to the small models the screens draw. No DOM, no I/O.
 *
 * Rule of the whole module: a missing number is `null`, never zero, and a part the server does not provide is
 * reported as missing (`null` / empty list) so the screen can say "not available yet" instead of drawing a lie.
 */
import { totalFor, seriesFor, seriesChange, groupAccounts, liabilitiesOf } from '../finance/contract.js';
import { foldSlices } from './chart.js';

const isNum = v => typeof v === 'number' && Number.isFinite(v);

/** Month key ("2026-12") of an ISO day. */
export const monthOf = iso => String(iso || '').slice(0, 7);

/** The `dal`/`al` window of the last `n` months ending at the month of `asOf` (inclusive). */
export function lastMonthsRange(asOf, n = 6) {
  const m = /^(\d{4})-(\d{2})/.exec(String(asOf || ''));
  if (!m) return null;
  const end = Number(m[1]) * 12 + Number(m[2]) - 1;
  const start = end - (n - 1);
  const ym = i => `${Math.floor(i / 12)}-${String((i % 12) + 1).padStart(2, '0')}`;
  const last = new Date(Number(m[1]), Number(m[2]), 0).getDate();
  return { dal: `${ym(start)}-01`, al: `${ym(end)}-${String(last).padStart(2, '0')}`, month: ym(end) };
}

/** The headline of the overview for one view (`total` | `net` | `financial`): value, series, change, composition. */
export function headline(netWorth, view = 'total') {
  const line = totalFor(netWorth, view) || totalFor(netWorth, 'total');
  if (!line) return null;
  const v = line.view;
  const points = seriesFor(netWorth, v);
  const change = seriesChange(points);
  const comps = (netWorth.components || []).filter(c => c.kind !== 'liability' && isNum(c.value));
  const debts = liabilitiesOf(netWorth).filter(c => isNum(c.value));
  return {
    view: v,
    value: isNum(line.value) ? line.value : null,
    basis: line.basis || null,
    points,
    change,                                           // { abs, ratio } over the displayed range, or null
    from: points.length ? points[0].date : null,
    to: points.length ? points[points.length - 1].date : null,
    assets: comps.reduce((s, c) => s + c.value, 0),
    liabilities: debts.reduce((s, c) => s + c.value, 0),
    hasLiabilities: debts.length > 0,
    stale: netWorth.stale || [],
    manualShare: comps.length ? comps.filter(c => c.manual).reduce((s, c) => s + c.value, 0) / (comps.reduce((s, c) => s + c.value, 0) || 1) : null,
  };
}

/** The allocation as donut/table rows: at most `keep` slices, the rest folded into «other»; ratios are of the total. */
export function allocationRows(alloc, keep, otherLabel) {
  if (!alloc || !Array.isArray(alloc.slices)) return null;
  const total = isNum(alloc.total) ? alloc.total : alloc.slices.reduce((s, x) => s + (x.value || 0), 0);
  const rows = foldSlices(alloc.slices.map(s => ({ ...s, ratio: isNum(s.ratio) ? s.ratio : total ? s.value / total : 0 })), keep, otherLabel);
  return { total, rows, coverage: isNum(alloc.coverage_ratio) ? alloc.coverage_ratio : null, dimension: alloc.dimension };
}

/** Months of the cash flow for the bar chart (oldest first, at most `n`), plus the savings-rate series (derivable client-side). */
export function cashflowModel(cf, n = 6) {
  if (!cf || !Array.isArray(cf.months) || !cf.months.length) return null;
  const months = cf.months.slice(-n).map(m => ({
    month: m.month, income: isNum(m.income) ? m.income : null, expenses: isNum(m.expenses) ? m.expenses : null,
    invested: isNum(m.invested) ? m.invested : null,
    rate: isNum(m.savings_ratio) ? m.savings_ratio : (isNum(m.income) && m.income > 0 && isNum(m.expenses) ? (m.income - m.expenses) / m.income : null),
  }));
  const rates = months.map(m => m.rate).filter(isNum);
  const last = months[months.length - 1];
  const earlier = months.slice(0, -1).map(m => m.rate).filter(isNum);
  return {
    months, last,
    averageRate: rates.length ? rates.reduce((a, b) => a + b, 0) / rates.length : null,
    earlierRate: earlier.length ? earlier.reduce((a, b) => a + b, 0) / earlier.length : null,
    income: isNum(cf.income) ? cf.income : null, expenses: isNum(cf.expenses) ? cf.expenses : null,
  };
}

/**
 * "What changed" cards, computed client-side from what the server already returned. Each card is
 * `{ id, tone: 'up'|'dn'|'flat'|'warn'|'info', key, nums }`; the screen writes the sentence from `key` and formats `nums`
 * (money, ratio) itself, so hide-amounts and the language are applied in one place. Missing inputs give no card.
 */
export function whatChanged({ head, cash, categories, movers, attention, periodMsg }) {
  const cards = [];
  if (head && head.change) {
    const { abs, ratio } = head.change;
    cards.push({ id: 'networth', tone: abs > 0 ? 'up' : abs < 0 ? 'dn' : 'flat', key: 'networth', nums: { abs, ratio, from: head.from, to: head.to, periodMsg } });
  }
  if (cash && cash.last && isNum(cash.last.rate)) {
    const delta = isNum(cash.earlierRate) ? cash.last.rate - cash.earlierRate : null;
    cards.push({ id: 'saving', tone: delta === null ? 'info' : delta > 0.005 ? 'up' : delta < -0.005 ? 'dn' : 'flat', key: 'saving', nums: { rate: cash.last.rate, delta, month: cash.last.month } });
  }
  const cats = (categories && categories.categories) || [];
  const up = cats.filter(c => isNum(c.change_ratio) && isNum(c.amount) && c.amount > 0 && isNum(c.previous) && c.previous > 0 && c.change_ratio > 0.1)
    .sort((a, b) => (b.amount - b.previous) - (a.amount - a.previous))[0];
  if (up) cards.push({ id: 'category', tone: 'warn', key: 'category', nums: { category: up.category, amount: up.amount, previous: up.previous, ratio: up.change_ratio } });
  const best = movers && movers.best && movers.best[0];
  const worst = movers && movers.worst && movers.worst[0];
  if (best && isNum(best.change_ratio) && best.change_ratio > 0) cards.push({ id: 'best', tone: 'up', key: 'best', nums: { name: best.name || best.symbol, ratio: best.change_ratio, abs: isNum(best.change_abs) ? best.change_abs : null } });
  if (worst && isNum(worst.change_ratio) && worst.change_ratio < 0) cards.push({ id: 'worst', tone: 'dn', key: 'worst', nums: { name: worst.name || worst.symbol, ratio: worst.change_ratio, abs: isNum(worst.change_abs) ? worst.change_abs : null } });
  // the server's own attention card about stale prices already says it: no second card for the same thing
  const serverSaysStale = (attention || []).some(a => a.kind === 'stale_prices');
  if (!serverSaysStale && head && head.stale && head.stale.length) cards.push({ id: 'stale', tone: 'warn', key: 'stale', nums: { count: head.stale.length, maxDays: Math.max(...head.stale.map(s => s.days || 0)) } });
  for (const a of (attention || []).slice(0, 3)) cards.push({ id: 'att-' + (a.kind || cards.length), tone: a.severity === 'alert' ? 'dn' : a.severity === 'warn' ? 'warn' : 'info', key: 'attention', nums: { title: a.title || '', detail: a.detail || '', account: a.account_id || '' } });
  return cards;
}

/** The accounts grouped for the list, each group with its total; inactive accounts are dropped (contract `groupAccounts`). */
export function accountGroups(accounts) {
  return groupAccounts((accounts && accounts.accounts) || []);
}

/** An account's route: investment accounts open the holdings view, bank/savings the ledger, the others have no detail. */
export function accountKind(a) {
  return a.kind === 'investment' ? 'investment' : (a.kind === 'bank' || a.kind === 'savings') ? 'bank' : 'other';
}

/**
 * Every position of every investment account as one list: same symbol in two accounts is ONE holding with the accounts listed.
 * `investments`: [investment response of the contract]. Weights are recomputed over the whole list.
 */
export function holdingsFrom(investments) {
  const by = new Map();
  for (const inv of investments || []) {
    const acc = inv && inv.account;
    for (const p of (inv && inv.positions) || []) {
      const key = String(p.symbol || p.name);
      const h = by.get(key) || { symbol: p.symbol || '', name: p.name || p.symbol, quantity: 0, value: 0, cost: 0, hasCost: true, accounts: [], currency: p.currency || 'EUR', as_of: p.as_of || null };
      h.quantity += isNum(p.quantity) ? p.quantity : 0;
      h.value += isNum(p.value) ? p.value : 0;
      if (isNum(p.cost)) h.cost += p.cost; else h.hasCost = false;
      if (acc && !h.accounts.some(a => a.id === acc.id)) h.accounts.push({ id: acc.id, name: acc.name });
      if (p.as_of && (!h.as_of || p.as_of > h.as_of)) h.as_of = p.as_of;
      by.set(key, h);
    }
  }
  const list = [...by.values()];
  const total = list.reduce((s, h) => s + h.value, 0);
  return list.map(h => ({
    ...h,
    cost: h.hasCost ? h.cost : null,
    gain: h.hasCost ? h.value - h.cost : null,
    gain_ratio: h.hasCost && h.cost > 0 ? (h.value - h.cost) / h.cost : null,
    weight: total > 0 ? h.value / total : null,
  })).sort((a, b) => b.value - a.value);
}

/** Concentration: the share of the largest holding and of the top three, over the invested total. */
export function concentration(list) {
  const total = (list || []).reduce((s, h) => s + h.value, 0);
  if (!(total > 0)) return null;
  const sorted = list.slice().sort((a, b) => b.value - a.value);
  const top1 = sorted[0].value / total;
  const top3 = sorted.slice(0, 3).reduce((s, h) => s + h.value, 0) / total;
  return { top1, top3, name: sorted[0].name, total };
}

/** Sort rows by a key; null values always go last, whatever the direction. */
export function sortBy(rows, key, dir = 'desc') {
  const sgn = dir === 'asc' ? 1 : -1;
  return rows.slice().sort((a, b) => {
    const x = a[key], y = b[key];
    if (x === null || x === undefined) return (y === null || y === undefined) ? 0 : 1;
    if (y === null || y === undefined) return -1;
    return typeof x === 'string' ? sgn * x.localeCompare(y) : sgn * (x - y);
  });
}

/** The ledger of a bank response as a flat list (newest first), each row keeping its day. */
export function flattenLedger(bank) {
  return ((bank && bank.days) || []).flatMap(d => (d.items || []).map(t => ({ ...t, day: d.date })));
}

/** The family overview: one line per member (null totals mean "does not share": the screen writes a dash and the note). */
export function familyModel(household) {
  if (!household || !Array.isArray(household.members)) return null;
  const line = v => (household.totals || []).find(l => l.view === v) || null;
  return {
    members: household.members.map(m => ({ person: m.person, isMe: !!m.is_me, shared: !!m.shared, total: isNum(m.total) ? m.total : null, net: isNum(m.net) ? m.net : null, financial: isNum(m.financial) ? m.financial : null, asOf: m.as_of || null })),
    totals: { total: line('total'), net: line('net'), financial: line('financial') },
    joint: (household.joint || []).map(j => ({ id: j.id, name: j.name, value: isNum(j.value) ? j.value : null, counted: !!j.counted, reason: j.reason || '' })),
    mySharing: !!household.my_sharing,
  };
}
