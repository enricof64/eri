## 902. ERI Finance on the web: Today, Portfolio and the two account details (2026-12-13, branch `feat/web-finance-today`)

The first screens of ERI Finance, in the web client (`mem0-dashboard`), on top of the neutral read contract of §900. One UI, one contract, two
backends: the page calls only `/v1/finance/view/*`; the wrapper adapter (Wealthfolio) is what answers today. The desktop app (Tauri) loads these
pages from the server, so it inherits them with the next image. Design: `docs/design/2026-12-finance-evolution.md` §17-§20. This step is
**step A** (Today, Portfolio, the investment and bank account details); **step B** is the Budget (cash flow, categories, Sankey, recurring).

### 902.1 Contract

- **Where**: the existing `Finanza` tab (`js/tabs/finanza.js`). At open it asks `status` of the contract: when the server answers, the new page
  (`js/finance/page.js`) is mounted; when the switch is off (`finance.view_disabled`), the server is older, or the call fails, the tab shows the
  **classic overview exactly as before** with a one-line note when the switch is off. The section never disappears and never shows a blank page.
  The switch `FINANCE_VIEW_ENABLED` stays **off** in production: nothing here turns it on.
- **Modules** (`js/finance/`): `format.js` (money, percent, days: the locale is a parameter), `contract.js` (the closed list of paths and their
  query keys, `classifyError`, the selectors), `charts.js` (SVG strings: area line, donut, bars, sparkline, and the data table every chart
  carries), `screens.js` (the screens as HTML strings from contract data + state + a helper `h`), `page.js` (state, requests, events),
  `client.js` (transport and demo), `demo.js` (invented data shaped as the contract). All but `page.js` are pure and import nothing from the app.
- **Transport**: `assist()` of the chat client, same-origin `/assist/v1/finance/view/*`, with `space: false` (finance is the person's own, never a
  work space's archive). No token in the browser: nginx injects the identity as for every allow-listed route. nginx has a block of its own for the
  closed list of contract paths (GET only, `Cache-Control: no-store`, 60 s read timeout); an account id is the only free segment.
- **Screens**
  - **Today**: the total with the three views (total, net, financial), each with its **basis line** under it (what it includes, what it leaves out,
    the source, the date); the change over the period with its sign and an arrow; the history chart with its data table; periods `1D 7D 1M 3M 6M YTD 1Y ALL`;
    stale prices and the provider's warnings under the total; attention cards (localised by `kind`, the server's detail underneath); goals with an
    accessible progress bar; main movers (when the provider has no per-period movers it says «since you bought»); the advisor bar.
  - **Portfolio**: assets grouped by the provider's `group` with their totals, the liabilities apart, the allocation by asset / type / class (donut,
    legend and data table; the coverage is said when it is below 100 %). A row of an investment or bank account opens its detail; a property is a row.
  - **Investment account**: Positions, Performance, Lots, Movements, Dividends. Performance shows the **time-weighted and the money-weighted
    returns separately and labelled** (never merged), says whether the provider or ERI computed them, and has period chips.
  - **Bank account**: balance and basis, search (debounced, 250 ms, only the list redraws so the field keeps focus), direction and category filters, the
    movements grouped by day with the day total.
- **Never a zero for «unknown»**: a number the provider did not give is the dash; a capability it cannot supply (`lots`, `movers_period`, `envelopes`, a
  sparkline per holding) is the sentence «Not available with this provider», never an empty card. A provider that answers with nothing says so.
- **Colour is never the only carrier of meaning**: the sign, an arrow, a severity word and a status word are always written. Charts are `role="img"`
  with a label and have a visually hidden data table. Buttons are real buttons (keyboard), the pressed state is `aria-pressed`, focus survives a redraw.
- **Names that come from the person's data** (account, institution, holding, category, merchant) are content: escaped, never translated. Institution
  marks are **initials on a coloured circle**; the avatar has `data-logo`, the hook for a logo the provider gives at runtime and the device caches (no
  brand logo is ever in the repository).
- **The advisor**: the orb (ERI orb v2, the same element as the dock) opens the assistant dock, and three quick questions carry the context (the
  period). They go to the dock's current agent; routing them to the ERI Finance agent specifically is a follow-up (the agent picker of the dock).
- **Wrapper / Native**: the selector is there; Native is disabled («coming soon»): the native adapter is a later step.
- **Demo**: `js/finance/demo.js` + `?finance-demo=1` (or `localStorage['eri.finance.demo']='1'`) works **only on `localhost`, `127.0.0.1`, `[::1]`**;
  on any other host the demo is never served, even with the flag set. Invented numbers, generic names, a `demo` provider that declares no lots, no
  envelopes and no per-period movers on purpose.
- **i18n**: English and Italian, 168 keys under `finance.*`, no hard-coded text in the screens (a test reads the markup for stray words).

### 902.2 Tests and what is verified

- `finance-format` (money, percent, days incl. the UTC trap, golden-vector fractions), `finance-contract` (paths, error classes, selectors),
  `finance-charts` (geometry, no NaN, escaping), `finance-demo` (every demo response is **validated against `finance-read-v1/schema.json`**, so the
  demo cannot drift from the contract), `finance-screens` (every screen on the demo data, the basis under every total, the honest «not available»,
  XSS in names, Italian renders), `finance-client` (the demo gate, the transport, errors), `finance-page` (which request each click makes, what is
  not re-requested, stale answers dropped, states, destroy) and `finance-i18n` (every key used exists in both languages, same placeholders).
  `assist-allowlist` now classifies the contract path family and checks nginx lets each one through and that brain-assist has the route.
- **Not verified**: how it looks on a screen (no browser here), on a real phone and in the Tauri desktop; against the real Wealthfolio (the
  first real call is the switch turned on); keyboard order and screen-reader reading beyond the markup tests.
- **Not done, on purpose**: the Budget (step B), writes of any kind (the contract is read only), changing a transaction's category, the native
  mode, the household view, the ERI Finance agent routing of the quick questions, the sparkline per holding (the provider has none).
