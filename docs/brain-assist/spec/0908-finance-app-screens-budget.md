## 908. ERI Finance in the apps: the Budget (2026-12-13, branch `fin-ui-budget`)

Step 5 of ERI Finance, **part 3 of 3** (§906 Today, §907 Portfolio). The Budget of the shared Compose screens of ERI Brain on Android and iOS, on top
of `:core:finance` (§905) and the read contract (§900). The web page of the same screens is §903.

### 908.1 Contract

- **Where**: a third chip of the Finance section next to Today and Portfolio. A month at a time (the arrows; the month after only while the data
  reach it), four views as chips:
  - **Overview**: income and expenses of the month, what was saved and its share of the income, the recurring payments of the month, and the basis.
    Under it the **last six months** (the cash-flow read now covers the six months that end with the chosen one, `FinanceDates.shiftMonth`) as two bars a
    month, income against expenses, with the monthly averages and an openable data table. **Envelopes**: one line «Not available with this provider»
    until a provider or the native store has them (capability `envelopes`); never an empty list.
  - **Categories**: a ring of the month's expenses by category (a tap on a category opens its movements), the legend with each share, the data table,
    and under it the **trend** of each category (a small line of the last months and the change against the month before: spending going **up** is
    shown in rose and going down in aqua; the arrow and the sign always say which way).
  - **The movements of a category** are read from each active bank account of the person (the contract's bank read takes a category, a direction
    and a range), one account after the other; one that fails is left out. «Show all categories» closes it.
  - **Flows**: where the income goes, as a diagram of bands (income → the pool → expenses, investments, savings; a deficit comes in from the left).
    The layout (`SankeyLayout`) is ours, with no library: one scale for every column so a band keeps its thickness from end to end, nodes sorted by
    size, bands ordered to cross as little as possible. The structural nodes (the pool, savings, invested, deficit, «other expenses») are named by the
    app in the person's language; every other name is the person's own data. A table of the same numbers is under it.
  - **Recurring**: the subscriptions and recurring payments found in the movements, biggest year cost first, with cadence, next date and the yearly
    total.
- **States, no zero, no amount in a log, no brand logo, the strings in `brain_strings_finance.xml` (English and Italian, the web's wording)**: as §906
  and §907.

### 908.2 What is NOT done, on purpose

- Editing an envelope or a category (the contract is read only). A persistent offline cache (§906). A range other than the month.

### 908.3 Tests and what is verified

- `SankeyLayoutTest` (three columns with a pool and two without, nodes without links left out, bands proportional, the nodes inside the chart, an
  empty layout for nothing to draw), the budget helpers of `FinanceViewTest`, `FinanceDatesTest.shiftMonthCrossesYears` and the controller test of the
  six-month range.
- Compiled, unit-tested and linted in the CI (Android with tests, iOS klib). **Not verified without a phone**: how the diagram and the bars look on a
  small screen, the labels of the diagram, TalkBack and VoiceOver on the tables.
