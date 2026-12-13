## 921. ERI Finance on the web: shared expenses, rule and settle-up in the Household section (2026-12-13, branch `fin-web-split`)

The web client of the household's shared expenses, rule and settle-up (§920, owner decision D5 of 2026-12-13), inside the **Household** section of §918: the same read (`household/split`)
and the seven writes of §920, no new endpoint. Nothing is turned on by this change: the block appears under the household totals only when the server answers `household/split`.

### 921.1 Contract

- **Under the household totals**, one block «Shared expenses» with, in this order: **who owes whom** (each adult's `paid`, `owed`, `net`, the single net transfer as a sentence («alice pays bob 11.80»), a
  «settle-up is due» chip when the cadence says so, and **«Mark as settled»**, which quotes the `balance_id` it was shown and is disabled when nothing is open, the rule is not agreed yet or an income is missing); the open
  **shared expenses** (day, amount, bucket, the payer's note; «Remove» only on one's own) with the **form to share one** (day, amount, bucket from the household's list, an optional note, and the sentence that only those
  four things reach the household); **the rule** (equal 50/50 by default, in proportion to income, by category; the cadence; the buckets; a per-bucket percentage table; «Waiting for bob to agree» and «I agree with this
  rule» for whoever has not; a proposal is a change that asks everybody again); **the incomes** of the proportional rule (one's own, typed, withdrawable; for everybody only «Declared / Missing», never an amount); the **settled** history with
  «Reopen» on the last one for 14 days.
- **What the screen cannot show**: `HouseholdSplit` has no field for another adult's accounts, movements, categories, merchants or incomes, and a test asserts the keys of an expense and of a member. Names from the data are escaped.
  A balance that cannot be computed (an income is missing) says «to be computed», never an equal split. A server refusal («the balance changed», «not agreed») is shown under the title and the screen does not change.
- Moves no money and asks for no phone approval (§920). The client sends only: the day, amount, bucket and note of an expense, an expense id to remove, the rule fields, the typed income, the `balance_id`, the settlement id.
- English and Italian strings (`finance.split.*`). The demo (`?finance-demo=1` on localhost) keeps a two-adult household in memory with the real arithmetic of the three rules, validated against `schema.json`.

### 921.2 Tests and what is verified

`finance-split` (the path allow-list, the screen, privacy: no income figure and no category/merchant/account field, a rule waiting and who is offered the agreement, escaping and Italian, the settle button disabled in the three
cases, the actions send exactly what was typed with a fake DOM, a server refusal, the demo settle-up), `finance-demo` (+1: `HouseholdSplit` validates against the schema), `finance-i18n`. **Not verified**: a real browser and a real
two-person household. **Not done, on purpose**: a «share as common» button on the Budget screen's movements, the apps (Kotlin core and screens), a reminder to settle.
