// SPDX-License-Identifier: MPL-2.0
/**
 * ERI Finance (web), the client's side of the neutral read contract (SPEC §900, `finance-read-v1`).
 * A pure module with no imports: the paths, the error classes and the small selectors every screen shares.
 *
 * The screens call ONLY `/v1/finance/view/*` (brain-assist, same-origin through nginx as `/assist/v1/...`); behind
 * it an adapter (Wealthfolio today) supplies the numbers. Nothing here knows a vendor.
 */

export const PERIODS = ['1D', '7D', '1M', '3M', '6M', 'YTD', '1Y', 'ALL'];
export const NW_VIEWS = ['total', 'net', 'financial'];
export const ALLOC_DIMS = ['asset', 'type', 'class'];

/** The contract's read paths, and the query keys each one lets through (brain-assist drops the others). */
const ALLOWED = {
  status: [],
  overview: ['period'],
  'net-worth': ['period'],
  allocation: ['dimension'],
  accounts: [],
  movers: ['period'],
  goals: [],
  attention: [],
  cashflow: ['dal', 'al', 'ambito'],
  categories: ['dal', 'al', 'ambito'],
  sankey: ['dal', 'al', 'ambito'],
  recurring: ['ambito'],
  budget: ['month', 'ambito'],
  household: [],
  'native/institutions': ['country'],
  'native/connections': [],        // the Connections section of the Data tab: the state of each bank feed (read only, no secret, masked accounts)
  'household/split': [],
  assets: ['category', 'status'],   // SPEC 922 slice 1: present only where the server answers `capabilities.assets`
  liabilities: [],
  // SPEC 943 (B6): the plan layer's reads, each answered only where its capability is declared (404 otherwise: the page never asks)
  envelopes: ['month'],
  transfers: [],
  subscriptions: ['state'],
  'daily-spend': ['month'],
  'daily-spend/day': ['day'],     // the movements behind one heatmap cell
  waterfall: ['month'],
  affordability: ['amount', 'date', 'category', 'with_income'],
  // docs/dev/eri-finance-cashflow.md: the cash-flow layer (hidden behind flags; each answers 404 while its part is off), and the person's own switches
  'cashflow/status': [],
  'cashflow/spendable': [],
  'cashflow/forecast': ['days'],
  'cashflow/reserves': [],
  'cashflow/recurring': [],
  'cashflow/occurrences': [],
  'cashflow/roles': [],
  'cashflow/transfers': [],
  'cashflow/period': [],
  'cashflow/activities': [],
  'cashflow/role-report': ['month'],
  'cashflow/allocation': ['month'],    // CF8: the Allocation of the spendable month
  'cashflow/report': ['months'],       // CF9: the monthly report and the best month
  'native/plan/setting': [],
  'native/portfolio/status': [],       // where the person's investments are read from, and whether the switch is possible (404 while the portfolio is off)
  'books/classification': [],          // the review queue of the person's categories (404 while the books are off)
};
/** The one write of the contract (SPEC §911): the person's own sharing switch for the household. */
export const WRITES = { 'household/consent': [], 'plan/setting': [] };   // plan/setting: the person's own auto-link switch (SPEC 943.5.7)
/** The writes of SPEC §919 (statement upload, bank link, an account with no feed): each answers `202 approval_pending` and waits for the phone. */
export const POSTS = { statement: ['account', 'format', 'filename'], accounts: [], 'link/start': [], 'link/complete': [], sync: [], 'connections/remove': [], 'plan/prepare': [], 'plan/write': [], 'books/prepare': [], 'books/write': [] };   // plan/*: SPEC 943.11, the person's own screen edits (prepare freezes a revision, write applies it)
/** The approval ids are 32 hex characters; the bank's consent address of an approved link is read once at `link/<id>`. */
/** The household's shared-expense writes (SPEC §920): who calls them is the signed caller; ids are plain integers. */
const SPLIT_WRITE = /^household\/(split\/settings|split\/settings\/agree|split\/income|common|split\/settle|common\/[0-9]{1,9}|split\/settle\/[0-9]{1,9})$/;
/** SPEC 922.8: the person's own direct edits of their assets (the agent asks a card instead). */
const ASSET_WRITE = /^assets\/(prepare|write)$/;
const ASSET_PARTS = { valuations: [], profitability: ['from', 'to'], return: [], transactions: ['confirmed'], documents: [], stake: [], 'shareholder-loans': [] };
const LINK_ADDRESS = /^link\/([0-9a-f]{32})$/;
const ACCOUNT_PARTS = { investment: ['period'], bank: ['q', 'category', 'direction', 'dal', 'al', 'limit', 'offset'] };

/**
 * `/v1/finance/view/<name>?k=v`. `name` is `overview`, `net-worth`, … or `accounts/<id>/investment|bank`.
 * Unknown names throw (a typo must not become a silent 404); unknown query keys are dropped, empty values too.
 */
export function viewPath(name, params = {}) {
  let keys;
  let path = String(name || '');
  if (Object.prototype.hasOwnProperty.call(WRITES, path)) return '/v1/finance/view/' + path;
  if (SPLIT_WRITE.test(path)) return '/v1/finance/view/' + path;
  if (LINK_ADDRESS.test(path)) return '/v1/finance/view/' + path;
  if (ASSET_WRITE.test(path)) return '/v1/finance/view/' + path;
  const sub = /^assets\/([^/]+)\/(valuations|profitability|return|transactions|documents|stake|shareholder-loans)$/.exec(path);
  if (sub) {                                                // SPEC 922: the ERI store's reads of one asset
    const keys = ASSET_PARTS[sub[2]];
    const q = keys.filter(k => params[k] !== undefined && params[k] !== null && params[k] !== '').map(k => `${encodeURIComponent(k)}=${encodeURIComponent(String(params[k]))}`);
    return `/v1/finance/view/assets/${encodeURIComponent(decodeURIComponent(sub[1]))}/${sub[2]}` + (q.length ? '?' + q.join('&') : '');
  }
  const act = /^cashflow\/activities\/([0-9]{1,9})\/(ledger|plan)$/.exec(path);          // CF14/CF15: the books of one side activity
  if (act) {
    const q = ['months', 'to'].filter(k => params[k] !== undefined && params[k] !== null && params[k] !== '').map(k => `${k}=${encodeURIComponent(String(params[k]))}`);
    return `/v1/finance/view/cashflow/activities/${act[1]}/${act[2]}` + (q.length ? '?' + q.join('&') : '');
  }
  if (path === 'entities') return '/v1/finance/view/entities';                    // SPEC 926: participations and companies (capability `entities`)
  const ent = /^entities\/([^/]+)(\/(register|accounts))?$/.exec(path);
  if (ent) return '/v1/finance/view/entities/' + encodeURIComponent(decodeURIComponent(ent[1])) + (ent[3] ? '/' + ent[3] : '');
  if (path === 'assets/providers') {
    const q = ['category', 'asset'].filter(k => params[k]).map(k => `${k}=${encodeURIComponent(String(params[k]))}`);
    return '/v1/finance/view/assets/providers' + (q.length ? '?' + q.join('&') : '');
  }
  if (path === 'assets/resolve') return '/v1/finance/view/assets/resolve' + (params.ids ? '?ids=' + encodeURIComponent(String(params.ids)) : '');
  if (path === 'assets/reconciliation') return '/v1/finance/view/assets/reconciliation' + (params.asset ? '?asset=' + encodeURIComponent(String(params.asset)) : '');
  const one = /^assets\/([^/]+)$/.exec(path);
  if (one) return '/v1/finance/view/assets/' + encodeURIComponent(decodeURIComponent(one[1]));
  const acc = /^accounts\/([^/]+)\/(investment|bank)$/.exec(path);
  if (acc) {
    keys = ACCOUNT_PARTS[acc[2]];
    path = `accounts/${encodeURIComponent(decodeURIComponent(acc[1]))}/${acc[2]}`;
  } else if (Object.prototype.hasOwnProperty.call(ALLOWED, path)) {
    keys = ALLOWED[path];                 // `accounts` is a read AND a write (the same path, another method): the read's keys are none
  } else if (Object.prototype.hasOwnProperty.call(POSTS, path)) {
    keys = POSTS[path];
  } else {
    throw new Error('finance view: unknown path ' + path);
  }
  const q = [];
  for (const k of keys) {
    const v = params[k];
    if (v === undefined || v === null || v === '') continue;
    q.push(`${encodeURIComponent(k)}=${encodeURIComponent(String(v))}`);
  }
  return '/v1/finance/view/' + path + (q.length ? '?' + q.join('&') : '');
}

/**
 * What an error means for the screen. The server's stable codes (SPEC §900.1) first, the HTTP status as a fallback:
 * the wording of a message is never read.
 *   disabled    · the switch is off (404 finance.view_disabled): the page shows the quiet empty state / the legacy view
 *   not_linked  · no provider linked for this person (409 finance.not_linked)
 *   no_bank     · no bank accounts in the operator's scope file (409 finance.no_bank_accounts)
 *   unavailable · the contract exists but this provider cannot supply it (501 finance.unavailable)
 *   provider    · the provider answered badly (502), timeout (504): retry
 *   error       · anything else
 */
export function classifyError(e) {
  const code = String((e && e.code) || '');
  const status = Number(e && e.status) || 0;
  if (code === 'finance.view_disabled') return 'disabled';
  if (code === 'finance.not_linked') return 'not_linked';
  if (code === 'finance.no_bank_accounts') return 'no_bank';
  if (code === 'finance.unavailable' || status === 501) return 'unavailable';
  if (code === 'finance.timeout' || status === 504) return 'timeout';
  if (code === 'finance.provider_error' || status === 502) return 'provider';
  if (code === 'finance.not_found' || code === 'finance.asset_not_found') return 'not_found';
  if (code === 'finance.asset_disabled' || code === 'finance.entity_disabled') return 'disabled';
  if (code === 'finance.entity_not_found') return 'not_found';
  if (status === 404) return 'disabled';
  return 'error';
}

/** A capability the adapter declared (`meta.capabilities`); absent means false. */
export function can(meta, key) {
  return !!(meta && meta.capabilities && meta.capabilities[key] === true);
}

/** The `TotalLine` of a net-worth view (`total` | `net` | `financial`), or null. */
export function totalFor(netWorth, view) {
  const lines = (netWorth && netWorth.totals) || [];
  return lines.find(l => l.view === view) || null;
}

/**
 * The history as `{date, value}` for a view. `total` is the assets, `net` the assets minus the liabilities,
 * `financial` the portfolio; a point without a value for that view is dropped (never zero-filled).
 */
export function seriesFor(netWorth, view) {
  const key = view === 'net' ? 'net' : view === 'financial' ? 'portfolio' : 'assets';
  return ((netWorth && netWorth.history) || [])
    .filter(p => typeof p[key] === 'number' && Number.isFinite(p[key]))
    .map(p => ({ date: p.date, value: p[key] }));
}

/** Change of a series over its own span: `{abs, ratio}` or null with fewer than two points (or a zero start). */
export function seriesChange(points) {
  if (!points || points.length < 2) return null;
  const a = points[0].value, b = points[points.length - 1].value;
  return { abs: b - a, ratio: a !== 0 ? (b - a) / Math.abs(a) : null };
}

/** The accounts grouped by their `group` (the provider's label), keeping the provider's order. Liabilities are not accounts here. */
export function groupAccounts(accounts) {
  const order = [];
  const by = new Map();
  for (const a of accounts || []) {
    if (a.active === false) continue;
    const g = a.group || '';
    if (!by.has(g)) { by.set(g, []); order.push(g); }
    by.get(g).push(a);
  }
  const val = a => Number(a.value) || 0;
  const groups = order.map(g => ({ group: g, accounts: by.get(g).slice().sort((x, y) => val(y) - val(x)), total: by.get(g).reduce((s, a) => s + val(a), 0) }));
  // biggest institution first; accounts without one go last
  return groups.sort((x, y) => (x.group === '') - (y.group === '') || y.total - x.total);
}

/** The liabilities of a net-worth response (components of kind `liability`), as positive amounts owed. */
export function liabilitiesOf(netWorth) {
  return ((netWorth && netWorth.components) || []).filter(c => c.kind === 'liability');
}
