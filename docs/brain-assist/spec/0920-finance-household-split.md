## 920. ERI Finance: shared expenses, split rules and settle-up for the household (2026-12-13, branch `fin-split`)

Owner decision D5 of 2026-12-13 (design `docs/design/2026-12-finance-evolution.md` §15): shared household costs can be split by **three rules, all
available and configurable per household**: (a) **equal 50/50, the default**, (b) **proportional to income**, (c) **by category** (each category its own
share); a **cadence** for the balances (monthly by default) and a **settle-up** that says who owes whom, as ONE net transfer. Built on §917 (who is in a
household is operator configuration, sharing is opt-in) and honouring D4: **an adult never sees the other's personal spending categories**. Server only; nothing
deployed; reachable only when the household view of §917 is (a household in the scope file, the native store on).

### 920.1 Contract

- **What is shared, and how a cost becomes shared.** The split never reads anybody's accounts, movements, categories or merchants. A person who paid
  something for the household **posts it**: `POST …/household/common {day, amount, bucket, note?, ref?}`. The household sees exactly those fields: the day,
  the amount, a **bucket** (a word of the household's own list, default `groceries, home, utilities, transport, leisure, other`, editable with the rule: it is a
  shared vocabulary, NOT the payer's personal category) and the short note the payer typed. `ref` (an id of the payer's own movement, never its text) makes
  sharing the same movement twice one expense. Only the payer removes their expense, and only while it is not settled. A client may pre-fill the form from a
  movement the person is looking at; what travels is what the person confirms.
- **The rules** (`PUT …/household/split/settings {kind, cadence, buckets?, shares?}`): `equal`; `income-proportional` (each adult declares their OWN monthly
  income with `PUT …/split/income {monthly}`, `null` withdraws it; the response says whether an income is declared, never how much, and shows only the resulting
  weights; if one is missing the balance is **not computed**, `reason: income_missing`, never silently equal); `by-category` (`shares: {bucket: {person:
  percent}}`, each bucket's percentages add up to 100 and name every adult; an unlisted bucket is split equally). Cadence: `weekly`, `monthly` (default), `quarterly`.
  The household's bucket list holds 1 to 20 short words; one that still has open expenses cannot be removed.
- **Consent to the rule.** The default (never edited) needs no agreement. A rule proposed by one adult (`rev` +1, the proposer agrees by proposing) is **in force only
  when every adult agreed to that revision** (`POST …/split/settings/agree {rev}`); until then the figures are shown with a warning and a settle-up is refused. Changing
  the rule asks everybody again.
- **Balance and settle-up.** The open (unsettled) expenses are split with whole cents (largest remainder: the parts always add up) and the response gives each adult `paid`,
  `owed`, `net` (positive = is owed) and the **transfers** that bring everybody to zero (two adults: one). `due` is true when an open expense belongs to a period (by
  cadence) that has ended. `POST …/split/settle {balance_id}` records that the household settled what the caller was shown: `balance_id` names the open expenses and the
  rule, so a balance that moved since is refused (422, «read it again»). ERI only records; **it never moves money**, so no write here asks for a phone approval (like the sharing switch
  of §917). The last settlement can be reopened by any adult for 14 days (`DELETE …/split/settle/{id}`); every settlement carries who recorded it.
- **Read**: `GET …/household/split` → `HouseholdSplit` (contract v1, additive: `rule`, `weights`, `expenses` (the open ones, `mine`), `balance`, `settlements`); every other
  field of a person stays out of the model. Storage: ONE JSON document per household in the `finance` schema (`household_split`, optimistic version, a concurrent write is
  retried on the fresh document). The model-only `split_rule` / `settlement` tables of §904 are not used.
- **brain-assist** forwards `GET /v1/finance/view/household/split` and exactly seven writes (`PUT split/settings`, `POST split/settings/agree`, `PUT split/income`, `POST common`,
  `DELETE common/{id}`, `POST split/settle`, `DELETE split/settle/{id}`) with the caller's signed identity; a body is one small JSON object (8 KB); the finance service refuses
  any extra field, so a body can never name another person.
- **Not done, on purpose**: the web screen and the Budget-screen button «share as common» (next), the Kotlin apps, a `fixed` rule, income taken automatically from the bank
  feed (today the person declares it), converting currencies (amounts are in the base currency), a monthly reminder to settle, a read-only family invite.

### 920.2 Tests and what is verified

`tests/test_household_split.py` (2 backends where the fixture has them): cents add up and are deterministic, transfers, periods, non-finite or negative amounts refused; equal default with
the net transfer and the settle-up; a settle-up that names what it settles; odd cents; income-proportional needs both incomes and the JSON has no income figure; by-category with an
unlisted bucket equal; a rule not in force until the other agrees, a stale `rev` refused, changing it asks again; the bucket list; `due` by cadence; only the payer removes an
expense and a `ref` is idempotent; reopening within 14 days; bodies that name somebody else or carry a category are refused; members only; **privacy: the other adult's private
movements, merchants, account names and income never appear in the serialised answer and the expense keys are a fixed set**; a concurrent write is retried; the store's version.
`brain-assist/tests/test_finance_view.py` (+3): the read and the seven writes forwarded with the signed identity, nothing else of the household writable, the switch.
`schema.json` regenerated. **Not verified**: a real two-person household, the Postgres statements (written like §917's, not run against a real server here).
