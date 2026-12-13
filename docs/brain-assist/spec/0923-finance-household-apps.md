## 923. ERI Finance in the apps: the Household screen (2026-12-13, branch `feat/finance-household-apps`)

The apps' side of the household view (§917 server, §918 web), in the shared Kotlin core and the shared Compose screens, so ERI Brain on Android and iOS get
it from the same code (no change in `androidApp` or in Swift). Same contract, same rules, same words as the web; nothing is turned on by this change.

### 923.1 Contract

- **`:core:finance`**: `Household`, `HouseholdMember`, `HouseholdJoint` (the schema, field for field), `FinanceCapability.HOUSEHOLD`, the read `household`
  (`FinanceRepository.household()`) and ONE write, `FinanceSource.setHouseholdSharing(include)` → `PUT household/consent {"include": bool}`: the body is built
  by the client, the path is fixed (`household/consent` is not readable and no other write exists), the answer is the new `Household`.
- **Privacy (D4) is in the model**: there is no field for another adult's accounts, movements, categories or merchants, so no screen can draw them; a
  test compares the classes with `schema.json` and bans those names. A missing figure is `null`, never 0.
- **Rules (pure, tested)**: a member is `NOT_SHARED`, `WAITING` (waiting flag or no net figure) or `FIGURES`; the «N days old» chip from 7 days; with
  nobody sharing there are no totals (a sentence is drawn, even if the server sent lines); totals in the order total / net / financial with the basis of
  the first; `counted` of a joint account is the server's word.
- **The switch is never optimistic, never queued and never written from the offline copy.** The controller refuses a second press while one is in
  flight and a press while the screen shows the cached copy; what is drawn afterwards is the household the server answered with, which also replaces the
  cached copy. A failed write changes nothing and says so.
- **Screen** (`HouseholdScreen.kt`): the switch first, then the totals with their basis, the people (Not shared / Waiting for figures / net total with its
  date and age) and the joint accounts (Counted once / Not counted), the privacy sentence, and the advisor card with two questions that name the screen
  (no amounts, no names). It is a fourth section next to Today, Portfolio and Budget, **only when `status.capabilities.household` is true** (the demo
  shows it with an invented household). A remembered tab the server no longer offers falls back to Today.
- **Strings**: `fin_tab_household`, `fin_hh_*`, `fin_ask_hh_*` in the Compose resources of `:core:brainshell` (English and Italian, same wording as the web's
  `finance.hh.*`). The app strings are not generated from `i18n/src` (that catalogue is the web's; `shared-ui` and `android` are still planned domains).
- **Not in the apps (on purpose)**: shared expenses, the split rule and settle-up (§920, §921: server and web only), read-only family invites.

### 923.2 Tests and what is verified

`FinanceHouseholdTest` (models vs banned names, a response that sneaks accounts/merchants in, the demo parse, member kinds, stale threshold, nobody
sharing, the tab only when declared, the write replaces the cached copy, a failed write changes nothing, a source that cannot write refuses, the
controller: one write at a time, no write offline or before the first answer), `FinanceApiTest` (+3: the read path, the PUT with exactly one boolean to the
fixed path, failures), `FinanceContractFilesTest` (the classes equal `schema.json` field for field; the demo household parses strictly and has every
required key; `HouseholdSplit` listed as not modelled). This also repairs the schema-roots test, which main had left stale when §917 added `Household`.
**Not verified**: a real two-person household on the real services, a real phone or emulator, TalkBack and VoiceOver on the new screen, an iOS device.
