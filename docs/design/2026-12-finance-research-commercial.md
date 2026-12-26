# Finance research: what commercial wealth and budget apps do (2026-12-12)

Status: research only, no code, no service changed. Companion of `2026-12-finance-evolution.md` (the
household cockpit design, old PR 1183). Scope: patterns, charts and functions of commercial web and mobile
finance services, with a lean on France and Italy, to feed the two ERI Finance modes (the **wrapper** on top
of Wealthfolio and the **native** mode). Patterns and functions only: no brand, text, logo or asset is copied.

Method: a web search per service on 2026-12-12, vendor pages first, then reviews. Most reviews are affiliate
sites: they are used for the *shape* of a feature, never for a number. Everything not seen on a vendor page is
marked *(unverified)*. **Prices are unreliable** (sources disagree, regions differ); they only tell the pricing
model. No data of any real person is used in this file.

## 1. The services, in one table

| Service (market) | What stands out | Charts / views seen | Price model *(uncertain)* |
|---|---|---|---|
| **Finary** (FR, EU) | Net worth with goals, movers, "action needed" card, Insights tab: fee scanner, geographic and sector allocation, wealth simulation, dividend tracking, weekly reports, a community leaderboard of popular holdings | Net worth over time with period chips, donut by asset / type / class, holdings by class, goal progress bar | Free tier with two accounts and two goals, paid tiers about 45 / 150 / 350 EUR per year, 14-day trial ([pricing](https://finary.com/en/pricing), [Plus](https://finary.com/en/finary-plus)) |
| **Monarch** (US) | Household sharing included, categories, net worth, forecast, goals, AI assistant and weekly recaps *(2026, secondary source)* | Cash flow view; a Sankey is **not confirmed** | About 100 USD per year, a "Plus" tier appeared in 2026 *(conflicting)* ([review](https://www.thepennyhoarder.com/budgeting/monarch-money-review/)) |
| **Copilot** (US, Apple) | Automatic recurring and subscription detection, investments, crypto and real estate in net worth, month and year in review | Recurring list, net worth | About 95 to 109 USD per year, one subscription per person, no Android ([FAQ](https://www.copilot.money/faq)) |
| **YNAB** (US, EU banks) | Targets per category, age of money, loan planner (pay-off date or payment), reports, up to six people on one subscription *(store listing)* | Net worth, spending, income and expense reports | About 109 USD per year, 34-day trial ([targets](https://support.ynab.com/en_us/getting-started-with-targets-ryAEP08xC), [loan planner](https://ynab.com/blog/ynab-loan-planner)) |
| **Empower** (US) | Free dashboard: net worth, **Retirement Planner with Monte Carlo** (probability of success), **Retirement Fee Analyzer** that flags above-average fees | Net worth, allocation, planner result | Free tools, paid wealth management ([fee analyzer](https://support-personalwealth.empower.com/hc/en-us/articles/201169600-Retirement-Fee-Analyzer-Calculations-Overview)) |
| **Kubera** (global) | Everything in one net worth including odd assets; **beneficiary management with a dead man's switch** that sends the picture to named people after inactivity | Net worth, allocation | About 249 USD per year, 14-day trial ([beneficiaries](https://www.kubera.com/beneficiary-management)) |
| **Sharesight** (AU, NZ, CA, UK, EU) | **Tax pack**: taxable income, capital gains with the local method, all-trades report, FIFO or LIFO choice, PDF and Excel export, share with an accountant; unrealised gains for loss planning on a higher tier | Performance, dividend and income reports | Free up to 10 holdings, paid plans; the AU tax pack was listed around 59 per year *(currency unclear)* ([tax](https://www.sharesight.com/au/tax/)) |
| **Wealthica** (CA) | Aggregator with an **income calendar** (estimated income by holding and month) and an income chart, a fees report including fund expense ratios | Income by month, calendar | Free plus paid tiers about 12 and 25 per month *(old sources)* ([dividends](https://wealthica.com/blog/dividend-investor/)) |
| **Snowball Analytics** (global) | Dividend calendar with past, forecast and pay dates, an **X-ray** that lists top assets held inside ETFs, a diversification tab | Calendar, X-ray, diversification | Free tier; paid tiers in the tens to low hundreds per year *(conflicting)* ([calendar](https://snowball-analytics.com/dividend-calendar), [changelog](https://help.snowball-analytics.com/changelog/)) |
| **ProjectionLab** (global) | FIRE and life-plan simulator: **Monte Carlo and historical backtests in the free tier**, a **Sankey of cash flow in the paid tier**, chance-of-success score | Fan of outcomes, Sankey | Free; Premium about 9 USD per month ([pricing](https://projectionlab.com/pricing)) |
| **Boldin** (US) | Retirement planner with Monte Carlo and a Roth conversion explorer; which tier has what is **disputed** between sources | Monte Carlo result | About 144 USD per year for the paid tier ([pricing](https://www.boldin.com/pricing/)) |
| **Bankin'** (FR) | Automatic categories, a per-category analysis view, **balance forecast** with coming rent and subscriptions, recurring detection; custom categories and forecasts on paid plans | Category analysis, forecast | Free plus paid plan about 2.5 to 8 per month *(conflicting)* ([category analysis](https://support.bankin.com/hc/fr/articles/43791178596113-Analyse-par-cat%C3%A9gorie)) |
| **Finanzguru** (DE), **Emma** (UK) | Recurring contracts detected from bank data, price-increase alerts, **cancel from the app** (Emma, one-tap in Finanzguru per a secondary source) | Recurring list | Free plus paid tiers ([Emma](https://emma-app.com/features/recurring-payments/)) |
| **Scalable Capital** (DE, IT, FR, NL, AT, ES) | Broker **Insights**: portfolio analysis, simulations and stress tests on an external analytics engine; a free **tax report** for clients resident in IT, FR, NL, AT, ES | Analysis, stress test | Broker fees ([insights](https://at.scalable.capital/en/product-news/portfolio-analysis), [tax](https://it.scalable.capital/en/tax-light)) |
| **Yomoni, Moneyfarm** (FR, IT, UK robo-advisers) | An interactive **simulation graph** (projected value at a chosen year, change the monthly payment and compare), consolidated view, risk-profile alerts, fees stated all-in | Projection graph | Management fee about 0.7 to 0.75 percent *(third-party)* ([Yomoni](https://mwm.ai/apps/yomoni/1598600480), [Moneyfarm](https://www.finder.com/uk/moneyfarm-review)) |

Trade Republic: the in-app analytics are basic according to a German review; its value is the **tax handled at
the broker** (computed and pre-paid). Nothing Italy-specific was found for it *(unverified)*.
Italian budget apps (Money Manager, Monefy, Spendee, GoodBudget, N26 Spaces): simple expense trackers, mostly
manual or per-bank, with shared budgets in a few ([list](https://www.money.it/Migliori-app-di-finanza-personale)).
The Italian and French field is dominated by the broker apps and by Finary on the wealth side; no Italian
open-banking wealth cockpit was found *(unverified)*.

## 2. Chart catalogue: what each answers

| Chart | The question it answers | Seen in | Cost in ERI |
|---|---|---|---|
| Net worth over time with period chips (1D to ALL) | Am I richer than last month? | Finary and most | SQL on daily valuations, trivial |
| Net worth toggle: total / net of liabilities / financial assets only | Which number am I looking at? | Finary | Same data, a switch |
| P&L versus variation toggle on holdings | What did I earn versus what moved? | Finary | Trivial |
| Allocation donut by asset, type, class, **sector, geography** | Am I concentrated? | Finary, Snowball | Needs ETF look-through data |
| **Cash flow Sankey** (income, categories, savings) | Where did the money go? | ProjectionLab (paid); Monarch *(unverified)* | Trivial, client side |
| Income versus expense bars per month | Do I live within my means? | Budget views | Trivial |
| Category donut with drill-down to transactions | What is the spend made of? | Bankin', YNAB, Finary | Trivial |
| Category trend (small multiples) | What is creeping up? | Bankin', YNAB | Trivial |
| Dividend and income **calendar** | When does cash arrive? | Wealthica, Snowball | Needs dividend data per instrument |
| **Fan chart of Monte Carlo** outcomes and a chance-of-success score | Will it last? | Empower, ProjectionLab, Boldin | Seconds on CPU |
| Historical **backtest** of a plan | Would it have survived 2000 or 2008? | ProjectionLab | Needs long return series |
| Projection graph with a payment slider | What if I save more? | Yomoni, Moneyfarm | Trivial |
| **Stress test** of the portfolio | What happens in a crash? | Scalable (external engine) | A factor model; avoid claiming precision |
| Loan pay-off chart (date versus payment) | When am I free of the loan? | YNAB loan planner | Closed form |
| Goal progress bar with on-track state | Am I on track? | Finary, YNAB targets | Trivial |
| Movers (best and worst holdings) | What moved me? | Finary | Trivial |
| Age of money | How long does a euro sit before it is spent? | YNAB | Needs envelope data |
| Heat map of spend by weekday or month | When do I overspend? | Common in budget apps *(not confirmed on a vendor page)* | Trivial |

## 3. Insights and alerts worth having

- **Attention cards** ("action needed"): frozen or stale account, expiring bank consent, a missing price, an
  anomaly, a bill due. Finary shows one card with the culprit icons.
- **Fee scanner**: total expense ratio of every fund, projected cost over decades, a verdict against a
  threshold (Finary Plus, Empower Fee Analyzer, Wealthica fees report).
- **Recurring and subscription scanner** with price-increase alerts and a cancel action (Copilot, Emma,
  Finanzguru). The cancel action is the one a plain viewer cannot do: an agent with an approval card can.
- **Weekly recap** of spend and portfolio (Monarch, Finary): fits the existing morning digest job.
- **Diversification score** (Finary shows sector and geography scores): useful, but a score without its
  method is noise; show the method.
- **Risk-profile drift alert** (Yomoni): the portfolio no longer matches the stated profile.

## 4. Planning: pension, FIRE, goals

- Monte Carlo is the common core (Empower, ProjectionLab, Boldin). The honest output is a **range and a chance
  of success**, never a single number. ProjectionLab puts Monte Carlo and backtests in its free tier, so the
  barrier to entry is the UX, not the maths.
- A **what-if as a delta on a baseline** (job change, prepaying a loan, selling a house) beats a blank
  form: Yomoni and Moneyfarm change the payment and redraw one graph.
- The **loan planner** (YNAB) is a closed-form calculation: cheap and instantly understood.
- Boldin's **Roth conversion explorer** is US tax planning: nothing to copy for FR and IT, but the idea of a
  **tax-aware projection with dated, fetched rules** is already a principle of the evolution design.

## 5. Tax and accountant reports

- Sharesight's pack is the model: taxable income, realised gains by the **local method**, an all-trades report,
  FIFO or LIFO choice, PDF and Excel export, **a link for the accountant**.
- Scalable gives Italian, French and Dutch residents a free tax report; Trade Republic computes and prepays tax
  at the broker. In both cases tax is a **first-class screen**, not an export.
- Finary's crypto tax story shows the trap: a partner tool was integrated, then apparently stopped
  ([community](https://community.finary.com/t/live-declaration-fiscale-invest/8864),
  [partner post](https://www.waltio.com/fr/blog/declaration-crypto-finary-waltio/)); users export and import by
  hand. Lesson: keep tax in the product or keep the export format stable and documented.
- Wealthfolio already holds lots and cost basis (FIFO, WAC, LIFO, HIFO). A report generator on top is a native
  feature, with country plugins and the standing line "to be verified with a tax advisor".

## 6. Household and couples

- Monarch includes household sharing in the price; YNAB shares one subscription across up to six people;
  Copilot needs one subscription per person. GoodBudget and N26 Spaces give shared budgets.
- Nobody self-hosted does joint envelopes **with** per-person privacy.
  Kubera adds the **estate** angle: named beneficiaries and a dead man's switch.
- For ERI the privacy rule stays: each adult's personal transactions are never shown to the other.

## 7. Pricing patterns and what open source changes

Free tier with a few accounts, then a yearly plan around a hundred euros, a premium tier in the hundreds,
a trial of two to five weeks. The paid features are nearly always the same set: **fee scanner, sector and
geography look-through, projections, dividend forecast, unlimited accounts**. For an open-source product the
paid wall disappears; what remains is the **cost of data** (price feeds, ETF holdings, bank connections), which
each installer carries with their own provider keys.

## 8. The ten ideas, ranked

Columns: where it lives (W = wrapper reads it from Wealthfolio, N = native), CPU cost, phase of the evolution
design, main risk, and how the ERI Finance agent uses it.

| # | Idea | Mode | CPU | Phase | Risk | Agent integration |
|---|---|---|---|---|---|---|
| 1 | **Every total says what it includes, excludes and where it comes from**, plus the three-way net worth toggle | W + N | trivial | 0 | none; avoids the gap people see when two apps disagree | "Why is this number different from my other app?" lists the components |
| 2 | **Cash flow Sankey and income versus expense bars** on the budget screen, with drill-down to transactions | N | trivial | 1 | categorisation errors show up as flows | "Where did the money go in March?" answers from the same query and opens the chart |
| 3 | **Attention cards**: stale account, expiring bank consent, missing price, anomaly, bill due | N | trivial | 1 | noise if thresholds are not tunable | The agent explains a card and proposes the fix (re-link, refresh) with approval |
| 4 | **Recurring and subscription scanner** with price-increase alerts | N | trivial | 1 to 2 | false positives | "Which subscriptions went up?"; cancelling is an action behind an approval card |
| 5 | **Fee scanner** with cost over decades and a verdict | W + N | trivial | 2 | needs the expense ratio per fund (data source) | "How much do my funds cost me per year?" with the method shown |
| 6 | **Income calendar** and passive income yield | W + N | trivial | 2 | forecasts from past dividends can be wrong | "When is my next dividend?" reads the calendar |
| 7 | **Look-through X-ray**: sector, geography and ETF overlap | N | low | 2 | ETF holdings data licence and freshness | "Am I concentrated in tech?" |
| 8 | **Plan simulator**: Monte Carlo fan chart, chance of success, backtest, what-if as a delta, loan planner | N | seconds | 3 | false precision; must be framed as ranges, baseline models only while history is short | "Can I retire at 60 if I save 500 more?" builds the scenario and states the assumptions |
| 9 | **Tax and accountant pack**: realised gains by local method, income, all-trades, PDF and Excel, shareable link | N over W lots | low | 3 | jurisdiction rules drift; always "to be verified with an advisor" | "Prepare the pack for my accountant" generates it, with an approval card before sharing |
| 10 | **Household view, shared goals and settle-up**, opt-in per person | N | trivial | 3 | privacy leaks across views (test suite first) | "Who owes whom this month?" within the scope the caller is allowed |

Also considered and **parked**: an **inheritance / "if something happens to me" pack** with named people and a
dead man's switch (Kubera). It fits ERI's privacy stance, but the trust, legal and abuse risks are high: it
needs its own design. A **community leaderboard** of popular holdings (Finary) is rejected: it needs a central
service and breaks the self-hosted promise.

## 9. What this means for the two modes

- Ideas 1 to 3 are **view-level** and work in both modes from day one; they are the first wrapper screens.
- Ideas 5 to 7 depend on **data** (fund fees, dividends, ETF holdings) that Wealthfolio only partly has; the
  adapter contract needs optional capabilities ("provides dividends", "provides sector breakdown") so a screen
  hides what the source cannot give instead of showing zeros.
- Ideas 8 to 10 are **native**: they need envelopes, scenarios and per-person scopes that a per-person
  Wealthfolio instance cannot hold.
- Everything is arithmetic on the CPU (queries, Monte Carlo of a few thousand paths, closed-form loans); the GPU
  stays free for the model.

## 10. Not verified

- Whether Monarch has a cash flow Sankey; Boldin's tier split; Snowball's overlap detection on its own pages.
- Which Italian tax rules each broker report covers; Trade Republic Italy.
- Wealthica family sharing; Linxea's app (no details found).
- All prices and tier limits; the Finary share of each feature between its free and paid tiers.
- Whether Scalable's analytics are in the mobile app or only on the web.

## Riepilogo in italiano

Ricerca su servizi commerciali di finanza personale e patrimonio (Finary, Monarch, Copilot, YNAB, Empower,
Kubera, Sharesight, Wealthica, Snowball, ProjectionLab, Boldin, Bankin', Finanzguru, Emma, Scalable, Yomoni,
Moneyfarm e altri). Si prendono solo schemi e funzioni, mai marchi o testi. Le dieci idee migliori per ERI
Finance, in ordine: totali con la loro provenienza, diagramma dei flussi e barre entrate/uscite, schede di
attenzione, scanner degli abbonamenti, scanner delle commissioni, calendario dei redditi, analisi per settore e
area geografica, simulatore di piano con Monte Carlo, pacchetto fiscale per il commercialista, vista famiglia.
I prezzi nelle fonti sono incerti e vanno ricontrollati; ciò che non ho potuto verificare è elencato nel
paragrafo 10.
