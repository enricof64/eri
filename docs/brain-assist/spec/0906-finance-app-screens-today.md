## 906. ERI Finance in the apps: the Finance section and the Today screen (2026-12-13, branch `fin-ui-today`)

Step 5 of ERI Finance, **part 1 of 3**: the shared Compose screens of the apps (ERI Brain on Android and iOS) on top of `:core:finance` (§905) and the
neutral read contract (§900). This part is the frame (the gate, the mode switch, the shared states) and **Today**; part 2 is Portfolio and the two
account details, part 3 the Budget. The web page of the same design is §902 and §903: same screens, same order, same labels, same rule.

### 906.1 Contract

- **Where**: the existing Finance section of ERI Brain. The section never disappears and never shows a blank page: `FinanceEntry` (in `:core:brainshell`,
  package `brainshell.finance`) reads `status` of the contract. Switch off on the server (`finance.view_disabled`) or the server older than the
  contract: the **classic overview exactly as before**, under a one-line note. Switch on: the new screens. Not linked, refused sign-in, an answer the
  app does not understand, or just unreachable: a state card that says which (with a retry only when retrying can help). `FINANCE_VIEW_ENABLED`
  stays **off** in production: nothing here turns it on.
- **Wiring**: Android draws it from `LifeScreens.kt` (`FinanceScreen`), iOS from `BrainShell` (`finance = …`), both through `FinanceEntry`. The calls use the
  active profile's server, token and HTTP client through `BrainRepository.activeCall()` (a small value object whose `toString` never shows the token);
  one repository per profile, with its own memory cache, so a payload never crosses to another profile.
- **Today** (from ONE read, `overview`): the total with a chip for each of the three views (total, net, financial) and **under every total its basis
  line** (source and date; on tap what it includes and leaves out); the change over the chosen period with its sign and an arrow, computed from the
  series of the chosen view (the server's own figure only stands in for the net-worth view; without either: «not enough history»); the history chart
  (`LineChart` of the design system, touch to read a point) with a **data table** the person can open and a screen reader reads as rows; the period
  chips `1D 7D 1M 3M 6M YTD 1Y ALL`; the stalest price or account and how many more; attention cards, the urgent first; goals with a progress bar and
  «on track / behind / achieved»; the main movers (best and worst three, «since you bought» because the contract's movers are for the whole time); and
  the **ERI Finance advisor** (the ERI orb and three questions).
- **Not available is never zero**: a view with no series (a provider that sends no `portfolio` history) shows «No history available…» and no line; a
  block the provider cannot supply shows «Not available with this provider.» The provider's capabilities decide (§900.1).
- **Offline**: a failed read that has a cached copy shows it with «Offline · last updated N days ago». The cache of this part is **memory only** (the
  `FinanceCache` interface is the place for a persistent one; until then a restart of the app starts from a fresh read).
- **Mode switch**: Wrapper (live) and Native («coming soon», cannot be picked yet), as on the web.
- **Money**: amounts in the phone's locale and the response's currency; no logos of brands anywhere: a circle with the initials stands in, and the
  logo of an institution will arrive from the provider at run time and be cached, never bundled.
- **No amount in a log**: nothing in this module or its screens logs a number, a name or a payload.
- **Strings**: `brain_strings_finance.xml`, English and Italian, no text in the code (the i18n ratchet keeps it so).

### 906.2 What is NOT done, on purpose

- Portfolio, the account details and the Budget (parts 2 and 3).
- Routing the advisor's question to the ERI Finance agent: for now the question opens the chat (the web page does the same until the agent is
  selectable by link). Android opens the chat app; iOS goes to the chat tab.
- A persistent offline cache; the logo of an institution from the provider.

### 906.3 Tests and what is verified

- `FinanceViewTest` (commonTest): the series of each view, a missing `portfolio` is «no history» and not a zero line, the change (first to last, safe
  at zero), the sample of the data table keeps the ends, attention order, the stalest item, initials, and the demo overview of the contract carries
  every view.
- Compiled and unit-tested in the CI (Android with tests, iOS klib). What is **not verified without a phone**: how it looks (spacing, the chart on a
  small screen), TalkBack and VoiceOver reading of the chart's table and the basis line, the touch of the chips, the real answer of a Wealthfolio.
