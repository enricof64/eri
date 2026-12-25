// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), DEMO DATA. A pure module with no imports: responses shaped exactly like the `finance-read-v1`
 * contract (SPEC §900), with INVENTED numbers and generic names. No account, value, merchant or person is real.
 *
 * What it is for:
 *   - trying the page without a server (development, `?finance-demo=1` on localhost) and the node tests of the screens;
 *   - a test that validates every response against `schema.json`, so the demo cannot drift from the contract.
 * It is NEVER served in production: `client.js` only lets it in on a development host (see `demoAllowed`).
 *
 * The demo provider declares the capabilities a typical wrapper has: no lots, no envelopes, no per-period movers.
 * That is deliberate: the screens must show «not available with this provider», never a zero or an empty card.
 */

import { cfGet, cfPlan, cfSettingPut } from './demo-cashflow.js';

export const TODAY = '2026-12-11';

const SRC = [{ id: 'demo', label: 'Demo', kind: 'provider', as_of: TODAY }];
const CAPS = {
  net_worth: true, history: true, allocation: true, accounts: true, positions: true, performance: true,
  movements: true, dividends: true, movers: true, goals: true, bank_feed: true,
  lots: false, envelopes: false, movers_period: false, household: true,
  statement_import: true, bank_link: true, app_writes: true, cashflow: true,
};

function meta(extra = {}) {
  return { contract_version: '1', provider: 'demo', as_of: TODAY, currency: 'EUR', sources: SRC, warnings: [], assumptions: [], capabilities: CAPS, ...extra };
}

/* A tiny deterministic generator: the same series on every run, no Math.random. */
function rng(seed) { let s = seed >>> 0; return () => { s = (Math.imul(s, 1664525) + 1013904223) >>> 0; return s / 4294967296; }; }
function hash(t) { let h = 7; for (const c of String(t)) h = (Math.imul(h, 31) + c.codePointAt(0)) >>> 0; return h; }

const PERIOD_CFG = {
  '1D': { n: 24, ch: 0.0031, vol: 0.0009, days: 1 }, '7D': { n: 28, ch: -0.0042, vol: 0.0016, days: 7 },
  '1M': { n: 30, ch: 0.0118, vol: 0.0022, days: 30 }, '3M': { n: 45, ch: 0.0204, vol: 0.003, days: 90 },
  '6M': { n: 60, ch: -0.0067, vol: 0.0038, days: 182 }, YTD: { n: 60, ch: 0.0412, vol: 0.004, days: 345 },
  '1Y': { n: 72, ch: 0.0536, vol: 0.0045, days: 365 }, ALL: { n: 90, ch: 0.198, vol: 0.006, days: 1095 },
};

function isoMinus(days) {
  const [y, m, d] = TODAY.split('-').map(Number);
  const t = new Date(Date.UTC(y, m - 1, d) - days * 86400000);
  return t.toISOString().slice(0, 10);
}

function series(key, end, cfg) {
  const r = rng(hash(key)); const n = cfg.n; const start = end / (1 + cfg.ch);
  const out = [];
  for (let i = 0; i < n; i++) {
    const t = i / (n - 1);
    out.push(Math.round((start + (end - start) * t) * (1 + (r() - 0.5) * cfg.vol * 8 * (1 - Math.abs(2 * t - 1) * 0.3)) * 100) / 100);
  }
  out[0] = Math.round(start * 100) / 100; out[n - 1] = end;
  return out;
}

/* ── the invented household ─────────────────────────────────────────────────────────────────────── */

const ACCOUNTS = [
  { id: 'a-home-a', name: 'Casa A', kind: 'other', group: 'Immobili', value: 198000, wrapper: '', institution: null },
  { id: 'a-home-b', name: 'Casa B', kind: 'other', group: 'Immobili', value: 78000, wrapper: '', institution: null },
  { id: 'a-car', name: 'Auto', kind: 'other', group: 'Altro', value: 21000, wrapper: '', institution: null },
  { id: 'a-coll', name: 'Oggetti da collezione', kind: 'other', group: 'Altro', value: 14500, wrapper: '', institution: null },
  { id: 'i1', name: 'Conto titoli 1', kind: 'investment', group: 'Conti investimento', value: 23800, cash: 1040, invested: 22760, wrapper: 'taxable', institution: 'Broker B' },
  { id: 'i2', name: 'Conto titoli 2', kind: 'investment', group: 'Conti investimento', value: 8200, cash: 200, invested: 8000, wrapper: 'taxable', institution: 'Broker C' },
  { id: 's1', name: 'Libretto 1', kind: 'savings', group: 'Risparmio', value: 9500, wrapper: '', institution: 'Banca A' },
  { id: 'c1', name: 'Conto corrente 1', kind: 'bank', group: 'Conti correnti', value: 3200, wrapper: '', institution: 'Banca A' },
  { id: 'c2', name: 'Conto corrente 2', kind: 'bank', group: 'Conti correnti', value: 1100, wrapper: '', institution: 'Banca A' },
].map(a => ({ currency: 'EUR', cash: null, invested: null, as_of: TODAY, active: true, ...a }));

const LIABILITY = { key: 'liability:Mutuo', label: 'Mutuo', kind: 'liability', value: 112500, manual: true };
const MANUAL = new Set(['a-home-a', 'a-home-b', 'a-car', 'a-coll']);
const FINANCIAL = new Set(['i1', 'i2', 's1', 'c1', 'c2']);

const sumWhere = f => ACCOUNTS.filter(f).reduce((s, a) => s + a.value, 0);
export const TOTALS = { total: sumWhere(() => true), net: sumWhere(() => true) - LIABILITY.value, financial: sumWhere(a => FINANCIAL.has(a.id)) };

const BASIS = {
  total: { includes: ['all accounts', 'real estate', 'the car and collectibles valued by hand'], excludes: ['debts are not subtracted'], source: 'Demo', as_of: TODAY, note: '' },
  net: { includes: ['the total'], excludes: ['the mortgage is subtracted'], source: 'Demo', as_of: TODAY, note: '' },
  financial: { includes: ['securities, funds, savings and cash accounts'], excludes: ['real estate', 'the car and collectibles'], source: 'Demo', as_of: TODAY, note: '' },
};

export function netWorth(period = '1M') {
  const cfg = PERIOD_CFG[period] || PERIOD_CFG['1M'];
  const assets = series('assets' + period, TOTALS.total, cfg);
  const portfolio = series('pf' + period, TOTALS.financial, cfg);
  const dates = assets.map((_, i) => isoMinus(Math.round(cfg.days * (assets.length - 1 - i) / (assets.length - 1))));
  const history = assets.map((a, i) => ({ date: dates[i], assets: a, liabilities: LIABILITY.value + Math.round((assets.length - 1 - i) * 18), net: Math.round((a - LIABILITY.value - (assets.length - 1 - i) * 18) * 100) / 100, portfolio: portfolio[i], net_contribution: null }));
  const first = history[0].assets, last = history[history.length - 1].assets;
  return {
    meta: meta({ warnings: [], assumptions: ['Manual valuations (real estate, car, collectibles) are the ones you entered.'] }),
    period,
    totals: ['total', 'net', 'financial'].map(v => ({ view: v, value: TOTALS[v], basis: BASIS[v] })),
    components: [
      ...ACCOUNTS.filter(a => a.kind === 'other' || a.kind === 'savings' || a.kind === 'investment' || a.kind === 'bank')
        .map(a => ({ key: a.id, label: a.name, kind: 'asset', value: a.value, manual: MANUAL.has(a.id) })),
      LIABILITY,
    ],
    stale: [{ label: 'Obbligazione 2031', days: 6 }],
    history,
    change_abs: Math.round((last - first) * 100) / 100,
    change_ratio: first ? (last - first) / first : null,
    contributions_in_period: null,
  };
}

export function allocation(dimension = 'asset') {
  const sets = {
    asset: [['Casa A', 'a-home-a', 198000], ['Casa B', 'a-home-b', 78000], ['Conto titoli 1', 'i1', 23800], ['Auto', 'a-car', 21000], ['Oggetti da collezione', 'a-coll', 14500], ['Altri', 'rest', 21999.99]],
    type: [['Immobili', 'real_estate', 276000], ['Fondi e ETF', 'funds', 17700], ['Liquidità', 'cash', 14100], ['Obbligazioni', 'bonds', 5980], ['Altro', 'other', 43520]],
    class: [['Reale', 'real', 311500], ['Azioni', 'equity', 20800], ['Reddito fisso', 'fixed', 14500], ['Liquidità', 'cash', 10500]],
  };
  const rows = sets[dimension] || sets.asset;
  const total = rows.reduce((s, r) => s + r[2], 0);
  return {
    meta: meta({ assumptions: ['Percentages are on the total, debts not subtracted.'] }), dimension: sets[dimension] ? dimension : 'asset', total,
    slices: rows.map(r => ({ key: r[1], label: r[0], value: r[2], ratio: r[2] / total })), coverage_ratio: 1,
    basis: { includes: ['every asset'], excludes: ['debts'], source: 'Demo', as_of: TODAY, note: '' },
  };
}

export function accounts() {
  return { meta: meta(), accounts: ACCOUNTS, basis: { includes: ['every active account'], excludes: ['closed accounts'], source: 'Demo', as_of: TODAY, note: '' } };
}

const HOLD = [
  { symbol: 'ETFG', name: 'ETF azionario globale A', quantity: 66, px: 142.73, cost: 8461.2 },
  { symbol: 'ETFE', name: 'ETF Europa C', quantity: 40, px: 105.25, cost: 4000 },
  { symbol: 'TECB', name: 'Azione tecnologia B', quantity: 15, px: 210, cost: 2403 },
  { symbol: 'OBL31', name: 'Obbligazione 2031', quantity: 6000, px: 0.9967, cost: 6007.2 },
];

export function investment(id = 'i1', period = 'ALL') {
  const acc = ACCOUNTS.find(a => a.id === id && a.kind === 'investment') || ACCOUNTS.find(a => a.id === 'i1');
  const positions = HOLD.map(h => {
    const value = Math.round(h.quantity * h.px * 100) / 100;
    return { symbol: h.symbol, name: h.name, quantity: h.quantity, value, cost: h.cost, gain: Math.round((value - h.cost) * 100) / 100, gain_ratio: (value - h.cost) / h.cost, weight: 0, currency: 'EUR', as_of: TODAY };
  });
  const total = positions.reduce((s, p) => s + p.value, 0);
  positions.forEach(p => { p.weight = p.value / total; });
  const gain = positions.reduce((s, p) => s + p.gain, 0);
  return {
    meta: meta({ assumptions: ['Returns are the provider’s, not recomputed.'] }),
    account: acc,
    basis: { includes: ['4 positions at the market price of ' + TODAY, 'the cash of the account'], excludes: ['orders not executed'], source: 'Demo', as_of: TODAY, note: '' },
    positions,
    lots: [],
    movements: [
      { id: 'm1', date: '2026-12-10', type: 'dividend', symbol: 'ETFE', quantity: null, price: null, amount: 136.3, fee: 0, currency: 'EUR', note: '' },
      { id: 'm2', date: '2026-11-20', type: 'buy', symbol: 'ETFG', quantity: 6, price: 142.4, amount: -854.4, fee: 1, currency: 'EUR', note: '' },
      { id: 'm3', date: '2026-11-20', type: 'deposit', symbol: '', quantity: null, price: null, amount: 1000, fee: 0, currency: 'EUR', note: '' },
      { id: 'm4', date: '2026-10-15', type: 'dividend', symbol: 'ETFG', quantity: null, price: null, amount: 84.2, fee: 0, currency: 'EUR', note: '' },
    ],
    dividends: [
      { date: '2026-03-12', symbol: 'ETFG', amount: 78 }, { date: '2026-06-11', symbol: 'ETFE', amount: 91.5 },
      { date: '2026-09-15', symbol: 'ETFG', amount: 84.2 }, { date: '2026-12-10', symbol: 'ETFE', amount: 136.3 },
    ],
    returns: {
      period, twr: 0.124, twr_annualised: 0.081, mwr_annualised: 0.098, twr_label: 'time-weighted', mwr_label: 'money-weighted', source: 'provider',
      unrealised_gain: Math.round(gain * 100) / 100, realised_gain: 480, dividends: 390, fees: 42, notes: [],
    },
  };
}

/* The invented December ledger of «Conto corrente 1» and «Conto corrente 2». */
const LEDGER = (() => {
  const out = []; let id = 0;
  const add = (day, description, category, amount, account = 'c1', type = amount > 0 ? 'income' : 'expense') =>
    out.push({ id: 't' + (++id), date: `2026-12-${String(day).padStart(2, '0')}`, amount, description, merchant: description, category, type, account_id: account, account_name: account === 'c1' ? 'Conto corrente 1' : 'Conto corrente 2', joint: false });
  add(1, 'Stipendio', 'Entrate', 3200); add(8, 'Rimborso spese', 'Entrate', 650);
  add(2, 'Affitto o rata casa', 'Casa', -610); add(6, 'Energia elettrica', 'Casa', -98); add(9, 'Gas', 'Casa', -112);
  [['Supermercato A', 2, -129.6], ['Supermercato B', 5, -159.4], ['Mercato', 7, -69.7], ['Panetteria', 9, -39.2], ['Supermercato A', 10, -109.1]].forEach(m => add(m[1], m[0], 'Spesa', m[2]));
  [['Carburante', 4, -58.1], ['Abbonamento trasporti', 5, -79.9], ['Parcheggio', 10, -22]].forEach(m => add(m[1], m[0], 'Trasporti', m[2]));
  [['Cinema', 6, -26.5], ['Ristorante A', 8, -50.5], ['Libreria', 11, -18]].forEach(m => add(m[1], m[0], 'Tempo libero', m[2]));
  add(3, 'Streaming video', 'Abbonamenti', -12.99); add(5, 'Archivio nel cloud', 'Abbonamenti', -2.99); add(7, 'Palestra', 'Abbonamenti', -31.02);
  [['Farmacia', 3, -26], ['Parrucchiere', 6, -34.5], ['Regalo', 9, -42.8], ['Cancelleria', 11, -12.4]].forEach(m => add(m[1], m[0], 'Altro', m[2]));
  add(4, 'Bonifico ricevuto', 'Entrate', 100, 'c2'); add(7, 'Pagamento carta', 'Spesa', -38.4, 'c2'); add(10, 'Prelievo', 'Altro', -60, 'c2');
  return out;
})();

export function ledger() { return LEDGER.slice(); }

export function bank(id = 'c1', { q = '', category = '', direction = 'all' } = {}) {
  const acc = ACCOUNTS.find(a => a.id === id && a.kind === 'bank') || ACCOUNTS.find(a => a.id === 'c1');
  const all = LEDGER.filter(t => t.account_id === acc.id);
  const needle = String(q).trim().toLowerCase();
  const rows = all.filter(t => (direction === 'in' ? t.amount > 0 : direction === 'out' ? t.amount < 0 : true) && (!category || t.category === category) &&
    (!needle || t.description.toLowerCase().includes(needle) || t.category.toLowerCase().includes(needle)));
  const byDay = new Map();
  rows.slice().sort((a, b) => (a.date < b.date ? 1 : a.date > b.date ? -1 : 0)).forEach(t => { if (!byDay.has(t.date)) byDay.set(t.date, []); byDay.get(t.date).push(t); });
  const days = [...byDay.entries()].map(([date, items]) => ({ date, total: Math.round(items.reduce((s, t) => s + t.amount, 0) * 100) / 100, items }));
  return {
    meta: meta(), account_id: acc.id, account_name: acc.name, balance: acc.value,
    basis: { includes: ['the booked balance', 'the movements of December already booked'], excludes: ['pending movements'], source: 'ERI bank feed', as_of: TODAY, note: '' },
    days, count: all.length, matched: rows.length,
    total_in: Math.round(rows.filter(t => t.amount > 0).reduce((s, t) => s + t.amount, 0) * 100) / 100,
    total_out: Math.round(-rows.filter(t => t.amount < 0).reduce((s, t) => s + t.amount, 0) * 100) / 100,
    categories: [...new Set(all.map(t => t.category))].sort(),
  };
}

/* ── the Budget: cash flow, categories, the Sankey, recurring ─────────────────────────────────────── */

const CATS = ['Casa', 'Spesa', 'Trasporti', 'Tempo libero', 'Abbonamenti', 'Altro'];
const R2 = v => Math.round(v * 100) / 100;

/** What one month looks like: December is the ledger above; the others are invented from it by a stable factor per category. */
function monthFlows(month) {
  if (month === '2026-12') {
    const by = {}; let income = 0;
    LEDGER.forEach(t => { if (t.amount > 0) income += t.amount; else by[t.category] = (by[t.category] || 0) - t.amount; });
    return { income: R2(income), by: Object.fromEntries(CATS.map(c => [c, R2(by[c] || 0)])), invested: 250 };
  }
  const dec = monthFlows('2026-12'); const r = rng(hash(month));
  const by = Object.fromEntries(CATS.map(c => [c, R2(dec.by[c] * (0.8 + r() * 0.4))]));
  return { income: R2(3200 + Math.round(r() * 6) * 100), by, invested: r() > 0.3 ? 250 : 0 };
}
const sumBy = by => R2(Object.values(by).reduce((s, v) => s + v, 0));

function monthsBetween(dal, al) {
  const out = []; let [y, m] = dal.slice(0, 7).split('-').map(Number);
  const [ey, em] = al.slice(0, 7).split('-').map(Number);
  while (y < ey || (y === ey && m <= em)) { out.push(`${y}-${String(m).padStart(2, '0')}`); m++; if (m > 12) { m = 1; y++; } }
  return out;
}
const lastDay = ym => new Date(Number(ym.slice(0, 4)), Number(ym.slice(5, 7)), 0).getDate();
const prevMonth = ym => { const [y, m] = ym.split('-').map(Number); return m === 1 ? `${y - 1}-12` : `${y}-${String(m - 1).padStart(2, '0')}`; };

function bankBasis(extra = {}) {
  return { includes: ['the bank accounts of the bank feed'], excludes: ['transfers between your own accounts', 'investments are not expenses'], source: 'ERI bank feed', as_of: TODAY, note: '', ...extra };
}

export function cashflow({ dal, al } = {}) {
  dal = dal || '2026-07-01'; al = al || '2026-12-31';
  const months = monthsBetween(dal, al).map(month => {
    const f = monthFlows(month); const expenses = sumBy(f.by);
    return { month, income: f.income, expenses, invested: f.invested, net: R2(f.income - expenses), savings_ratio: f.income ? (f.income - expenses) / f.income : null, count: 20 };
  });
  const tot = k => R2(months.reduce((s, m) => s + m[k], 0));
  return {
    meta: meta(), start: dal, end: al, income: tot('income'), expenses: tot('expenses'), invested: tot('invested'), months,
    average_income: months.length ? R2(tot('income') / months.length) : null, average_expenses: months.length ? R2(tot('expenses') / months.length) : null,
    basis: bankBasis(),
  };
}

function categoryRows(month) {
  const f = monthFlows(month); const total = sumBy(f.by); const prev = monthFlows(prevMonth(month));
  const trend = c => { const out = []; let m = month; for (let i = 0; i < 6; i++) { out.unshift(monthFlows(m).by[c]); m = prevMonth(m); } return out; };
  return CATS.map(c => ({ category: c, amount: f.by[c], ratio: total ? f.by[c] / total : 0, previous: prev.by[c], change_ratio: prev.by[c] ? (f.by[c] - prev.by[c]) / prev.by[c] : null, trend: trend(c) }))
    .filter(r => r.amount > 0).sort((a, b) => b.amount - a.amount);
}

export function categories({ dal, al } = {}) {
  dal = dal || '2026-12-01'; al = al || '2026-12-31';
  const month = dal.slice(0, 7); const rows = categoryRows(month);
  return { meta: meta(), start: dal, end: al, total: sumBy(monthFlows(month).by), previous_total: sumBy(monthFlows(prevMonth(month)).by), categories: rows, basis: bankBasis() };
}

export function sankey({ dal, al } = {}) {
  dal = dal || '2026-12-01'; al = al || '2026-12-31';
  const month = dal.slice(0, 7); const f = monthFlows(month); const spent = sumBy(f.by);
  const sources = month === '2026-12' ? [['Stipendio', 3200], ['Rimborso spese', 650], ['Bonifico ricevuto', 100]] : [['Stipendio', f.income]];
  const income = R2(sources.reduce((s, x) => s + x[1], 0));
  const nodes = [{ id: 'hub', label: 'hub', kind: 'hub' }]; const links = [];
  sources.forEach(([k, v]) => { nodes.push({ id: 'in:' + k, label: k, kind: 'income' }); links.push({ source: 'in:' + k, target: 'hub', value: v }); });
  const gap = R2(spent + f.invested - income);
  if (gap > 0) { nodes.push({ id: 'deficit', label: 'deficit', kind: 'deficit' }); links.push({ source: 'deficit', target: 'hub', value: gap }); }
  Object.entries(f.by).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1]).forEach(([k, v]) => { nodes.push({ id: 'out:' + k, label: k, kind: 'expense' }); links.push({ source: 'hub', target: 'out:' + k, value: v }); });
  if (f.invested > 0) { nodes.push({ id: 'invested', label: 'invested', kind: 'invested' }); links.push({ source: 'hub', target: 'invested', value: f.invested }); }
  const saved = R2(income - spent - f.invested);
  if (saved > 0) { nodes.push({ id: 'savings', label: 'savings', kind: 'savings' }); links.push({ source: 'hub', target: 'savings', value: saved }); }
  return { meta: meta(), start: dal, end: al, income, outflow: R2(spent + f.invested), nodes, links, basis: bankBasis() };
}

export function recurring() {
  const items = [
    ['Streaming video', 'Abbonamenti', 12.99, 'monthly', '2026-12-03', '2027-01-03'], ['Archivio nel cloud', 'Abbonamenti', 2.99, 'monthly', '2026-12-05', '2027-01-05'],
    ['Palestra', 'Abbonamenti', 31.02, 'monthly', '2026-12-07', '2027-01-07'], ['Affitto o rata casa', 'Casa', 610, 'monthly', '2026-12-02', '2027-01-02'],
    ['Assicurazione auto', 'Trasporti', 480, 'yearly', '2026-03-15', '2027-03-15'],
  ].map(([merchant, category, amount, cadence, last, next]) => ({ merchant, category, cadence, amount, fixed: true, yearly: cadence === 'yearly' ? amount : R2(amount * 12), count: cadence === 'yearly' ? 3 : 12, last, next, active: true, joint: false }));
  return { meta: meta(), items, yearly_active: R2(items.reduce((s, i) => s + i.yearly, 0)) };
}

export function budget({ month } = {}) {
  month = month || '2026-12';
  const f = monthFlows(month); const out = sumBy(f.by); const rec = recurring().items.filter(i => i.cadence === 'monthly').reduce((s, i) => s + i.amount, 0);
  return { meta: meta(), month, money_in: f.income, money_out: out, savings: R2(f.income - out), savings_ratio: f.income ? (f.income - out) / f.income : null, recurring: R2(rec), categories: categoryRows(month), envelopes: [], basis: bankBasis() };
}

export function movers() {
  const m = (symbol, name, value, ratio) => ({ symbol, name, value, change_abs: Math.round(value * ratio / (1 + ratio) * 100) / 100, change_ratio: ratio });
  return {
    meta: meta(), period: 'ALL',
    best: [m('TECB', 'Azione tecnologia B', 3150, 0.1344), m('ETFG', 'ETF azionario globale A', 9420, 0.0821), m('ETFE', 'ETF Europa C', 4210, 0.0377)],
    worst: [m('GOLD', 'Oro fisico', 2760, -0.0258), m('OBL31', 'Obbligazione 2031', 5980, -0.0112)],
  };
}

export function goals() {
  return { meta: meta(), goals: [{ name: 'Indipendenza finanziaria', target: 300000, current: 41200, progress: 41200 / 300000, target_date: '2041-01-01', achieved: false, on_track: true }] };
}

export function attention() {
  return {
    meta: meta(), cards: [
      { kind: 'consent_expiring', severity: 'alert', title: 'Bank consent expires soon', detail: 'Expires in 12 days: renew it in your bank’s app.', account_id: 'c1', since: null },
      { kind: 'stale_prices', severity: 'warn', title: 'A price is out of date', detail: 'Obbligazione 2031: last price 6 days ago.', account_id: null, since: '2026-12-05' },
      { kind: 'anomaly', severity: 'info', title: 'Unusual spending', detail: 'Casa: 180% of the average of the last 6 months.', account_id: 'c1', since: null },
    ],
  };
}

export function overview(period = '1M') {
  return { meta: meta(), net_worth: netWorth(period), goals: goals().goals, attention: attention().cards, movers: movers() };
}

/* ── the household (SPEC §911): `alice` is the person looking, `bob` already shares; the joint account needs both ─────── */

const HH = { me: false, bob: true };

function household() {
  const meShare = HH.me, bobShare = HH.bob;
  const mem = (person, is_me, shared, total, net, financial) => ({
    person, is_me, shared, waiting: false, total: shared ? total : null, net: shared ? net : null,
    financial: shared ? financial : null, as_of: shared ? TODAY : null, stale_days: shared ? 0 : null });
  const both = meShare && bobShare;
  const jointValue = 6400;
  const sum = (a, b, j) => Math.round((a * meShare + b * bobShare + j * both) * 100) / 100;
  const inc = [meShare ? 'alice' : null, bobShare ? 'bob' : null, both ? 'Joint account' : null].filter(Boolean);
  const exc = [meShare ? null : 'alice', bobShare ? null : 'bob', both ? null : 'Joint account'].filter(Boolean);
  const line = (view, value) => ({ view, value, basis: { includes: inc, excludes: exc, source: 'Shared totals of the household', as_of: TODAY, note: 'Joint accounts are counted once, only when every holder shares.' } });
  return {
    meta: meta({ provider: 'demo', capabilities: { household: true }, assumptions: ['Only totals are shared; nobody sees another adult\'s accounts, spending or categories.'] }),
    household_id: 'home', my_sharing: meShare,
    members: [mem('alice', true, meShare, 182400, 98400, 61200), mem('bob', false, bobShare, 54300, 54300, 21800)],
    totals: [line('total', sum(182400, 54300, jointValue)), line('net', sum(98400, 54300, jointValue)), line('financial', sum(61200, 21800, 0))],
    joint: [{ id: 'joint-1', name: 'Joint account', kind: 'bank', value: jointValue, holders: ['alice', 'bob'], counted: both, reason: both ? '' : 'not_all_holders_shared' }],
  };
}

/** The contract's one write, as the server would answer it (the demo keeps the switch in memory). */
export function demoPut(name, body) {
  if (name === 'plan/setting') return cfSettingPut(body);
  if (name !== 'household/consent' || !body || typeof body.include !== 'boolean') {
    const e = new Error('demo: no such write ' + name); e.status = 404; e.code = 'finance.not_found'; throw e;
  }
  HH.me = body.include;
  return household();
}

/* ── the household's shared expenses (SPEC §920): `alice` is the person looking; the state lives in memory ─────────────── */

const MEMBERS = ['alice', 'bob'];
const SP = {
  rule: { kind: 'equal', cadence: 'monthly', buckets: ['groceries', 'home', 'utilities', 'transport', 'leisure', 'other'], shares: {}, agreed: true, waiting_for: [], proposed_by: '', rev: 0, is_default: true },
  incomes: {}, next: 3, settlements: [],
  expenses: [{ id: 1, paid_by: 'alice', day: '2026-12-03', amount: 96.4, bucket: 'groceries', note: 'Weekly shop' }, { id: 2, paid_by: 'bob', day: '2026-12-05', amount: 120, bucket: 'utilities', note: 'Electricity' }],
};

function splitWeights(bucket) {
  const eq = Object.fromEntries(MEMBERS.map(m => [m, 1 / MEMBERS.length]));
  if (SP.rule.kind === 'equal') return eq;
  if (SP.rule.kind === 'by-category') { const per = SP.rule.shares[bucket]; return per ? Object.fromEntries(MEMBERS.map(m => [m, per[m] / 100])) : eq; }
  if (!MEMBERS.every(m => SP.incomes[m] > 0)) return null;
  const tot = MEMBERS.reduce((a, m) => a + SP.incomes[m], 0);
  return Object.fromEntries(MEMBERS.map(m => [m, SP.incomes[m] / tot]));
}

function householdSplit() {
  const paid = { alice: 0, bob: 0 }, owed = { alice: 0, bob: 0 };
  let computed = true;
  for (const e of SP.expenses) {
    paid[e.paid_by] += Math.round(e.amount * 100);
    const w = splitWeights(e.bucket);
    if (!w) { computed = false; break; }
    for (const m of MEMBERS) owed[m] += Math.round(e.amount * 100 * w[m]);
  }
  const net = Object.fromEntries(MEMBERS.map(m => [m, paid[m] - owed[m]]));
  const [debtor, creditor] = net.alice < 0 ? ['alice', 'bob'] : ['bob', 'alice'];
  const weights = SP.rule.kind === 'income-proportional' ? (splitWeights('') ? MEMBERS.map(m => ({ person: m, percent: Math.round(splitWeights('')[m] * 1000) / 10 })) : null)
    : SP.rule.kind === 'equal' ? MEMBERS.map(m => ({ person: m, percent: 50 })) : null;
  return {
    meta: meta({ provider: 'demo', capabilities: { household_split: true }, assumptions: ['Only expenses a payer chose to share are here; nobody sees another adult\'s accounts, spending or categories.', 'ERI records who owes whom; it never moves money.'], warnings: computed ? [] : ['An income is missing: the income-proportional rule cannot be applied yet.'] }),
    household_id: 'home', rule: JSON.parse(JSON.stringify(SP.rule)), weights,
    expenses: SP.expenses.map(e => ({ ...e, mine: e.paid_by === 'alice' })),
    balance: { id: 'demo' + SP.expenses.length + SP.settlements.length, computed, reason: computed ? '' : 'income_missing', due: false, period_start: '2026-12-01', period_end: '2026-12-31', open: SP.expenses.length,
      members: MEMBERS.map(m => ({ person: m, is_me: m === 'alice', income_declared: m in SP.incomes, paid: paid[m] / 100, owed: computed ? owed[m] / 100 : null, net: computed ? net[m] / 100 : null })),
      transfers: computed && net[creditor] > 0 ? [{ from_person: debtor, to_person: creditor, amount: net[creditor] / 100 }] : [] },
    settlements: SP.settlements.map((r, i) => ({ ...r, can_reopen: i === SP.settlements.length - 1 })).reverse(),
  };
}

/** The household's shared-expense writes as the server would answer them (SPEC §920): the new `HouseholdSplit`. */
export function demoAct(method, name, body = {}) {
  const bad = (m, status = 422) => { const e = new Error(m); e.status = status; e.code = 'finance.invalid'; throw e; };
  if (name === 'household/split/settings' && method === 'PUT') {
    SP.rule = { kind: body.kind, cadence: body.cadence || 'monthly', buckets: body.buckets || SP.rule.buckets, shares: body.shares || {}, agreed: false, waiting_for: ['bob'], proposed_by: 'alice', rev: SP.rule.rev + 1, is_default: false };
  } else if (name === 'household/split/settings/agree' && method === 'POST') {
    SP.rule.agreed = true; SP.rule.waiting_for = [];
  } else if (name === 'household/split/income' && method === 'PUT') {
    if (body.monthly === null) delete SP.incomes.alice; else if (body.monthly > 0) SP.incomes.alice = body.monthly; else bad('the income must be a positive monthly amount');
  } else if (name === 'household/common' && method === 'POST') {
    if (!(body.amount > 0) || !SP.rule.buckets.includes(body.bucket)) bad('amount or bucket: invalid');
    SP.expenses.push({ id: SP.next++, paid_by: 'alice', day: body.day, amount: body.amount, bucket: body.bucket, note: body.note || '' });
  } else if (/^household\/common\/\d+$/.test(name) && method === 'DELETE') {
    const id = Number(name.split('/').pop()), i = SP.expenses.findIndex(e => e.id === id && e.paid_by === 'alice');
    if (i < 0) bad('unknown expense'); SP.expenses.splice(i, 1);
  } else if (name === 'household/split/settle' && method === 'POST') {
    const cur = householdSplit();
    if (body.balance_id !== cur.balance.id || !cur.balance.computed || !SP.expenses.length) bad('the balance changed: read it again');
    SP.settlements.push({ id: SP.next++, created_by: 'alice', created: TODAY, period: '2026-12-01/2026-12-31', count: SP.expenses.length, transfers: cur.balance.transfers });
    SP.expenses = [];
  } else if (/^household\/split\/settle\/\d+$/.test(name) && method === 'DELETE') {
    bad('the demo does not reopen a settlement');
  } else { const e = new Error('demo: no such write ' + method + ' ' + name); e.status = 404; e.code = 'finance.not_found'; throw e; }
  return householdSplit();
}

/* ── the writes of SPEC §919: the demo «approves» at once, nothing is stored ────────────────────────── */

const APPROVALS = new Map();

/** What the server answers to a write: `202 approval_pending`. The demo's approval turns executed on the first poll. */
export function demoPost(name, body, params = {}) {
  if (name === 'plan/prepare' || name === 'plan/write') return cfPlan(name.slice(5), body && body.operation, body && body.args);
  const ok = ['statement', 'accounts', 'link/start', 'link/complete', 'sync', 'connections/remove'];
  if (!ok.includes(name)) { const e = new Error('demo: no such write ' + name); e.status = 404; e.code = 'finance.not_found'; throw e; }
  const id = (APPROVALS.size + 1).toString(16).padStart(32, '0');
  const text = { statement: 'Imported: Statement (demo): 12 new movement(s), 0 already there.', accounts: 'Added: the account is ready for statement files.',
    'link/start': 'Ready: open the bank\'s page.', 'link/complete': 'Linked: Example Bank, 2 account(s) added.',
    sync: 'Synced: 3 new movement(s), 2 bank request(s).', 'connections/remove': 'Removed: the bank feed is stopped; 1 account(s) and their movements stay.' }[name];
  APPROVALS.set(id, { id, status: 'executed', result: text, summary: text });
  const out = { status: 'approval_pending', approval_id: id };
  if (name === 'statement') out.preview = { account_name: 'Current account', format: 'csv', rows: 12, first: '2026-11-01', last: '2026-11-30', errors: 0, balance_in_file: false };
  return out;
}

/** Invented connections for the demo: one healthy, one whose consent ends soon (so the warning and «Renew» show). */
function demoConnections() {
  const at = days => new Date(Date.now() + days * 86400000).toISOString();
  const acct = (id, name, mask, behind) => ({ id, name, kind: 'bank', mask, last_data_at: new Date(Date.now() - behind * 86400000).toISOString().slice(0, 10), days_behind: behind, stale: behind > 3, budget: { used_today: 1, allowed_today: 4, state: 'ok' } });
  return { stale_days: 3, warn_days: 14, without_feed: 1, connections: [
    { ref: 'a1b2c3d4e5f6', provider: 'enable_banking', bank: 'Example Bank', institution_id: 'FR:Example Bank', country: 'FR', state: 'ok', last_ok_at: at(-0.1), last_run_at: at(-0.1), next_run_at: at(0.2), failure_streak: 0, last_error: null, paused: null,
      consent: { expires_at: at(60), days_left: 60, state: 'ok', warn_days: 14 }, stale: false, budget: { used_today: 1, allowed_today: 4, remaining: 3 }, sync: { can: true, code: '', message: '' }, accounts: [acct('demo-1', 'Current account', '•••• 1234', 1)] },
    { ref: 'f6e5d4c3b2a1', provider: 'powens', bank: 'Sample Credit', institution_id: 'FR:sample-credit', country: 'FR', state: 'ok', last_ok_at: at(-5), last_run_at: at(-0.1), next_run_at: at(0.5), failure_streak: 2, last_error: { code: 'provider_error', message: '' }, paused: null,
      consent: { expires_at: at(9), days_left: 9, state: 'expiring', warn_days: 14 }, stale: true, budget: { used_today: 4, allowed_today: 4, remaining: 0 }, sync: { can: false, code: 'daily_budget', message: '', next_allowed: null }, accounts: [acct('demo-2', 'Card', '•••• 9876', 5)] }] };
}

export function demoApproval(id) {
  const a = APPROVALS.get(id);
  if (!a) { const e = new Error('demo: unknown approval'); e.status = 404; e.code = 'approvals.not_found'; throw e; }
  return a;
}

const INSTITUTIONS = [{ id: 'XX:Example Bank', name: 'Example Bank', country: 'FR', logo_url: '', max_consent_days: 90 },
  { id: 'XX:Sample Credit', name: 'Sample Credit', country: 'FR', logo_url: '', max_consent_days: 180 }];

export function status() {
  return { enabled: true, contract_version: '1', provider: 'demo', capabilities: CAPS, periods: Object.keys(PERIOD_CFG), reason: null };
}

/**
 * The answer to a contract path, as the server would give it. `name` is what `viewPath` builds after `/v1/finance/view/`.
 * Throws an error with `status`/`code` like `api()` does, for a path the demo does not have.
 */
export function demoGet(name, params = {}) {
  const acc = /^accounts\/([^/]+)\/(investment|bank)$/.exec(name);
  if (acc) return acc[2] === 'investment' ? investment(acc[1], params.period || 'ALL') : bank(acc[1], params);
  if (/^link\/[0-9a-f]{32}$/.test(name)) return { url: ['https:', '', 'bank.example', 'consent?demo=1'].join('/'), state: 'demo-state-0001', valid_until: null };
  switch (name) {
    case 'status': return status();
    case 'overview': return overview(params.period || '1M');
    case 'net-worth': return netWorth(params.period || '1M');
    case 'allocation': return allocation(params.dimension || 'asset');
    case 'accounts': return accounts();
    case 'movers': return movers();
    case 'goals': return goals();
    case 'attention': return attention();
    case 'cashflow': return cashflow(params);
    case 'categories': return categories(params);
    case 'sankey': return sankey(params);
    case 'recurring': return recurring();
    case 'budget': return budget(params);
    case 'household': return household();
    case 'household/split': return householdSplit();
    case 'native/connections': return demoConnections();
    case 'native/institutions': return { provider: 'demo', country: String(params.country || 'FR').toUpperCase(), institutions: INSTITUTIONS };
    default: {
      const cf = cfGet(name, params);
      if (cf) return cf;
      const e = new Error('demo: no such path ' + name); e.status = 404; e.code = 'finance.not_found'; throw e;
    }
  }
}
