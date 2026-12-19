# ERI Finance: which charts, which libraries, which algorithms

Status: research and recommendation, no code, no flag. Date: 2026-12-13.
Scope: the technical layer under the finance evolution design (`2026-12-finance-evolution.md`, sections 17-20: one contract, two modes, wrapper and native). That document says *what* the screens are; this one says *how to draw and compute* them.
Privacy: every number below is invented. No real account, holding or amount appears here.
"Unverified" means: not confirmed from the vendor's own pages in this research. Nothing here is tax or investment advice.

## Riepilogo in italiano

- **Web:** niente nuova libreria pesante. Il dashboard serve già le librerie dalla cartella `vendor/` (niente CDN, per privacy) e ha già D3. Raccomando **D3 + SVG** (con `d3-sankey`) per quasi tutti i grafici, e **uPlot** (45 KB) solo per storici lunghi. ECharts è più ricco ma pesa circa 1 MB e disegna su canvas, meno accessibile.
- **Mobile:** estendere il kit di grafici già presente in `core/designsystem` (Canvas in `commonMain`, 200 righe) invece di dipendere da una libreria giovane. KoalaPlot (MIT, con artefatti iOS) è la riserva se servono assi e legende pronti.
- **Condivisione:** i dati e i calcoli leggeri stanno nel codice comune Kotlin; i grafici sono nativi per piattaforma; web e mobile leggono lo **stesso contratto JSON**, con vettori di prova condivisi.
- **Calcoli pesanti** (Monte Carlo, XIRR su molti flussi, look-through) sul server, solo CPU. **Calcoli leggeri** (sparkline, periodi, drawdown) anche sul dispositivo.
- **Insidie principali:** TWR contro MWR danno risultati opposti con versamenti prima di un calo; XIRR può non convergere; i dati di look-through gratuiti sono parziali (mostrare la copertura in %).

## 1. Constraints that decide the choices

| Constraint | Source in this repo | Consequence |
|---|---|---|
| Web libraries are **vendored**, never loaded from a CDN | `mem0-dashboard/vendor/README.md` (privacy: a CDN tells a third party when you open the page) | the chart library must ship as a file we can vendor and verify |
| Strict CSP, no bundler in the dashboard | `mem0-dashboard/nginx.conf`, vanilla JS in `js/` | prefer a small library or plain SVG over a build-time dependency tree |
| D3 is already vendored | `mem0-dashboard/vendor/d3/` | zero new dependency for most charts |
| Mobile charts exist: `LineChart`, `Sparkline`, `RingGauge`, `ShareBar` (Compose Canvas, `commonMain`) | `apps/brain-android/core/designsystem/.../ui/components/Charts.kt` (about 200 lines) | extend it; same look as the rest of the design system and the orb |
| iOS shares the Kotlin core | `app-ios-*` modules | any chart code must be `commonMain` or have an iOS artifact |
| Licence MPL-2.0 | repository licence | MIT, BSD, ISC and Apache-2.0 dependencies are compatible; CC BY-SA data stays out of the repository |
| CPU only, no GPU | finance evolution design: the arithmetic is aggregation, baselines and a few thousand simulated paths | all algorithms below run in milliseconds to seconds on a CPU |
| Accessibility | the UX and accessibility audit of the clients (contrast, touch targets, labels; PR `48301f25b`) | every chart gets a text summary and a table alternative; colour is never the only signal |

## 2. Charts

### 2.1 Catalogue (the question each chart answers)

| # | Chart | Answers | Data shape | Notes |
|---|---|---|---|---|
| 1 | Line or area, with period chips (1D to ALL) | how did the total move | `[(date, value)]`, up to a few thousand points | downsample on the server (LTTB, 2.4); show `as_of` |
| 2 | Sparkline | trend at a glance in a list row | 20-60 points | no axes, no tooltip; screen readers get «up 3.2 % over 30 days» |
| 3 | Donut | split by asset, type or class | `[(label, value)]` sorted | merge the small tail into «Others»; always list the values beside it |
| 4 | Treemap | which holdings dominate, two levels (class > holding) | tree with values | needs a minimum tile size; label only tiles that fit |
| 5 | Bars: income vs outcome per month | am I saving | `[(month, in, out)]` | out as negative bars or paired bars; net line optional |
| 6 | Sankey | where does the income go | nodes and weighted links | at most about 25 nodes on a phone; sort by value |
| 7 | Waterfall | what moved the total between two dates (contributions, gains, FX, fees) | ordered deltas | colour plus sign plus label |
| 8 | Calendar heatmap | spending or dividends by day | `[(date, value)]` | quantile colour scale, not linear |
| 9 | Drawdown (underwater) | how deep and how long were the falls | derived from the value series | 2.4 |
| 10 | Rolling returns (1y, 3y) | how stable is the return | derived | window on trading days |
| 11 | Correlation matrix | do my holdings move together | N x N | only for N below about 15; use a diverging scale with numbers |
| 12 | Efficient frontier | risk and return trade-off | sample portfolios | educational only; estimation error is large (3.9) |
| 13 | Fan chart (Monte Carlo) | range of outcomes of a goal | percentile bands per date | 10/25/50/75/90, with the assumptions printed next to it |
| 14 | Bullet chart | budget envelope: spent, target, forecast | 3 numbers | beats a gauge: compact and comparable |
| 15 | Stacked area of allocation over time | how did the mix drift | `[(date, class, value)]` | max 6 series |
| 16 | Candles or OHLC | only for single-instrument detail | OHLC | optional, phase 3 |

### 2.2 Web options (all must be vendorable)

| Library | Licence | Fit | Limits |
|---|---|---|---|
| **D3** (already vendored) + `d3-sankey` | ISC; d3-sankey BSD-3-Clause (*unverified in this research*) | full control, SVG output, so every mark is a DOM node with `aria-label` and can be styled with the design tokens | we write each chart; more code than a config-driven library |
| **uPlot** | MIT ([project page](https://leeoniya.github.io/uPlot)) | about 45 KB, canvas, very fast time series; in an independent benchmark it leads on lines (9 ms at 100k points) and collapses on scatter ([ApexCharts benchmark](https://apexcharts.com/blog/javascript-chart-library-benchmark/), vendor-run, read with care) | time series only, canvas (needs a text alternative) |
| Apache ECharts | Apache-2.0 | the widest catalogue: sankey, treemap, heatmap, calendar, ARIA option ([handbook](https://echarts.apache.org/handbook/en/best-practices/aria)) | about 1 MB for a custom build is typical (*size not measured here*); canvas by default; no built-in keyboard navigation of data points (third-party guide, unverified); ARIA must be registered explicitly |
| Observable Plot | ISC | concise marks, good for exploration; 85-94 kB gzip according to [TanStack's comparison](https://tanstack.com/charts/latest/docs/comparison) | built on D3 anyway; little reason to add it |
| Chart.js | MIT (from memory, *unverified*) | familiar, broad | canvas; sankey and treemap are plugins |
| visx | MIT (from memory, *unverified*) | React-only | the dashboard has no React |

**Recommendation (web): D3 on SVG for charts 2-15, uPlot only for the long history line (chart 1) when a series passes about 5,000 points.** Reasons: no new dependency for the common case, SVG gives accessible marks and crisp output at any zoom, the design tokens (ERI colours, dark and light) apply directly, and it fits the vendoring rule. If the team later wants a declarative catalogue and accepts the weight, ECharts is the fallback, vendored and tree-shaken (its own docs say the renderer must be imported explicitly).

### 2.3 Mobile options (Compose Multiplatform: Android, iOS, desktop)

| Library | Licence | Targets | State |
|---|---|---|---|
| **Own kit on Compose Canvas** (extend `Charts.kt`) | MPL-2.0 (ours) | everything Compose runs on | exists for line, sparkline, ring, share bar; add area, donut, bars, waterfall, heatmap, bullet; sankey and treemap are layout code plus `Path` |
| [KoalaPlot](https://koalaplot.github.io/docs) | MIT ([Maven Central](https://central.sonatype.com/artifact/io.github.koalaplot/koalaplot-core)) | Android, desktop, web and **iOS artifacts** (last release shown: November 2025) | line, bar, pie, radar listed; no sankey or treemap seen; the full chart list was not confirmed |
| [Vico](https://klibs.io/project/patrykandpatrick/vico) | Apache-2.0 ([Maven Central](https://central.sonatype.com/artifact/com.patrykandpatrick.vico/compose)) | Compose Multiplatform; the listing shows Android, JVM, Kotlin/Native, Wasm, JS; **iOS not named explicitly, so unverified** | strong on line and column; the artifact was renamed in version 3 |
| [Compose Charts](https://klibs.io/project/ehsannarmani/ComposeCharts) | **inconsistent**: the README says Apache-2.0, the [Maven POM](https://central.sonatype.com/artifact/io.github.ehsannarmani/compose-charts) says MIT | Android, desktop, iOS, Wasm | read the repository `LICENSE` before any use; line and column support was not confirmed |
| [Kandy](https://github.com/Kotlin/kandy) (JetBrains, on Lets-Plot) | Apache-2.0 (secondary source) | notebooks and JVM; **Compose Multiplatform and iOS not confirmed** | made for data analysis, not for app UI |

**Recommendation (mobile): extend our own Canvas kit in `commonMain`**, and keep KoalaPlot as the reserve if axes and legends become a time sink. Reasons: the chart set we need (waterfall, bullet, sankey, heatmap, treemap) is mostly absent from the libraries, every library listed is young or has an open licence or iOS question, and we control semantics (TalkBack and VoiceOver descriptions), animation and the orb-based look. Cost: roughly one chart per day for an experienced agent once the axis and scale helpers exist (an estimate, not measured).

### 2.4 Sharing between web and mobile

1. **One contract.** The server returns series, tree and flow structures as JSON, already downsampled and rounded; the screens never compute finance (section 17 of the evolution design).
2. **Shared in `commonMain` Kotlin:** formatting (currency, percentages, locale), period arithmetic, drawdown and rolling-window helpers, nice-axis ticks, colour scales, the text summary of each chart. A tiny JavaScript port of the same helpers serves the web, checked against the same **golden vectors** (section 5) so the two cannot drift.
3. **Native rendering:** SVG with D3 on the web, Compose Canvas on the apps.
4. **Downsampling:** LTTB (largest-triangle-three-buckets) keeps the visual shape with 200-500 points; do it on the server for the history line, per requested width.
5. **Phone budget:** at most about 500 drawn marks per chart, redraw only on data change, no per-frame allocation in `Canvas` lambdas; measure on a mid-range phone before shipping (not measured here).
6. **Offline:** cache the last payload with its `as_of`; charts show «as of 3 days ago» (evolution design, offline section).

## 3. Algorithms

Each entry: what to compute, the traps, cost, where it runs. Server means the `finance-agent` (Python); device means Kotlin `commonMain`. Nothing needs a GPU.

### 3.1 Returns
- **Time-weighted return (TWR).** Chain-link sub-period returns between external cash flows: `prod(1 + r_i) - 1`. It removes the effect of when the person added or withdrew money. Trap: it needs a valuation on the day of every external flow; with daily valuations it is exact, with monthly ones it is an approximation. Cost: O(n). Server (the provider computes it in wrapper mode, reuse it).
- **Money-weighted return (MWR), XIRR.** The rate that sets the net present value of dated flows to zero, usually with an `actual/365` year. Traps: more than one root when flows change sign several times; no root when all flows have one sign; Newton can diverge, so bracket with bisection or Brent (`scipy.optimize.brentq`); very short periods explode when annualised: show the period return instead below one year. Cost: O(n) per iteration, about 50 iterations. Server.
- **Modified Dietz.** `(V1 - V0 - F) / (V0 + sum(F_i * w_i))` with `w_i` the share of the period left after the flow. Fast approximation when daily valuations are missing; wrong with large flows next to big moves. Device or server.
- **Which to show:** TWR to judge the strategy, MWR to judge what the person actually earned. They can differ in sign (test vector T3). Label both and say which one a number is.

### 3.2 Cost basis and gains
- **FIFO, LIFO, HIFO, weighted average (WAC).** Lot lists with partial sales. Traps: splits and mergers adjust quantity and unit cost, not total cost; fees change the basis; transfers between accounts keep the original date. The provider (Wealthfolio 3.10+ has lots and these methods) already does it: in wrapper mode read it, do not recompute.
- **Country methods (indication only, *unverified, from memory*):** France taxes securities-account gains with the weighted-average cost (PMP); Italy uses other rules by instrument. The method must be a setting per account and per country, never a constant, and the tax rates are never hard-coded: fetch and date official figures (evolution design, tax section), and end every tax statement with «to be verified with a tax advisor».

### 3.3 Income, costs, rebalancing
- **Dividend yield.** Trailing 12-month dividends divided by market value. Traps: special dividends inflate the yield; currency of payment versus the fund currency; withholding tax; accumulating funds pay nothing and must not show 0 % as «no income». Forward «upcoming» amounts are an estimate and say so. Server.
- **Cost drag (TER over 30 years).** `FV_gross - FV_net = P * ((1 + r)^n - (1 + r - c)^n)`, with `c` the weighted TER. Assumptions printed on screen (return, horizon). Trap: TER is not the whole cost (spread, tracking difference, transaction fees). Device.
- **Rebalancing with new money first.** Allocate the next contribution to the most underweight classes until all are inside a band (for example 5 percentage points or 25 % relative); only suggest selling if the person asks, because of tax. Traps: minimum lot sizes, fees, a held class with no target. Device or server.

### 3.4 Drawdown, rolling, correlation, frontier
- **Drawdown:** running maximum, then `value / max - 1`; report depth, date of the trough and days to recover. O(n). Device.
- **Rolling return:** window over trading days, annualise only for windows of a year or more. Device.
- **Correlation matrix:** Pearson on daily log returns aligned on common dates; trap: holdings with different calendars (funds priced in different time zones) give false low correlations; align on the later date. Server.
- **Efficient frontier (educational):** mean-variance optimisation is very sensitive to the expected-return inputs; show it with shrinkage (Ledoit-Wolf covariance) and a warning, never as a recommendation. [PyPortfolioOpt](https://pyportfolioopt.readthedocs.io) implements it (licence MIT from memory, *unverified*). Server, phase 3.

### 3.5 Forecasts and scenarios
- **Monte Carlo for a goal or for retirement.** Draw N paths (5,000-10,000 is plenty) of yearly or monthly returns, by **bootstrap of historical returns** (keeps fat tails) or a parametric model, with inflation, contributions and a withdrawal rule; report the **probability of success** and the 10/25/50/75/90 percentile bands, with the seed saved so a result can be reproduced. Traps: sequence-of-returns risk (average return hides the order); short histories; a fixed 4 % rule is a rule of thumb, not a law; correlation between stocks and bonds changes. Cost: vectorised NumPy, well under one second for 10,000 paths of 40 years. Server. Always print the assumptions and «not advice».
- **FIRE / goal on-track test.** Required capital = annual spend / withdrawal rate; on track compares the current path with the straight line to the goal date, or with the growth-adjusted path (evolution design, table in section 19).
- **Cash forecast.** Baseline first: «same day last month» and «same month last year»; add exponential smoothing with seasonality (Holt-Winters, `statsmodels`, BSD-3 from memory, *unverified*) only once **24 months** of history exist (finding F5 of the evolution design). Evaluate by backtest (MASE or sMAPE) and by interval coverage (an 80 % band should contain about 80 % of held-out weeks). Traps: salary on a weekend, one-off events, a feed gap read as «no spending». Server, nightly.
- **What-if scenarios** are deltas on the baseline (job change, prepayment): the same model with changed inputs, shown side by side.

### 3.6 Recurring spending and anomalies
- **Recurring detection:** normalise the merchant string (drop digits, dates, card suffixes), group, take the **median gap** between charges, accept a period if the gaps cluster within a tolerance (weekly 7 +/- 1, monthly 28-31, yearly 365 +/- 5) and the amount's coefficient of variation is below about 10 %; predict the next date. Traps: price rises (flag, do not break the series), merchants that change their descriptor, annual charges seen once. Server (`cashflow.py` has part of it).
- **Anomalies:** robust z-score per category with the median and the median absolute deviation (`|x - median| / (1.4826 * MAD)`), threshold around 3.5; compare with the same month of the previous year for seasonal categories. Trap: a category with a few points flags everything; require a minimum count and show «unusual for you» with the reason, not a verdict.

### 3.7 ETF look-through (sector and geography)
- **Needs:** the holdings of each fund (instrument, weight, sector, country) and a way to map identifiers (ISIN to instrument). **Free sources are partial.** Issuers publish holdings files on their own pages, usually downloadable ([overview of free and paid sources](https://www.dakota.com/resources/blog/where-to-find-etf-holdings-data-free-vs.-paid-sources)); the terms of the iShares, Xtrackers and Amundi pages were **not read** here. SEC N-PORT covers US-registered funds only, with a delay; it does not cover most UCITS. Aggregators advertise free tiers (for example [Eulerpool](https://eulerpool.com/financial-data-api/etf-data), vendor claim, coverage and redistribution terms unconfirmed). OpenFIGI for identifier mapping: *unverified*.
- **Design consequence:** each installation fetches the files for the funds it holds, caches them, and does not redistribute; the screen shows the **coverage in %** («78 % of this fund's weight classified») and falls back to the fund's own sector and country split. Server, weekly refresh. Cost: a few files per fund.

### 3.8 Currency and exchange rates
- Use one base currency per person and the **ECB euro reference rates** (daily, working days only; free reuse with attribution, *terms unverified here*) for everything routed through the euro; on weekends and holidays use the previous working day.
- Keep local-currency and base-currency return separate to show the **currency effect**; never convert a historical flow at today's rate.
- Valuations of foreign holdings use the rate of the valuation date; the freshness strip shows which rate date was used.

### 3.9 Charts that need derived data (summary)

| Algorithm | Input | Cost (CPU) | Runs on | Reuse (licence, from memory unless noted) |
|---|---|---|---|---|
| TWR, XIRR, Dietz | dated flows, valuations | ms | server (provider) | `scipy.optimize` (BSD-3), `numpy-financial` (BSD-3); Wealthfolio's own engine in wrapper mode |
| Lots and cost basis | transactions | ms | provider | Wealthfolio 3.10+ (read it) |
| Drawdown, rolling | value series | ms | device | write in `commonMain` (a few lines) |
| Correlation, frontier | return matrix | ms to s | server | `numpy`; PyPortfolioOpt (MIT) |
| Monte Carlo, FIRE | assumptions | under 1 s | server | `numpy` (BSD-3); write the engine (about 100 lines) |
| Cash forecast | monthly history | s | server, nightly | `statsmodels` ETS (BSD-3) |
| Recurring, anomalies | transactions | ms | server | write; `scipy.stats` for robust statistics |
| Look-through | holdings files | s per fund | server, weekly | issuer files; no library needed |
| Portfolio statistics report | return series | ms | server | [QuantStats](https://pypi.org/project/QuantStats) (Apache-2.0, confirmed by the listing; heavy dependencies: pandas, matplotlib, seaborn; take the formulas, not the package) |

All the licences above (BSD, MIT, ISC, Apache-2.0) are compatible with MPL-2.0; confirm each one in its repository before adding a dependency (*the licences marked «from memory» were not re-checked*).

## 4. Recommendation in one page

1. **Web:** D3 on SVG (already vendored) plus `d3-sankey`; uPlot for long histories. No ECharts for now.
2. **Mobile:** extend the Compose Canvas kit in `core/designsystem`; KoalaPlot as reserve.
3. **Shared:** one JSON contract, shared Kotlin helpers, a JavaScript twin of the same helpers, golden vectors in one file used by both test suites.
4. **Server (Python):** returns, Monte Carlo, forecasts, recurring detection, look-through refresh. **Device:** sparklines, drawdown, rolling, period switching, text summaries.
5. **Order of work** (to fit the phases of the evolution design): phase 1 charts 1, 2, 3, 5, 14 with TWR and XIRR read from the provider; phase 2 charts 4, 6, 7, 8, 9, 10 with look-through and the cost drag; phase 3 charts 11, 12, 13 with Monte Carlo and scenarios.

## 5. Golden vectors (invented numbers, for tests on both sides)

| ID | Case | Expected |
|---|---|---|
| T1 | Cost drag: 10,000 at 5 % gross for 30 years, cost 1 % | gross 43,219.42; net (4 %) 32,433.98; drag 10,785.45 |
| T2 | XIRR: -1,000 on 2020-01-01 and +1,100 on 2021-01-01 (366 days, `actual/365`) | 9.9714 % (`1.1^(365/366) - 1`) |
| T3 | Start 1,000; month 1: +10 % (to 1,100); deposit 1,000 (to 2,100); month 2: -10 % (to 1,890) | TWR -1.00 %; money gained -110 on 2,000 paid in; Modified Dietz with the deposit at mid-period -7.33 % (shows why the two measures differ) |
| T4 | Drawdown of `[100, 120, 90, 110, 130]` | maximum drawdown -25 % (120 to 90), recovered at 130 |
| T5 | Recurring: charges on days 0, 30, 61, 91, 122 with amount 9.99 | monthly, next about day 152, flagged «recurring» |
| T6 | Robust z-score of `[10, 11, 9, 10, 12, 10, 60]` | the last point flagged (median 10, MAD 1) |

Put them in one `golden_vectors.json` read by the Python tests, the Kotlin `commonTest` and the web tests, so the three implementations agree by construction.

## 6. What was not verified

- The size and the tree-shaken build of ECharts; the exact chart list of KoalaPlot; line and column support of Compose Charts; iOS support of Vico; Compose Multiplatform and iOS support of Kandy and Lets-Plot.
- The licences marked «from memory» (Chart.js, visx, d3-sankey, numpy-financial, PyPortfolioOpt, statsmodels, scipy).
- The terms of use of the issuer holdings files, of OpenFIGI, of the free tier of Eulerpool and of the ECB reference-rate reuse.
- The French and Italian cost-basis methods and every tax rule: indications only.
- All performance statements except the cited uPlot and Chart.js benchmark, which was run by a vendor of a competing library.
- No chart was built or measured on a phone.
