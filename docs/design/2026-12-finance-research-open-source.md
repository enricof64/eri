# Finance research: what the open source finance and wealth apps do (2026-12-13)

Status: research and recommendation. No code, no flag, nothing deployed.
Scope: open source (and self-hostable) apps for personal finance and wealth. The commercial services are in
`2026-12-finance-research-commercial.md`; the libraries and algorithms to implement are in
`2026-12-finance-research-charts-algos.md`; the screens and the two modes (wrapper, native) are in
`2026-12-finance-evolution.md`, sections 17-20.
Privacy: every figure in this file is invented or generic. No real account, holding or amount appears.
"Not verified" means: not confirmed from the project's own repository or documentation in this pass.
Licence notes are orientation, not legal advice. **We copy no code**: only ideas and references.

## Riepilogo in italiano

- Le app open source più utili da guardare sono **Wealthfolio** (quella che usiamo), **Sure** (fork comunitario di Maybe),
  **Actual Budget**, **Ghostfolio**, **Portfolio Performance**, **Paisa**, **Firefly III**, **Fava/Beancount**.
- Le idee migliori da portare: uno **strato di fornitori bancari neutro** (come fa Sure: Enable Banking, Plaid, SimpleFIN,
  Lunch Flow…), il **Sankey dei flussi**, **TWR + MWR con confronto con un benchmark**, il **punto di incrocio e Monte Carlo**
  (Actual), le **buste con regole ed eventi** (Wealthfolio), il **saldo tra persone** (Spliit, MIT).
- Licenze: Wealthfolio, Ghostfolio, Sure, Paisa, rotki e Firefly III sono AGPL (stessa famiglia della nostra, idee e riferimenti
  liberi); Actual, Fava, Spliit e PyPortfolioOpt sono MIT; Portfolio Performance è EPL-1.0 (non combinabile con la AGPL: solo idee).
- Cosa non è stato verificato è segnato nella sezione 8.

## 1. The apps, in one table

Stars and dates are from the GitHub API on 2026-12-13. Licence is the SPDX id the repository reports.

| App | Licence | Stack | Chart library | Strong at | Reference |
|---|---|---|---|---|---|
| **Wealthfolio** (in use, 3.13.x) | AGPL-3.0 | Rust core, Tauri apps, React web, SQLite | Recharts 3 (verified in `apps/frontend` and `packages/ui`) | Investments, net worth with liabilities and alternative assets, budgets, FIRE | [repo](https://github.com/afadil/wealthfolio), [roadmap](https://github.com/afadil/wealthfolio/blob/main/ROADMAP.md) |
| **Sure** (fork of Maybe) | AGPL-3.0 | Ruby on Rails, PostgreSQL, Redis, Hotwire | D3 v7 (verified in `config/importmap.rb`) | Provider-neutral bank sync, dashboard, Sankey, loan and goal charts | [repo](https://github.com/we-promise/sure) |
| **Actual Budget** | MIT | TypeScript, React 19, CRDT sync | Recharts 3 (verified) | Envelope budgeting, local-first sync, many report types | [repo](https://github.com/actualbudget/actual), [reports](https://actualbudget.org/docs/reports/) |
| **Ghostfolio** | AGPL-3.0 | Angular, NestJS, Prisma, PostgreSQL | Chart.js 4 with treemap, annotation and datalabels plugins (verified) | Simple portfolio view, static risk analysis, API and MCP | [repo](https://github.com/ghostfolio/ghostfolio) |
| **Portfolio Performance** | EPL-1.0 | Java, Eclipse RCP | Own SWT charts (not verified) | Reference for TTWROR, IRR, taxonomies, rebalancing | [manual](https://help.portfolio-performance.info/en/) |
| **Paisa** | AGPL-3.0 | Go, Svelte, built on Ledger | D3 7 with `d3-sankey-circular` and `d3-delaunay` (verified) | Ledger-based, recurring and goals | [site](https://paisa.fyi/), [repo](https://github.com/ananthakumaran/paisa) |
| **Firefly III** | AGPL-3.0-or-later | PHP, Laravel 13 | Not confirmed in this pass | Rules, recurring, piggy banks, REST API and webhooks | [docs](https://docs.firefly-iii.org/api/), [repo](https://github.com/firefly-iii/firefly-iii) |
| **Fava** (on Beancount) | MIT | Python, Svelte | D3 modules (array, axis, hierarchy, scale…; verified) | Double-entry reports, treemap, query charts | [repo](https://github.com/beancount/fava) |
| **rotki** | AGPL-3.0 | Python, Vue | ECharts (verified in `frontend/app`) | Crypto portfolio, PnL with accounting settings, REST and MCP | [README](https://github.com/rotki/rotki) |
| **Cashew** | GPL-3.0 | Flutter, Drift (SQLite), Firebase | `fl_chart` (verified in `pubspec.yaml`) | Mobile budgets, goals, recurring, loans | [repo](https://github.com/jameskokoska/Cashew) |
| **hledger** | GPL-3.0 | Haskell | Terminal and web reports | Plain-text accounting reference | [repo](https://github.com/simonmichael/hledger) |
| **Spliit** | MIT | Next.js, TypeScript | Not relevant | Shared expenses and balances | [repo](https://github.com/spliit-app/spliit) |
| **GnuCash** | Not identified by the API (GPL family, not verified) | C, GTK | Own reports | Double-entry desktop reference | [repo](https://github.com/gnucash/gnucash) |
| **Maybe** | AGPL-3.0, archived 2025-07 | Rails | D3 | The parent of Sure; hosted service closed | [repo](https://github.com/maybe-finance/maybe) |

Libraries that are not apps but give ideas: **PyPortfolioOpt** (MIT; mean-variance, Black-Litterman, Hierarchical Risk Parity,
[repo](https://github.com/robertmartin8/PyPortfolioOpt)) and **QuantStats** (Apache-2.0; Sharpe, drawdown, rolling stats,
monthly returns, tear sheets and a Monte Carlo module, [repo](https://github.com/ranaroussi/quantstats)).
OpenBB is a large Python platform; its licence did not resolve through the API (NOASSERTION), so it is left out.

## 2. Wealthfolio, in depth (the app the wrapper mode sits on)

What the project itself states (README and ROADMAP, phases 1-8 marked completed):

- **Investments:** accounts, activities, holdings; time-weighted **and** money-weighted returns; benchmark comparison;
  a cost-basis method per account (FIFO, weighted average, LIFO, HIFO); stock splits; options and short positions.
- **Net worth:** liabilities, loans and mortgages with amortisation schedules, alternative assets (real estate, vehicles,
  collectibles) priced by hand.
- **Spending and budgets** (phase 7): categories, rules, budgets, events and insights. The Rust crates confirm the shape:
  `spending` has `budget`, `categories_seed`, `categorization_rules`, `events`, `recurring`, `payees`, `insight`, `fx`;
  `portfolio-engine` has `value`, `scope`, `project` and `measure`; there are also `statement-import`, `market-data`,
  `device-sync`, `ai` and `agent-tools` crates.
- **Planning:** save-up goal simulation, retirement and FIRE simulator, allocation targets and rebalancing, contribution limits.
- **Extensibility:** an add-on system and catalogue, custom market-data providers, a **native MCP server**, OpenID Connect
  in the self-hosted build, separate profiles, optional database encryption.
- **Data model** (visible in a local copy of the schema; table and column names only): accounts, assets with
  `quote_mode` MARKET or MANUAL, quotes with a `source`, activities (BUY, SELL, DIVIDEND, DEPOSIT, WITHDRAWAL, INTEREST,
  FEE, TAX…), holdings snapshots, a daily valuation per account.
- **Adapter surface for the wrapper:** our own integration already reads and writes through the native MCP (a read token and a
  write token expose different tool sets); see `docs/brain-assist/spec/0870-finance-market-data.md` and the connector
  conformance tests. Community MCP wrappers exist, but they predate the native one and are not needed.
- **Gaps we fill (confirmed by the design, section 3.2):** one instance per person, so no joint or household envelope, no split
  rules, no forecasts beyond the FIRE simulator.
- **Not verified:** the exact formulas behind the performance numbers (the public docs page only links to a "Performance
  Metrics" concept page that was not readable), and which chart types the frontend draws beyond Recharts being the library.

## 3. What each app does best, and what to take

### Sure (and Maybe)
- **Provider-neutral bank and broker sync.** The models directory has one adapter family per provider
  (`plaid_*`, `simplefin_*`, `lunchflow_*`, `enable_banking_*`, `mercury_*`, `coinstats_*`, `snaptrade_*`) over a common
  `provider`, `provider_item` and `provider_account` layer, with a connection status object. This is the closest public
  precedent for our "bank feed provider" interface: an installer picks their provider, the rest of the app does not change.
- **Charts** (controllers in `app/javascript/controllers`): net worth time series, donut, bar, spending, **Sankey** (with zoom),
  **goal projection**, **loan payoff**. A `budget_share` model exists for shared budgets (what it does exactly: not verified).
- **Domain objects:** balance sheet, income statement, budget and budget categories, rules and rule groups, recurrence rules.
- Licence: AGPL-3.0, so ideas and structure are free to follow; we still write our own code.

### Actual Budget
- **Envelope budgeting**, offline first with CRDT sync (the repository has a `crdt` package and a `sync-server`).
- **Reports** (documentation and the `reports/graphs` folder, both verified): cash flow, net worth (trend and stacked), spending
  analysis, summary and calendar cards, **crossover point** (when passive income covers expenses), **Monte Carlo** (cash flow
  fan, histogram, pot balances), **age of money**, budget analysis and **Sankey** (marked experimental), donut with active shape.
- Good for: the budget screen and a planning screen. MIT, so the licence is not an obstacle if we ever wanted to reuse a part.

### Ghostfolio
- **Return on average investment (ROAI)** with dividends included, over today, WTD, MTD, YTD, 1Y, 5Y and max.
- "Static analysis to identify potential risks in your portfolio" (the rules behind it: not verified), country and sector
  weights on the asset profile, a bearer-token API, an experimental MCP server.
- Chart.js with the treemap plugin: a **treemap of holdings** is the characteristic view.

### Portfolio Performance
- The reference for **TTWROR** and **IRR**, taxonomies (asset class, region, any user taxonomy), a planned allocation with
  rebalancing, a report tree: Statement of Assets (chart and holdings), Performance (dashboard, calculation, chart,
  securities, payments, trades). EPL-1.0 does not combine with the AGPL: ideas only.

### Paisa, Fava and the ledger family
- Everything is derived from a plain-text journal. **No lock-in** and full audit: any number can be traced to entries.
- Paisa: recurring transactions with a calendar of bills due, per-category budget, price tracking, manual prices for assets such
  as property, goals with retirement and savings pages, "sheets" (a live calculator over ledger data), tax harvesting and
  capital gains (listed in the navigation; details not verified).
- Fava: a treemap or line chart appears automatically when a query returns two columns (date or label, amount); stacked bars
  and area charts exist. The hosted-vendor claims about balance sheet and income statement pages are a secondary source.
- **Idea for us:** an optional **export to a ledger file** (Beancount or hledger) from the native store, as a no-lock-in promise.

### Firefly III
- Rules and triggers, **recurring transactions** (cron-driven), **piggy banks** (goals, groupable), bills, tags, income and
  expense reports, a REST JSON API that covers almost every object, **webhooks**, a separate data importer.
- Good for the **rule engine** and **bills**; the API surface is a candidate for a third adapter (read-only). The chart
  library and the double-entry claim were not confirmed from official sources in this pass.

### rotki
- Local-first, PnL reports with customisable accounting settings, ECharts, REST at `/api/1` and a read-only, privacy-filtered
  MCP at `/mcp` (MCP tools are tied to a paid plan). For us: the **"privacy-filtered MCP"** idea is the same as our per-person
  scopes. Crypto is out of the first scope.

### Cashew
- Mobile-first: budgets with any period, goals, subscriptions, loans, a customisable home screen, `fl_chart`. Good reference for
  **phone ergonomics** (a few cards, big numbers, quick add). Sync goes through Firebase, which we do not want.

### Spliit
- Shared groups, **unequal splits**, balances, **reimbursement** entries, categories, a default currency. MIT. This is the
  model for decision D5 (the split rule and the settle-up balance).

## 4. Algorithms worth having, and where they are described

| Algorithm | Who does it | Note for ERI |
|---|---|---|
| Time-weighted return (TWR), money-weighted (IRR/XIRR) | Wealthfolio, Portfolio Performance | Wrapper reads them; native recomputes with shared golden vectors |
| Return on average investment | Ghostfolio | Optional "simple" number for people who do not know TWR |
| Cost basis FIFO, average, LIFO, HIFO | Wealthfolio | Needed only for tax packs; read from Wealthfolio in wrapper mode |
| Benchmark comparison | Wealthfolio, Portfolio Performance | Needs a benchmark price series (market-data adapter) |
| Rebalancing to a target allocation | Wealthfolio, Portfolio Performance | Advice as ranges, never an order |
| Crossover point (passive income vs expenses) | Actual | Cheap and very readable |
| Monte Carlo of cash flow and pot balance | Actual, QuantStats | Thousands of paths take milliseconds on the CPU; show ranges |
| Drawdown, rolling volatility, Sharpe, monthly returns heatmap | QuantStats | A "risk tab" without a model |
| Mean-variance, Black-Litterman, hierarchical risk parity | PyPortfolioOpt | **Not** for the first versions: optimisation looks like advice |
| Recurring detection | Wealthfolio, Paisa, Firefly III, Cashew | Group by payee and amount, period test, price-change alert |
| Envelope rollover (none, carry, cap) | Actual, Wealthfolio | Already in the design's data model |
| Split rules (equal, shares, percent, amount) | Spliit | D5, phase 4 |
| Loan amortisation and payoff projection | Wealthfolio, Sure | Wrapper reads the schedule; native draws the payoff chart |

## 5. Data modelling patterns that repeat

1. **Accounts and entries are separate from provider connections** (Sure: `provider_item`, `provider_account`): the account
   exists without any bank; a connection can come and go. We need this to make the feed provider a per-installer choice.
2. **Manual and market assets in one table with a `quote_mode`** (Wealthfolio): the same screen shows an ETF and a flat.
3. **A daily valuation per account and a holdings snapshot** (Wealthfolio): the history charts read these, not the activities.
4. **Categories, rules and events as three objects** (Wealthfolio, Firefly III, Sure): rules assign categories, events group
   spending (a trip, a renovation), budgets read categories. Deterministic rules first, a model only for the rest.
5. **Scopes** (Firefly III has groups, Wealthfolio has profiles, rotki filters the MCP): a read always names whose data it is.

## 6. Licence and reuse, in short

| Licence | Apps | What it means for us |
|---|---|---|
| AGPL-3.0 and AGPL-3.0-or-later | Wealthfolio, Ghostfolio, Sure, Paisa, rotki, Firefly III | Same family as our AGPL-3.0-only; code reuse would need care, and we do not plan any |
| MIT, Apache-2.0 | Actual, Fava, Spliit, PyPortfolioOpt, QuantStats | Permissive: a small piece could be reused with notice (not planned) |
| GPL-3.0 | Cashew, hledger | One-way compatible with AGPL-3.0 through the GPL's section 13 (a lawyer's call, not ours) |
| EPL-1.0 | Portfolio Performance | Not combinable with GPL-family code without a secondary licence: ideas only |
| Not identified | GnuCash, OpenBB | Not used |

The adapter code (reading a project's API) is ours, so it carries no licence question; only a project's **terms of service**
and **trademarks** matter (Wealthfolio has a `TRADEMARKS.md`; Maybe is a trademark that Sure may not use).

## 7. The ten ideas, ranked

Where: **W** = wrapper mode, **N** = native mode. Cost is CPU only (nothing here needs the GPU). Phase follows the design.

| # | Idea | From | Where | Cost | Phase | Risk |
|---|---|---|---|---|---|---|
| 1 | **Bank feed as a provider interface**: one contract, one adapter per provider, a connection status (consent, expiry, last sync), an import-by-file fallback | Sure | N (and W for what n8n does today) | trivial | 1 | Provider terms and consent expiry (about 180 days under PSD2); each adapter needs real-bank tests |
| 2 | **Sankey of cash flow** (income to categories to savings) with drill-down | Actual, Paisa, Sure | N | trivial | 1-2 | Categorisation errors show as wrong flows; Compose has no Sankey library, so a custom canvas or a web view |
| 3 | **TWR and MWR side by side, with a benchmark line**, and a "simple" ROAI option | Wealthfolio, Portfolio Performance, Ghostfolio | W reads, N recomputes | low | 2 | Correctness: golden vectors shared with the web and the phone, and a note when the two numbers differ |
| 4 | **Crossover point and a Monte Carlo fan** (cash flow and pot balance) as ranges, never a promise | Actual, QuantStats | N | seconds | 3 | False precision: always a range, the assumptions in a table |
| 5 | **Envelopes with rollover, plus rules and events** (a trip, a renovation) | Actual, Wealthfolio, Firefly III | N for joint and household (D2); W reads personal | low | 2 | Rules that fight each other: order and a preview of what a rule would change |
| 6 | **Recurring and bill calendar** with price-change alerts | Paisa, Firefly III, Cashew, Actual (calendar card) | N | trivial | 2 | False positives; cancelling a subscription stays an action behind an approval |
| 7 | **Split rules and a settle-up balance** (equal, shares, percent, amount; reimbursement entries) | Spliit | N | trivial | 4 | Privacy across views; start from the privacy test suite |
| 8 | **Goal projection and loan payoff charts** | Sure, Wealthfolio | W reads schedules; N draws | trivial | 2 | Low |
| 9 | **A risk tab without a model**: drawdown, rolling volatility, monthly-returns heatmap, holdings treemap | QuantStats, Ghostfolio | N | low | 3 | Numbers on a short history mislead; label the window |
| 10 | **Export to a plain-text ledger** (Beancount or hledger) as the no-lock-in promise | Paisa, Fava, hledger | N | trivial | 3 | The mapping of categories and lots; test by round trip on invented data |

Not ranked: portfolio optimisation (looks like advice), crypto PnL (out of scope for now), a plug-in system (Wealthfolio has one; ours
is the MCP and the agent tools).

## 8. Not verified, in one place

- The formulas behind Wealthfolio's performance numbers and which chart types its frontend draws beyond the library.
- The rules behind Ghostfolio's static risk analysis; the chart library of Portfolio Performance.
- Firefly III's chart library and the double-entry claim; Paisa's tax pages beyond the navigation labels.
- What Sure's `budget_share` does; whether Fava ships a sunburst (no source found).
- The licence of GnuCash and OpenBB (the API did not resolve it).
- Anything about a project's price, hosted plan or data licence that is not in its repository.

## 9. What this changes in the design

- Section 17 (two modes, one contract): add the **provider interface** (idea 1) as the third adapter family, next to the
  portfolio adapters. The bank feed is a different axis from the portfolio source.
- Section 20 (screens): the budget screen gets the Sankey and the calendar; the investments screen gets the TWR and MWR pair.
- Decision D5 can stay open until phase 4; Spliit is the model when it is taken.
- The Powens or Plaid choice does not change the contract: both become adapters beside Enable Banking.

## Sources

- Wealthfolio: [repository](https://github.com/afadil/wealthfolio), [roadmap](https://github.com/afadil/wealthfolio/blob/main/ROADMAP.md), [site](https://wealthfolio.app/docs/)
- Sure: [repository](https://github.com/we-promise/sure), [README](https://raw.githubusercontent.com/we-promise/sure/main/README.md)
- Actual Budget: [repository](https://github.com/actualbudget/actual), [reports](https://actualbudget.org/docs/reports/)
- Ghostfolio: [repository](https://github.com/ghostfolio/ghostfolio), [README](https://raw.githubusercontent.com/ghostfolio/ghostfolio/main/README.md)
- Portfolio Performance: [manual](https://help.portfolio-performance.info/en/), [repository](https://github.com/portfolio-performance/portfolio)
- Paisa: [site](https://paisa.fyi/), [repository](https://github.com/ananthakumaran/paisa)
- Firefly III: [API docs](https://docs.firefly-iii.org/api/), [repository](https://github.com/firefly-iii/firefly-iii)
- Fava: [repository](https://github.com/beancount/fava), [changes](https://raw.githubusercontent.com/beancount/fava/main/CHANGES)
- rotki: [repository](https://github.com/rotki/rotki); Cashew: [repository](https://github.com/jameskokoska/Cashew); Spliit: [repository](https://github.com/spliit-app/spliit)
- hledger: [repository](https://github.com/simonmichael/hledger); PyPortfolioOpt: [repository](https://github.com/robertmartin8/PyPortfolioOpt); QuantStats: [repository](https://github.com/ranaroussi/quantstats)
