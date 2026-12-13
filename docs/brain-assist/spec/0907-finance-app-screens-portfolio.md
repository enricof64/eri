## 907. ERI Finance in the apps: Portfolio and the two account details (2026-12-13, branch `fin-ui-portfolio`)

Step 5 of ERI Finance, **part 2 of 3** (part 1 is §906, part 3 the Budget). The Portfolio section of the shared Compose screens of ERI Brain on
Android and iOS, on top of `:core:finance` (§905) and the read contract (§900). The web page of the same screens is §902.

### 907.1 Contract

- **Where**: a second chip of the Finance section next to Today (§906). It is only reached when the server's Finance view is on.
- **The list**: the accounts by **group**, the biggest group first, each with its total; the **liabilities** (the loan accounts) apart, in rose; under
  them the **basis line** of the accounts (what they include, what they leave out, the source, the date). Inactive accounts and accounts at zero are
  not listed. A row shows a circle with the initials of the institution (never a brand logo: the logo of an institution will come from the provider at
  run time and be cached), the name, the institution, what opens (`details: positions, returns, movements` / `all transactions`) or «no valuation
  date», and the value in the account's currency. Only **investment** and **bank** accounts open; the other kinds stay on the list.
- **Allocation**: three groupings (asset, type, class) as chips, a ring (`DonutChart` of the design system) with one slice per entry, a legend that
  is also the list of numbers, an openable **data table** for a screen reader, the provider's **coverage** («could classify 85 % of the value: the rest
  is not in the chart») when it is under 100 %, and the basis. Colours come from `ChartPalette`, in a fixed order so the ring and the legend agree.
- **An investment account** (replaces the list, with the back gesture and a «Portfolio» bar): the value, the unrealised gain and the basis; chips for
  **Positions** (name, symbol, weight, value, gain; the cash of the account), **Performance**, **Lots**, **Movements**, **Dividends**.
  - **Performance** shows the two returns **side by side and never merged**: time-weighted (the strategy: the money in and out is removed) and
    money-weighted (the investor: the timing of the money counts), each with its own label, the yearly rate, the unrealised and realised gain, the
    dividends and the fees, and who calculated them (the provider, or ERI from the dated flows). A return the provider did not give is «—», never 0 %;
    with neither: «Not available with this provider.»
  - **Lots**: when the provider has none (capability `lots` off) the block says so in one line; an empty list is never read as «no lots».
  - **Movements**: the type in words (purchase, sale, dividend, deposit, withdrawal, fee, interest, tax, transfer; an unknown type as sent), the
    symbol and quantity, the date, the fee, the amount. **Dividends**: the total, small bars (with a sentence for a screen reader) and the list.
- **A bank account**: the balance with its basis; a search box (the read waits 350 ms after the last key), the direction (all / income / expenses) and
  the category as chips; the transactions **by day** with the total of the day; a summary line («3 of 3 transactions · in … · out …»). The filters and
  the keyboard stay on screen while a new answer is coming: the last answer is kept and a small spinner shows.
- **States**: loading, not linked, refused, too new for this app, offline copy with «Offline · last updated N days ago»: the same as Today (§906).
- **No amount in a log.** Strings in `brain_strings_finance.xml` (English and Italian), the same wording as the web page.

### 907.2 What is NOT done, on purpose

- The Budget (part 3). Changing the category of a transaction (the contract is read only). A persistent offline cache (memory only, §906).
- A date-range filter of the bank account in the screen (the contract has it: `dal` / `al`): the search, direction and category come first.

### 907.3 Tests and what is verified

- `FinanceViewTest` (commonTest): the grouping (biggest group first, loans apart, inactive and zero accounts left out), what opens, the movement
  types, and the demo accounts of the contract.
- Compiled, unit-tested and linted in the CI (Android with tests, iOS klib). **Not verified without a phone**: how it looks, the ring on a small screen,
  TalkBack and VoiceOver on the table and the rows, the keyboard with the search, a real Wealthfolio answer.
