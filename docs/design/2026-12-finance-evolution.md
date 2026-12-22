# Finance evolution: from a net-worth tab to a household money cockpit (2026-12-11)

Status: design only, nothing built. Scope: the Finance zone of the web dashboard and of the ERI apps, the `finance_agent` tool server, and the bank feed behind it.
All names, figures and amounts below are invented (`alice`, `bob` are the repository's placeholder people); no real account, bank or balance appears here.
A clickable prototype with fixture data accompanies the pull request (it is not part of the repository).

## 1. Vision and principles

The owner asked for «a cool thing to manage personal and household finances»: budget, investments, forecast, predictive models, news about *their own*
holdings and advisor-grade analysis, in one place, on the web and in the apps. Today the zone is a net-worth list; the intelligence lives only in the chat
agent. The goal is to give the agent's analysis a screen, and the screen's numbers an agent.

Principles:

1. **One engine, two faces.** Every number on a screen comes from the same tool function the agent calls (JSON mode of the `finance_agent` operations). The agent
   explains what the screen shows; the screen never shows what the agent cannot reproduce.
2. **Freshness before beauty.** Every figure carries its as-of date and its oldest-source date. A frozen account is shown as frozen, never silently summed (the
   existing overview already sets this rule; it becomes a design system element).
3. **Honest forecasts.** Cash-flow and goal projections are ranges with stated assumptions and a backtest score. No price prediction, ever.
4. **Household is a first-class scope, not a sum.** Personal, joint and household views are different questions with different privacy.
5. **Local first.** Arithmetic is deterministic code; the local model only phrases, summarises and classifies. Cloud models only with the person's own key, as for the rest of ERI.
6. **Information and analysis, not regulated advice.** See section 12.
7. **Reuse before building.** Wealthfolio 3.13 already ships budgets, spending, goals, allocation targets, lots, loans and an MCP surface (section 3.2). We build what it cannot: the household and the forecasts.

Personas: **alice** (primary owner, holds the investments instance and most personal accounts), **bob** (second adult, personal accounts, joint holder), **household**
(the union of joint accounts and shared envelopes, visible to both), and a **read-only family view** (a third person, for example an accountant or an adult child, who sees agreed envelopes and
goals only, never accounts or transactions).

## 2. What exists today (verified against the repository and the running stack, 2026-12-10)

| Piece | State | Where |
|---|---|---|
| Dashboard Finance tab | One live pass-through: accounts and net worth from Wealthfolio, with per-account as-of dates and the oldest-valuation range, overdrafts labelled; no transactions, no charts | `mem0-dashboard/js/tabs/finanza.js`, `mem0-api/mem0api/feeds.py` `GET /v1/finance/overview` |
| App Finance section | Same data through a second route | `GET /v1/app/finance` in brain-assist, `FinanceScreen.kt` (shared KMP module, so Android and iOS) |
| `finance_agent` tool server | 22 operations, answers as compact markdown tables (no JSON): net worth and history, accounts, positions, allocation, returns (TWR and XIRR), income, costs, goals, activity search, one approved write (`registra_operazione`), bank cash flows (accounts, monthly flows, categories, merchants, recurring, anomalies, movement search), simulations (DCA, FIRE, rebalancing, emergency fund) | `integrations/portfolio-tracker/server/finance_agent/` |
| Identity and privacy | Signed broker identity per call; the person's own Wealthfolio through their connector; the bank feed through a SELECT-only Postgres role and an **operator-owned** person-to-account file (fail closed, joint accounts listed for every holder) | `identity.py`, `scopes.py`, `txsource.py` |
| «ERI Finance» preset | Analyst persona, rule zero (always read the user's data first), data-quality checks, never executes orders, one-call write with phone approval | `integrations/portfolio-tracker/agent/eri-finance.json` |
| Mail intake | Forwarded order or document: files documents in Paperless, proposes a Wealthfolio transaction that is written only after phone approval; owner mail authenticated by SPF/DKIM, attachments sandboxed | `docs/operate/mail-intake.md`, SPEC §858 |
| Bank feed (host) | A daily workflow pulls PSD2 data (Enable Banking, personal free tier) into a raw Postgres table, a second workflow pushes unsynced rows into Wealthfolio; categorisation, de-duplication and transfer pairing happen later, in `cashflow.py` | n8n + Postgres on the host |
| Market-data tools | **In progress elsewhere** (branch `feat/finance-market-data`): quote, price history, instrument profile, compare, FX/rates/macro, risk metrics, portfolio stress, goal Monte Carlo, benchmark comparison, calendars, news for holdings, tax-wrapper info. Treated here as given | - |

Findings that shape the design:

- **F1. Wealthfolio is no longer only an investment tracker.** The running version (3.13.1) has tables and UI for budget groups and targets, spending events and
  categorisation rules, savings goals and goal plans, allocation targets with a rebalancing worksheet (3.12), cost-basis lots, loan amortisation (3.10), personal
  access tokens and an MCP audit log. The household's own instance has the budget groups defined but **no budget targets, no goal and no allocation target yet**: the capability is
  there, unused. `finance_agent` talks to none of it.
- **F2. One Wealthfolio instance per person.** It cannot hold a joint or household envelope, and the second adult has **no instance linked**; they appear only as a joint holder in
  the account scope file. A household net-worth view cannot include their personal assets today.
- **F3. Three read paths for the same facts**: the dashboard route, the app route and the agent tools each compute their own view.
- **F4. The agent answers in markdown only**, so a screen cannot reuse it.
- **F5. History is short for statistics.** The live bank feed starts about six months ago; older months exist only as a one-off backfill. Yearly seasonality needs at least two years of clean data.
- **F6. Fragile freshness** (details in the pull request report, not here): two of eight in-scope accounts have no live feed (one of them joint), the PSD2 consent is time-limited (about 180 days)
  and its renewal is manual, the daily workflow reports success while individual accounts fail, and the Wealthfolio client was last verified against a much older release than the one running.
- **F7. The Finance zone redesign has no written plan in the repository**: this document is that plan.

## 3. Benchmark (sources fetched or searched 2026-12-10/11)

Prices come from secondary comparison pages that disagree with each other; they are indicative and must be re-checked on the vendor site before any decision.
Items marked (nv) are from my own knowledge, not re-verified in this pass.

### 3.1 Tools

| Tool | What makes it good | Gap for a household | Source |
|---|---|---|---|
| **Wealthfolio** (open source, self-hosted; in use) | Private by design, multi-account portfolio, TWR/XIRR, lots and cost basis (FIFO/WAC/LIFO/HIFO, v3.10), loan schedules, allocation targets and rebalancing worksheet (v3.12), budgets and savings goals inside Budgets, contribution limits, AI assistant and MCP agent access with per-permission scopes (v3.12-3.13) | One instance per person, no joint budget, no forecast, no news | [release notes](https://github.com/afadil/wealthfolio/releases) |
| **Actual Budget** | Zero-based envelope budgeting, local-first, mature rules and sync; monthly release cadence (26.5.x in May 2026) | No investments; weak forecasting | [blog feed](https://actualbudget.org/blog/rss.xml), [comparison](https://dev.to/selfhostingsh/actual-budget-vs-maybe-1e5m) |
| **Firefly III** | Double-entry ledger, rules, recurring transactions, budgets as spending limits, rich API | Not envelope based, heavy UI, no portfolio analytics | [comparison](https://beancount.io/blog/2026/07/26/firefly-iii-vs-actual-budget-self-hosted-open-source-budgeting-guide) |
| **Ghostfolio** (AGPL-3.0) | Portfolio performance, static risk analysis of the portfolio, dividend-inclusive returns, PWA, experimental MCP | No cash flow or budget | [repository](https://github.com/ghostfolio/ghostfolio) |
| **Sure** (fork of Maybe) | Net-worth dashboard across bank, stocks and crypto | Not a budgeting tool; community fork | [comparison](https://dev.to/selfhostingsh/actual-budget-vs-maybe-1e5m) |
| **Monarch Money** | Household-oriented (shared view, partner access), goals, forecast of life events in the higher tier, AI assistant; about 99.99 USD/yr Core and 199.99 USD/yr Plus | US-centric aggregation, cloud | [pricing summary](https://getfinny.app/blog/monarch-money-pricing-2026) |
| **YNAB** | The reference for envelope discipline («give every euro a job»); one subscription shared with up to six people; about 109 USD/yr | No investments, no AI | [comparison](https://stablecoininsider.org/ynab-vs-monarch-vs-copilot/) |
| **Copilot Money** | Best-in-class mobile UX, categorisation, AI chat; household sharing announced, not shipped | Apple-centric, US banks | [comparison](https://investormint.com/software-tools/ynab-vs-monarch-vs-copilot-budgeting-app) |
| **Finary** (FR) | Wealth aggregation incl. real estate and crypto, bank sync through a PSD2 provider; tiers from a limited free plan to about 350 EUR/yr (sources disagree) | Cloud, per-person, no joint envelopes | [price review](https://lemediadelinvestisseur.fr/avis-et-test/finary-reduction-et-avis-sur-les-abonnements/) |
| Bankin', Linxo, Boursorama/Fortuneo aggregators (FR), Moneyfarm / Scalable dashboards (IT/DE) (nv) | Account aggregation and simple categorisation inside the bank app; robo dashboards show goal progress and risk bands | Locked to the provider; no household model | - |

What households need, and who does it: **joint vs personal envelopes** (YNAB sharing, Monarch partner access; none self-hosted does both with per-person privacy); **couple split rules**
(proportional to income, 50/50, by category: a spreadsheet job everywhere); **shared goals** (Monarch, Wealthfolio per person); **per-person privacy inside a shared view** (nobody
does it well). This is the white space ERI can occupy, because ERI already has people, scopes, shared lists and approval cards.

### 3.2 Open banking access for an individual, 2026

- **Enable Banking**: licensed AISP; its terms limit production use to personal use of private individuals or evaluation, and its December 2025 changelog states «personal usage, sandbox and evaluation usage continue to be free of charge»; business use is by agreement. It is what the current flow uses. Risks: terms can change, the personal allowance is explicitly not a permanent right, and consent sessions are time-limited. [changelog](https://enablebanking.com/blog/2026/01/15/enable-banking-changelog-december-2025), [terms](https://enablebanking.com/terms).
- **GoCardless Bank Account Data (ex Nordigen)**: new sign-ups reported disabled; existing users continue. Not an option for a new setup. [report, July/Aug 2026](https://dev.to/johnfrandsen/gocardless-bank-account-data-alternatives-what-to-use-when-signups-are-disabled-326d) (single secondary source; the vendor page was not confirmable).
- **Powens** (ex Budget Insight, ACPR-regulated, behind Finary-style apps): has a developer sign-up, personal-use terms and price not found. **Tink, Plaid, Yapily, TrueLayer**: enterprise or pay-per-call. [Powens](https://www.powens.com/blog/financial-data/page/2/).
- **PSD3 / PSR**: provisional political agreement on 27 November 2025; adds a user consent dashboard, dedicated interfaces with data parity, a list of prohibited obstacles; application is two or more years away. It improves bank-side reliability later, it changes nothing for the next twelve months. [Norton Rose Fulbright, March 2026](https://www.nortonrosefulbright.com/en/knowledge/publications/cedd39c6/psd3-and-psr-from-provisional-agreement-to-2026-readiness), [European Parliament](https://www.europarl.europa.eu/news/en/press-room/20251121IPR31540/payment-services-deal-more-protection-from-online-fraud-and-hidden-fees).
- **Direct exports** (CSV, OFX, CAMT.053, PDF statements) remain the universal fallback, and the mail intake already knows how to receive a statement.

Realistic option: keep Enable Banking (free, works in FR and IT), harden around it (consent calendar, per-account health, statement-import fallback), and keep a **provider-neutral transaction table** so that swapping to Powens or another AISP is a connector change. Do not build on GoCardless.

### 3.3 Forecast and predictive methods that are sound for a household

| Method | Use | Honest limits | Reference |
|---|---|---|---|
| Recurring detection plus known calendar (salary, rent, loan, tax dates, annual premiums) | Backbone of a 30-90 day cash-flow forecast; explains itself | Needs 3+ occurrences; irregular income | already in `abbonamenti_ricorrenti` |
| Rolling-median baseline for variable spending, by category | Simple, robust, hard to beat on short history | Ignores seasonality | - |
| ETS / seasonal naive / Theta, ARIMA, Prophet-style decomposition | Monthly category totals once 24+ months exist | Over-fits short history; must beat the baseline in a rolling-origin backtest or it is not shipped | [Hyndman, Forecasting: Principles and Practice](https://otexts.com/fpp3/), [Prophet](https://facebook.github.io/prophet/) |
| Prediction intervals via residual bootstrap / conformal calibration | Show a band, not a line; check coverage on held-out months | Coverage claims only as good as the backtest | fpp3 chapters on intervals and accuracy |
| Balance runway = months until liquid balance crosses a floor, under baseline and stressed income | The single most useful number for a household | Depends on the floor and on expense stickiness | - |
| Scenario / what-if as deltas on the baseline (job change, prepaying a mortgage, selling a house, a child, a car) | Decisions, not predictions | Each scenario states assumptions in a table | - |
| Goal-based Monte Carlo, sequence-of-returns stress, inflation-adjusted FIRE | Probability of reaching a goal; shows that the order of returns matters | Return and inflation inputs are assumptions; model families (bootstrap vs parametric) differ; uses the market-data branch's `monte_carlo_goal` | - |
| Tax-aware projection (IT/FR wrappers, capital gains, wealth taxes) | Net-of-tax goal paths | Rates and caps change: **always fetched from the official site and dated, never hard coded**; closing line «to be verified with a tax advisor» | tax administrations of each country |
| Anomaly detection (robust z-score or MAD per category and merchant, duplicate charge, price hike on a subscription) | Alerts; already partly in `spese_anomale` | False positives; needs a per-alert dismiss that trains thresholds | - |

Rule: **a statistical model ships only if it beats the baseline in a rolling-origin backtest on this household's own history and its 80% interval covers about 80% of held-out months.** Otherwise the
screen falls back to the baseline and says so. **No model predicts security prices**; market views are scenarios and ranges.

### 3.4 News and events for my holdings

| Question | Design |
|---|---|
| Which items | The positions (and their issuers, funds' underlying indexes, sectors, currency pairs, central-bank and tax events relevant to the wrappers held), from `posizioni` + `allocazione` |
| Sources | Provider choices to be spiked in Phase 2 (nv): issuer and regulator feeds (ECB, ESMA, SEC EDGAR filings, exchange notices) via RSS/Atom, a free-tier news API with a ticker filter (for example Finnhub or Alpha Vantage news, GDELT for breadth), and the market-data branch's `news_for_holdings` as the first provider. Terms (personal use, caching, redistribution) checked per provider before adoption |
| Dedupe | Normalised-URL and title-shingle hash, then embedding similarity (the existing bge-m3 service) within a 48 h window; keep the earliest, count the rest as «seen in N sources» |
| Relevance score | `w_position x recency x event_type x source_trust`, where `w_position` is the holding's share of the in-scope portfolio, `event_type` ranks filings, guidance, regulatory action, dividends and corporate actions above commentary, and `source_trust` ranks primary sources above aggregators. Items below a floor are not shown |
| Summaries | The local model writes two lines per item from title and lead only. **Fetched text is untrusted data**: wrapped as such, never allowed to call tools, no links followed by the model, output length-capped, prompt injection fixtures in the test set (as for mail) |
| Digest and alerts | A daily digest (one push, top N by score, grouped by position). Threshold alerts: a position moves more than X% in a day, an event on a position above Y% weight, a filing keyword, a dividend cut. Per-position mute and per-person thresholds. Delivery through the existing notification path (`notify()` over UnifiedPush) with a deep link to the item |
| What it never does | Say buy or sell; rank securities; summarise from memory. Each line cites source and date |

## 4. Product: information architecture

A single **Finance** zone, seven sections, the same on web and in the apps (the app uses a bottom bar of four plus «More»). Italian labels in the product, English here.

| # | Section | Question it answers | Main content |
|---|---|---|---|
| 1 | **Today** («Oggi») | Am I fine, and what needs me? | Net worth with freshness strip, runway, this month's envelope status, 3-5 «attention» cards (frozen account, anomaly, bill due, news that matters, consent expiring), one-tap advisor questions |
| 2 | **Net worth** | What do I own and owe? | Total and history, by account/wrapper/currency, liabilities, per-account as-of |
| 3 | **Budget** | Where does it go, am I on plan? | Envelopes (personal, joint, household), variance, rollover, category trends, subscriptions, a «split rule» result for joint costs |
| 4 | **Forecast** | Will I be okay in 3, 12 months? | Cash-flow forecast with band, runway, scenario sliders, known upcoming bills, backtest badge |
| 5 | **Investments** | How is the portfolio doing and what risk do I carry? | Positions, allocation, concentration, currency, costs, TWR/XIRR vs benchmark, stress test, rebalancing helper (new money first), **news for my holdings** |
| 6 | **Goals and scenarios** | Can I afford the house, the sabbatical, retirement? | Goals with probability of success, saved scenarios compared side by side |
| 7 | **Household** | Who paid what, who owes what? | Joint accounts, shared envelopes, settle-up balance, shared goals, read-only invitations |

Cross-cutting: **Documents and fiscal** is a drawer, not a section (receipts and contracts from Paperless via the mail intake, a «tax year» checklist, deadlines); **Advisor chat** is a bottom sheet on every screen
pre-loaded with the screen's context («explain this variance», «what if I prepay 10k?»), answered by the Finance agent over the very same endpoints.

Screens, in the order of the prototype: Today, Budget envelopes, Forecast with runway and scenario slider, Investments with risk, benchmark and holdings news, Household.

### Privacy model per view

| View | Sees | Who |
|---|---|---|
| Personal | Own accounts, own portfolio, own personal envelopes | the person only |
| Joint | Joint accounts and their transactions | both holders (already how `scopes.py` works) |
| Household | Shared envelopes, shared goals, settle-up totals, **optionally** net worth (opt-in per person: «include my assets in the household total») | both adults; each adult's personal transactions are never shown to the other |
| Family (read-only) | Selected envelopes and goals, balances rounded or hidden by choice | an invited third person, revocable, audited |

Rules: the account-to-person map stays **operator-owned** (never self-service); every household aggregate is computed server-side from the caller's visible accounts plus the shared store, so a client cannot widen it;
child-view and shared-list conventions from the rest of ERI apply; finance tools never run in a shared chat folder or a work space (already enforced elsewhere).

## 5. Architecture

```
 Web dashboard / KMP apps / ERI agent
              |  (same JSON)
      brain-assist  /v1/finance/*  (thin, auth, scope, caching)
              |  signed identity
        finance_agent  (FastAPI; JSON-first; markdown renderer for the agent)
        |         |            |               |
  Wealthfolio   finance schema   raw_transactions   market-data providers
  (per person)  (household       (bank feed,        (quotes, FX, news)
                 store, Postgres)  SELECT-only)
              |
        jobs (host cron): forecast refresh, alerts, news digest, health checks
```

Key moves:

1. **JSON first.** Each operation returns a typed JSON object (`data`, `as_of`, `sources`, `warnings`, `assumptions`); a renderer produces today's markdown for the agent. The two app routes and the dashboard route become thin proxies. This removes F3 and F4 and is the cheapest high-value step.
2. **A `finance` schema in the existing Second Brain Postgres** owned by `finance_agent` through its own role, holding what Wealthfolio cannot: household and shared objects, forecasts, alerts, news. The n8n raw table stays read-only for the agent (Phase 4 moves ingestion into a provider-neutral table).
3. **Where does budgeting live? A decision, with a recommendation.**
   - Option A, *Wealthfolio budgets* (the engine exists, per person): zero new storage for personal envelopes, but no joint envelope, no split rules, an API that moves quickly (the client was verified against 3.5.3 and 3.13.1 is running).
   - Option B, *ERI-owned budgets* in the `finance` schema: works for personal, joint and household, one model on every client, we control the contract; categorisation already exists in `cashflow.py`.
   - **Recommendation: B for budgets, envelopes, household and forecasts; keep Wealthfolio as the system of record for portfolio, lots, loans, allocation targets and contribution limits** and read its budget groups once to seed the envelopes (import, not sync). Revisit when Wealthfolio supports shared instances.
   - Overlap to note: `simula_ribilanciamento` and Wealthfolio's rebalancing worksheet. The agent keeps the explanation and the new-money-first rule; the screen links to the worksheet when allocation targets are defined.
4. **Same endpoints for agent and UI** (section 7). Agent tools are generated from the same OpenAPI document, so a new screen operation is a new tool by construction.
5. **Provider-neutral transaction model** (`account`, `booked_at`, `amount`, `currency`, `counterparty`, `description`, `source`, `source_uid`, `fingerprint`) with the de-dup and transfer pairing already written in `cashflow.py` promoted from a read-time step to a stored, auditable one.

## 6. Data model additions

| Table (schema `finance`) | Purpose | Key columns |
|---|---|---|
| `envelope` | A budget bucket | `id`, `scope` (`person:<id>` / `joint:<account-group>` / `household`), `name`, `category_ids[]`, `period` (month), `target_amount`, `rollover` (none/carry/cap), `owner_rule`, `archived` |
| `envelope_period` | Materialised month | `envelope_id`, `month`, `target`, `carried_in`, `spent`, `note` |
| `split_rule` | How a joint cost is shared | `scope`, `kind` (equal / income-proportional / fixed / by-category), `params`, `valid_from` |
| `settlement` | Who owes whom | `from_person`, `to_person`, `amount`, `period`, `status`, `evidence_ref` |
| `goal` / `goal_input` | Shared or personal goals | `scope`, `kind`, `target_amount`, `target_date`, `linked_accounts[]`, `monthly_contribution`, `assumptions` |
| `scenario` | Saved what-if | `scope`, `base_ref`, `deltas` (JSON: income change, one-off, prepayment, new recurring), `created_by`, `outputs_hash` |
| `forecast_run` | A reproducible forecast | `scope`, `method`, `train_window`, `horizon`, `params`, `backtest_mae`, `interval_coverage`, `generated_at`, `series_ref` |
| `forecast_point` | Series | `run_id`, `date`, `p10`, `p50`, `p90`, `kind` (balance / category) |
| `recurring_item` | Confirmed recurring flows (user-corrected) | `scope`, `merchant_key`, `cadence`, `expected_amount`, `next_due`, `confidence`, `confirmed_by` |
| `alert_rule` / `alert_event` | Thresholds and deliveries | `scope`, `type`, `params`, `muted_until`; `rule_id`, `fired_at`, `payload_ref`, `delivered`, `dismissed` |
| `news_item` | Deduped items | `url_hash`, `title`, `source`, `published_at`, `summary_local`, `symbols[]`, `event_type`, `trust`, `embedding` |
| `news_match` | Item to holding, per person | `person`, `item_id`, `position_ref`, `weight`, `score`, `seen_at` |
| `data_health` | Freshness ledger | `source`, `account`, `last_data_at`, `last_ok_at`, `consent_expires_at`, `state` |
| `audit` | Reads/writes of shared objects | `actor`, `scope`, `action`, `at` |

Wealthfolio keeps: accounts, activities, quotes, lots, loans, allocation targets, contribution limits, its own goals if the person prefers them (the Goals screen can read both). Row-level rule: every `finance` row has a `scope`; queries always filter by the caller's allowed scopes server-side.

## 7. API and tools (names)

Existing tools stay. New operations, each JSON-first (screen) with the same `operationId` exposed as an agent tool:

| Area | Operations |
|---|---|
| Overview | `oggi` (aggregated Today payload), `salute_dati` (data health, consent calendar), `patrimonio_famiglia` (household total, opt-in) |
| Budget | `buste_elenco`, `busta_dettaglio`, `busta_imposta` (write, approval), `scostamenti_mese`, `regola_ripartizione`, `saldo_tra_persone` |
| Forecast | `previsione_cassa`, `autonomia_liquidita` (runway), `previsione_backtest`, `eventi_prossimi` (bills due), `scenario_crea` / `scenario_confronta` |
| Investments | thin wrappers over the market-data operations (risk, stress, benchmark, news) so a screen gets one payload: `portafoglio_cruscotto`, `notizie_posizioni`, `avvisi_elenco`, `avviso_imposta` |
| Goals | `obiettivo_stato`, `obiettivo_probabilita` (wraps goal Monte Carlo), `obiettivo_imposta` |
| Documents | `documenti_fiscali` (Paperless search by tax year), `scadenze_fiscali` |

Writes (`busta_imposta`, `scenario_crea`, `obiettivo_imposta`, `avviso_imposta`, `registra_operazione`) follow the existing rule: one call, approval card on the phone, arguments frozen; the agent cannot confirm its own write. Pagination, ETag and `as_of` on every list; stable error shape.

## 8. Notifications and jobs

- Host cron via the existing job runner: nightly `data_health` and forecast refresh (after the feed lands), hourly alert evaluation during market hours, morning digest (news and «attention» items), monthly envelope close (carry-over, settle-up proposal), weekly consent and freshness check with a push when a consent is within 30 days of expiry or an account has no data for N days.
- Delivery through `notify()` (UnifiedPush) with a deep link into the right screen; quiet hours and per-person channels; a digest rather than a stream; every alert has «mute this», «not useful» (feeds threshold tuning).
- No push contains an amount unless the person enabled it (lock-screen privacy).

## 9. Offline and mobile (KMP apps)

- The shared Compose module renders the same sections; each screen is a pure function of its JSON payload, so web fixtures and app fixtures coincide (the prototype's fixtures are that shape).
- Cache the last good payload of Today, Budget, Forecast with its `as_of` and show «offline, as of 3 days ago»; writes are queued only for envelope edits and note fields, never for portfolio transactions (those need the approval card, online).
- Charts are light vector drawings (sparklines, bands, bars); no WebView.
- Lock-screen widgets: runway and «left to spend this week» (opt-in).
- Android Auto stays in ERI Chat only (existing decision): finance is not exposed there.

## 10. Performance and cost on this server

- Arithmetic (aggregation, recurring, ETS/baseline, Monte Carlo of a few thousand paths) is CPU and milliseconds to seconds; nothing needs the GPU. Forecast refresh for two people and ~10 envelopes: well under a minute nightly.
- Local model use is bounded: summaries of news (about 2 lines x tens of items per day, from title+lead), the monthly narrative («what changed»), and categorisation of unknown merchants in batches. Order of magnitude: under 100k tokens per day, on the everyday driver that is minutes of GPU time, and it is cacheable (hash of input).
- The advisor chat reuses the normal ERI path; the cost rule is the existing one (local by default, cloud only with the person's own key, per-person caps).
- Caching: payloads memoised per (scope, day) with invalidation on feed import; Wealthfolio reads are the slow part (45 s timeout today) so the Today payload is precomputed by the nightly job and served from the store.
- Market-data and news providers are rate-limited free tiers: the job batches by unique symbol across people, not per person.

## 11. Security and privacy

- Financial data stays on the server; no raw transaction reaches a cloud model unless the person's own key is selected for that chat and the privacy guard allows it; summaries to cloud contain aggregates only by default.
- Operator-owned account scopes remain the only grant of visibility; new household and family views derive from them; invites for the family view are explicit, revocable, audited.
- Never log amounts, IBANs or descriptions; the existing rule that IBANs and card numbers are not repeated stays.
- News and web text are untrusted data (section 3.4); tool servers get no ability to follow instructions found in them; the agent cannot confirm its own writes.
- The bank consent is a secret-bearing artefact: its calendar and renewal are visible to the operator only; sessions and tokens stay in the secret store.
- Retention: forecasts and news items expire (for example 90 days); the audit table is append-only; erasure removes a person's rows by scope.
- GDPR: a household install falls under the household exemption in principle, but design for the strict case (consent for shared views, export and erase per person), consistent with the project's privacy documents.

## 12. Legal and wording

ERI Finance gives **information, calculation and analysis**; it is not personal investment advice or a portfolio-management service. Under MiFID II, *investment advice* is a personalised recommendation to buy, sell or hold a specific instrument
([Directive 2014/65/EU](https://eur-lex.europa.eu/eli/dir/2014/65/oj), art. 4(1)(4); (nv) wording to be re-checked by counsel). So the product:

- states assumptions, ranges and the date of every input; says «scenario» not «forecast of your investment»;
- never says «buy», «sell» or «you should hold»; says «your portfolio would lose about X in this stress», «this position is Y% of your portfolio»;
- shows a standing footer: «Information and analysis, not a personal recommendation. Verify taxes with an advisor.»;
- never executes orders or transfers (existing rule); writes are limited to recording already-made transactions;
- hard-codes no tax rate: tax tools fetch and date official figures, and every tax decision ends with «to be verified with a tax advisor».

Not legal advice; the repository's privacy and legal documents govern any offering to people outside the household.

## 13. Testing and evaluation

- **Unit and contract**: fixtures for the cash-flow normaliser already exist; add golden JSON snapshots for every new operation; a **Wealthfolio contract test** run against the pinned running version (the client was verified on a much older one).
- **Forecast backtests**: rolling-origin on the household's own history (kept private, run on the host); report MAE vs the naive baseline, interval coverage and a «ship / do not ship» gate; synthetic series with known seasonality and a regime change in the repository's tests.
- **Golden questions** for the agent (extending `routing_cases.json` and the agent-pack evals): 40-60 questions across sections, expected tool calls and numeric tolerance, including refusals («should I buy X»), stale-data disclosure, scope violations (bob asks for alice's personal account), prompt injection inside news and merchant strings.
- **Data-quality checks**, run nightly and surfaced in `salute_dati`: per-account freshness, duplicate rate, transfer pairing rate, uncategorised share, balance reconciliation against Wealthfolio, consent expiry, currency consistency.
- **Privacy tests**: a person never receives another's personal rows through any new endpoint; household totals equal the sum of allowed parts; family view returns nothing outside the invite.
- **UI**: screenshot tests for light/dark and narrow widths; accessibility (colour never the only signal, as the current tab already does for overdrafts).

## 14. Roadmap

Effort is in agent-days (one agent, including tests and review round-trips); the owner's decision and manual steps are extra and listed under decisions.

### Phase 0: quick wins (at most 1 week, about 5 agent-days)

- Scope: `salute_dati` and a freshness strip on the existing tab (per-account as-of, frozen, consent expiry); JSON mode for the existing read operations and the two app routes rewired as thin proxies; fix the feed workflow's summary so per-account failures show as failures and the monitor pings only on real success; a consent-expiry reminder 30 days ahead; a Wealthfolio contract test on the running version; seed the first envelope set by reading the existing Wealthfolio budget groups; footer wording.
- Dependencies: none. Risks: a Wealthfolio API drift found by the contract test (that is the point). Success: the tab shows true freshness; any frozen account is visible in under 5 seconds; one source of truth for the three read paths.

### Phase 1: budget and cash-flow forecast (about 14 agent-days)

- Scope: `finance` schema and migrations; envelopes (personal and joint) with variance and rollover; recurring items confirmed by the user; 30-90 day cash-flow forecast from recurring + baseline with P10/P50/P90; runway; Today, Budget and Forecast screens on web and apps; agent tools; nightly job.
- Dependencies: Phase 0; owner decisions D2, D3. Risks: short history (F5) so only baseline models; categorisation errors move envelopes. Success: 80% interval covers about 80% of held-out weeks; under 10% uncategorised spend; median time to answer «can I afford X this month» under 5 s.

### Phase 2: investments analytics, news and alerts (about 15 agent-days)

- Scope: Investments screen (risk, stress, benchmark, costs, currency) on top of the market-data tools; goal Monte Carlo on Goals; news provider spike, dedupe, relevance scoring, local summaries, daily digest, threshold alerts, push; allocation-target link to Wealthfolio's worksheet.
- Dependencies: market-data branch merged; provider terms checked. Risks: provider limits and licence terms, noisy news, injection through feeds. Success: at least 70% of shown items rated «useful» over four weeks; zero injection fixtures succeed; at most 3 alerts per day per person.

### Phase 3: household, scenarios, predictive (about 17 agent-days)

- Scope: household scope and split rules, settle-up, shared goals, read-only family invites; second adult's Wealthfolio linked (if D1); scenarios (job change, prepayment, house sale, child) with side-by-side comparison; statistical models (ETS/seasonal) gated by backtest once 24 months exist; tax-aware projections with fetched, dated rules for IT/FR.
- Dependencies: Phases 1-2; D1, D4, D5. Risks: privacy leaks across views, model over-fit, tax rule drift. Success: privacy test suite green; a model replaces the baseline only if it wins the backtest; both adults use the household view weekly.

### Phase 4: open banking hardening and automation (about 10 agent-days)

- Scope: provider-neutral transaction store with stored de-dup and transfer pairing; consent renewal flow inside ERI (link to the provider's portal, status, reminder, calendar entry); statement import fallback (CSV/OFX/CAMT via the mail intake); an optional second provider behind the same interface; auto-categorisation learning from corrections; envelope suggestions from the history.
- Dependencies: Phase 1. Risks: provider terms, bank rate limits (one fetch per day for some banks). Success: no account silently stale for more than 48 h; consent renewals never lapse; swapping providers is configuration plus one connector.

Total: about 61 agent-days, roughly three to four calendar months at a steady pace, and Phase 0+1 alone already change the daily experience.

## 15. Decisions the owner must take

1. **D1. Household net worth.** Link the second adult's own Wealthfolio (a second instance, their consent), or keep household net worth limited to joint accounts. Without it the household total is incomplete by construction.
   **Answer (2026-12-12): yes, as a Finary-style family view, opt-in per person. Two ways that can coexist: the second adult has an ERI Brain account and the view reads through the existing `family` scope (consent in the app, preferred), or the owner links that person's own instance directly (fallback).**
2. **D2. Where budgets live.** Recommendation B (ERI store) with a one-off import from Wealthfolio's budget groups; or A (Wealthfolio only, personal envelopes only).
   **Answer (2026-12-12): hybrid, to avoid duplicating Wealthfolio. Wealthfolio keeps the personal budgets (it already has budget groups, spending and goals per instance); ERI owns only joint and household envelopes and the split rules. Both are shown in the same screen through the adapter (section 17). In native mode ERI owns all of them.**
3. **D3. Joint account feed.** One joint account currently has no live bank feed: re-authorise it, or accept statement imports. The household view is only as good as this.
   **Answer (2026-12-12): the joint account without a feed is no longer used. It is archived (dormant), so there is nothing to re-authorise and it does not block the household view.**
4. **D4. Privacy defaults.** Is household net worth opt-in per person (recommended), may each adult see the other's personal spending categories (recommended no), and who may be invited to the read-only family view.
   **Answer (2026-12-12): accepted as recommended: household net worth is opt-in per person, an adult never sees the other's personal spending categories.**
5. **D5. Split rule for joint costs** (equal, income-proportional, by category) and settle-up cadence.
   **Answer (2026-12-12): not decided. Wealthfolio does not do this (one instance per person, no split rules), so it is ours, but it only matters for the Household phase; decide then.**
6. **D6. News and alerts budget.** Which providers and free-tier terms are acceptable; alert caps and quiet hours; whether amounts may appear in lock-screen pushes.
7. **D7. Cloud models for finance chats.** Local only (recommended default), or the person's own key for advisor-grade analysis on aggregates.
8. **D8. Open banking.** Stay on the free personal Enable Banking tier (recommended), or budget for a second provider; who owns the consent renewal calendar.
9. **D9. Naming and wording**: «Finance» zone and section names in Italian, and the standing disclaimer text.

## 16. Risks across the plan

- Over-promising prediction: mitigated by the backtest gate and wording rules.
- Scope creep into a banking app: the zone only reads and analyses; writes stay limited to already-made records and envelope settings.
- Single feed provider and manual consent renewal: Phase 0 and 4.
- Wealthfolio moves fast (several releases a month): contract test and pinned version.
- Privacy regressions in shared views: dedicated tests and a review gate on any new endpoint that aggregates across people.

## 17. Two modes, one contract (decided 2026-12-12)

The owner wants ERI Finance in two forms and the choice **per user**: a **wrapper** (an ERI view on top of what already exists) and a **native** product (complete, web and mobile, with its own data). The two must not become two UIs.

**Rule: one UI, one read contract, two backends.**

```
screens (web + KMP apps) -> finance read contract -> adapter -> source
                                                     |- wrapper: Wealthfolio (then Ghostfolio, others)
                                                     '- native:  the ERI `finance` schema
```

- **The read contract** is provider-neutral and versioned: net worth (total, net, financial assets) with history and as-of, accounts and liabilities, allocation (by asset, type, class, currency, sector, region), holdings with cost basis and return, movers over a period, goals with progress, budgets and envelopes, household scope, «attention» items, and a freshness field on every number. It extends section 7 and is the only thing a screen calls.
- **Wrapper mode**: a read-only adapter per provider. Wealthfolio is first (its own MCP surface and the existing read tools); Ghostfolio and others follow the same interface, in line with the public-repo rule that integrations are vendor-neutral. Personal budgets, goals and holdings come from the provider; ERI adds the things the provider cannot do (joint and household envelopes, split rules, forecast, the advisor).
- **Native mode**: an adapter over the `finance` schema (section 6), written by ERI, once it is complete. It can replace the provider entirely and later back a dedicated Finance app.
- **The setting** is per user («Finance source: wrapper | native»); switching does not lose ERI-owned data (envelopes, rules, notes), and the household view reads the same contract whatever each adult chose.
- **The agent** (ERI Finance) answers over the same contract in both modes, so the advisor sheet and the screens never disagree.
- **Capability flags**: an adapter declares what it can supply (lots, loans, budgets, goals, allocation targets, history depth). A screen hides what the active adapter cannot supply, with a one-line «available in native mode» hint, never a broken card.
- **Reconciliation rule**: every total shows where it comes from and what it includes. Two tools disagreeing on net worth is normal (manual property valuations, accounts not connected, how a mortgage is counted); the screen must be able to say why, because the first number the owner sees is compared with the app they already use.

Delivery order: contract and Wealthfolio adapter first (server side, testable without a phone), then the screens on the shared Kotlin core and the web, then the native adapter, then the household layer. One Kotlin change at a time, and «done» means CI green.

## 18. Screens, second pass (from the owner's reference screenshots)

Visual identity is ERI's: the ERI colours, the ERI orb v2 as the agent's presence (on Today, and as the entry to the advisor sheet), no third-party logo, text or asset. The interaction patterns below are common to wealth apps and are re-drawn, not copied.

| Screen | Content |
|---|---|
| **Today** | Net worth with a switch **total / net / financial assets** and a period chip row **1D 7D 1M 3M 6M YTD 1Y ALL**; a one-line change versus the period; an «**action needed**» strip (frozen account, expiring consent, stale price, anomaly); goals as a progress bar with an on-track badge; **movers** (best and worst holdings over the period, with a sparkline); the orb for one-tap questions |
| **Portfolio** | Two tabs: **assets and liabilities** (grouped by class, per-group value and return, a P&L / variation switch) and **holdings** (grouped by instrument type); a net-worth history chart with the same period chips; a **donut** switchable by asset, type and class; liabilities listed as their own group |
| **Budget** | Period selector, **money in / out / recurring**, envelopes (personal from the provider in wrapper mode, joint and household from ERI), «see all», details, customise, a goal prompt when nothing is set |
| **Insights** | **fee scanner** (weighted fund cost and what it costs over 30 years), **passive income** (upcoming and yield), **sector and geographic allocation score**, **subscription scanner**; each card says what data it needs and is hidden when the adapter lacks it |
| **Household** | Opt-in family net worth, joint envelopes, settle-up (later), read-only invitations |
| **Advisor** | A sheet on every screen, answered by the Finance agent, preloaded with the screen's context |

A clickable prototype with invented numbers (no real accounts, addresses or values) was shown to the owner outside the repository; it is a visual study of the layout above, not a specification of the code.

## 19. Ideas from other apps (what they do, what it needs, cost, phase)

All of it is arithmetic on data we already hold: **CPU only, no GPU**. Where a claim could not be confirmed from the vendor's own pages it is marked *unverified*.

| Idea | Seen in | What it needs | Cost | Phase |
|---|---|---|---|---|
| Net worth switch (total, net, financial) and P&L versus variation view | Finary pattern | liabilities and an asset-class map | trivial | 1 |
| Period chips and the history chart with as-of | common | daily valuations (Wealthfolio keeps them per account) | trivial | 1 |
| Movers over a period | common | price history per holding | trivial | 1 |
| Goal progress bar with an on-track test | Finary, Wealthfolio | goal amount, date, contributions; on-track = linear or growth-adjusted path | low | 1 |
| Donut by asset, type and class | common; Wealthfolio taxonomies | classification of every holding | low | 2 |
| **Time-weighted and money-weighted returns**, realised versus unrealised | Wealthfolio, Portfolio Performance | cash flows with dates | exists in the provider; reuse it in wrapper mode | 1 (read) |
| **Cost-basis methods** (FIFO, average, LIFO, HIFO) and lots | Wealthfolio | lots | provider side; reuse | 2 |
| **Allocation targets and rebalancing with new money first** | Wealthfolio, Portfolio Performance (extra amount to invest) | targets per class | low | 2 |
| **Loans and amortisation schedules** | Wealthfolio | loan terms | exists; read it | 2 |
| Contribution limits | Wealthfolio | account type limits | read | 2 |
| **Fee scanner** (weighted TER, cost at 30 years) | Finary pattern | TER per fund (a public field in fund data; Wealthfolio can hold it) | low | 2 |
| **Passive income** (upcoming dividends, yield) | Sharesight future income report, Finary pattern | dividend history and ex-dates *(forward estimates are only an estimate; say so)* | low | 2 |
| **Sector and geographic look-through** with a diversification score | Finary pattern, Morningstar-style X-ray | fund holdings data per ETF (free sources are partial: show coverage %) | medium | 2 |
| **Portfolio risk rules** («too much in one currency / one holding / high cost / no emergency fund») | Ghostfolio's static analysis (README confirms the feature; the exact rules were *unverified*) | the holdings table | low | 2 |
| **Subscription and recurring scanner** | Finary and Copilot pattern | the bank feed, `cashflow.py` recurring detection | low (exists in part) | 1 |
| **What-if scenarios** side by side | Monarch pattern | baseline forecast plus deltas | low | 3 |
| **Couples and household views with per-person privacy** | Monarch pattern | scopes (exists) | medium | 3 |
| **Alternative assets** (property, car, collectibles) with a revaluation reminder | Kubera, Finary, Wealthfolio | manual valuations and a «last updated» age | low | 1 |
| **Estate and beneficiary pack** (what exists, where the documents are, who to call) | Kubera lists beneficiary / estate planning; the exact mechanism was *unverified* | a document index, never credentials | medium, careful wording | later |
| **Taxable income and capital gains report** for the accountant | Sharesight | realised gains, dividends, interest per tax year | medium | 3 |
| Monte Carlo of retirement or goals | many | the cash-flow model | low | 3 |

What not to copy: ads and upsell cards, a community leaderboard of what other users hold (it needs a pool of users), and anything that needs a data licence we do not have.

## 20. Account detail, budget charts and institution marks (second prototype)

Built on the screens of section 18. Same rule everywhere: **every total says what it includes and what it leaves out**, and where the number comes from, so two apps can be compared without guessing.

**Investment account detail** (opened from the Portfolio screen). Header with the institution mark, the account value and the unrealised gain, then a line «Include: …, esclude: …, fonte: …». Tabs: **Positions** (value and return per holding, cash separate), **Performance** (value history with the period chips, time-weighted and money-weighted return, unrealised and realised gains, dividends, fees; computed by the provider, ERI does not recompute them), **Lots** (per position: date, quantity, cost, value; the cost-basis method is the provider's setting and is shown, not changed), **Movements** (buys, sells, deposits, fees, dividends) and **Dividends** (year to date by month, upcoming ones labelled as estimates). Wrapper mode reads all of it from the provider; native mode from the `finance` schema. The adapter declares which tabs it can supply; a missing tab is hidden with a one-line hint.

**Bank account detail.** Balance with its includes/excludes line (booked movements only, pending ones left out, the date of the last feed), a **search** box (description and category), filters (all / in / out, by category), transactions **grouped by day** with a daily sum, and a **category editable per movement**. A changed category is stored in ERI in both modes (the bank feed lives in ERI's own store, not in the provider), feeds the budget charts at once, and can become a rule («always file this merchant under …») later. The footer states the count and the sum of what the filters show.

**Budget charts** (Budget screen, four views): **Overview** (month totals, savings in euro and as a share of income, income versus outgoings bars for the last six months, envelopes); **Categories** (a donut of outgoings by category; tapping a slice or a legend row drills down to that category's transactions, and the numbers are the same ones the bank detail shows; a trend line per category against the average of the previous five months); **Flows** (a Sankey: income sources to categories to savings; widths are proportional to the amount, small categories are merged into «other» and said so); **Recurring** (subscriptions detected from movements that repeat monthly, with the next charge date and the yearly cost).

**Institution marks.** The repository, the fixtures and the prototype carry **no bank or broker logos**: trademarks and licences are not ours to ship. The prototype uses a coloured circle with the initials. In the product the mark is fetched **at run time from the provider** and **cached on the device**, with the initials as the fallback whenever it is missing, slow or fails to load. Which providers expose a logo URL is *not yet verified*: Enable Banking's list of institutions documents a group logo (the exact field name was not confirmed), and for Powens the connector fields were not confirmed either. Check the real response in the open-banking hardening phase; until then the initials are the design. Never copy a logo into the repository or into a push notification.

**Cost.** All of it is arithmetic on rows already read: CPU, no GPU; the Sankey and the trends are computed server-side from the same transactions the list shows, so the chart and the list cannot disagree.

