## 903. ERI Finance on the web: the Budget (2026-12-13, branch `feat/web-finance-budget`)

**Step B** of the web client of ERI Finance (§902 is step A: Today, Portfolio, the account details), on the same read contract (§900). Read only; the
`FINANCE_VIEW_ENABLED` switch stays off and the classic overview stays the fallback when the contract does not answer.

### 903.1 Contract

- **A third section, «Budget»**, next to Today and Portfolio, with four views and a month bar (‹ month ›; the next month is disabled past the provider's
  date). The month comes from the server (`budget` answers with its `month`), so «current» is the server's word, not the browser's clock.
  - **Overview** (`budget`, `cashflow`): income, expenses and the month's saving with its share of the income (a negative saving has a minus sign
    and a down arrow, not only a colour); the recurring payments of the month; bars of income against expenses for the six months ending on the month,
    with a data table; the monthly averages; the basis (what the bank feed includes and leaves out); the envelopes.
  - **Categories** (`budget`): a donut of the month's expenses, a legend that is a list of buttons, and a **trend per category** (six months as a
    sparkline and the change against the month before). Spending going up is red and down is green, **and the arrow and the sign always say which way**.
    A category opens its **movements**: the contract has no per-category read, so the page reads each bank account of the person (the bank read takes a
    `category`, a `dal`/`al` range and a direction), at most eight, and shows them newest first. Loading, none found and found are three different states;
    a failed read is «none found», never a broken screen.
  - **Flows** (`sankey`): income → pool → expenses / invested / savings, with a `deficit` node when the month spent more than it earned, so every node
    balances. The layout is ours (`charts.js` `sankeyLayout`: columns by depth, nodes stacked in the order the server gave, ribbons as wide as their
    value), tested against the contract's golden vectors for conservation at the pool. No library: a layered graph this small does not need one,
    which keeps the page free of a new dependency and a script loader. The structural ids (`hub`, `savings`, `invested`, `deficit`, the server's own
    `other_expenses` bucket) are localised by the client; names of categories and income sources are content. Labels are cut with an ellipsis and spread
    so two tiny neighbours never print on the same line; the full names are in the data table under the chart.
  - **Recurring** (`recurring`): subscriptions and repeated payments sorted by their yearly cost, with the cadence localised (an unknown cadence is shown
    as it came), the next charge and the yearly total. It is found in the movements that repeat, not from a list typed by hand.
- **Envelopes are `Not available with this provider`** when the provider has none (capability `envelopes`): never an empty box. (§900: envelopes come
  from a provider or from the native store; D2.)
- **What each view asks**: Overview `budget` + `cashflow`; Categories `budget` (+ `accounts` once and the bank reads when a category is opened); Flows
  `budget` + `sankey`; Recurring `recurring` only. A month step asks again; switching a view never repeats a request it does not need.
- **Accessibility and honesty** as in §902: charts are `role="img"` with a label and a hidden data table; every total has its basis line; a number the
  provider did not give is the dash; names from the person's data are escaped.
- **Month helpers** (`format.js`): `monthLabel`, `monthShort`, `shiftMonth` (across the year), `monthRange` (first and last day, leap years). Compact
  money (`€4K`) keeps a decimal only from one thousand up.
- **Demo data** (`demo.js`) gains the five Budget responses (invented, a different month every time, December from the invented ledger), validated against
  `schema.json` like the rest, with tests that they add up (income − expenses = saving, the categories sum to the expenses, the pool balances).

### 903.2 Tests and what is verified

- `finance-budget` (every view in English and Italian, the month bar, honest states, direction colours, escaping), `finance-sankey` (the layout on the
  golden vectors: three columns, ribbon width, conservation, no overlap, bad data, label spreading), additions to `finance-demo`, `finance-format`
  (months), `finance-page` (which request each view and each month step makes, the drill-down reads, a failed read) and `finance-i18n` (the new key
  families in both languages). The whole web suite passes; the new Budget strings are English and Italian.
- Rendered in headless Chromium in both themes at a phone and a desktop width: no console error, no clipped label.
- **Not verified**: a real phone and the desktop app; the real Wealthfolio and the real bank feed (the first real call is the switch turned on); how
  the Sankey reads with a real month of many small categories (the labels are spread, but only a real month shows it).
- **Not done, on purpose**: changing a transaction's category (the contract is read only), envelopes of our own (D2, the native store), the household
  view, a per-category read in the contract (the page composes it from the bank reads), a forecast.
