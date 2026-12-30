## 1010. Finance: recurring payments by share, labels, dates; one shared account counted once (2026-12-29, branch `fin-recurring-share`)

Four things for the Subscriptions tab (the Plan tab of ERI Finance, `GET /app/view/v1/subscriptions`) and the Budget card (`GET /app/view/v1/recurring`):
a payment on a shared account shows the viewer's SHARE; the same shared account connected by both holders is ONE account; bank wording becomes a readable
label; a next payment is never in the past. All names and figures in tests and docs are invented. Builds on §943 (subscriptions), §917 (joint accounts),
§922 (assets, owners, liabilities), the attribution module of `docs/dev/eri-finance-settings.md` 3.4, and §925 (raw ledger: untouched here).

### 1010.0 What the code did before (read at `origin/main` of 2026-12-29)

- `/subscriptions` (Plan tab) detected on the full amounts and applied NO share anywhere: a payment from a joint account showed in full to both holders.
- `/recurring` (Budget card, bank-feed detector) cut the person's part only inside `books.attribution.apply_for`, and only while `FINANCE_BOOKS_ATTRIBUTION`
  is on (off in the deployment checked). The contract carried only `joint: bool`, so even then the full amount was never shown next to the share.
- Quotas already exist, in two places: the holders of a joint account (`native.StoredAccount.tipo = cointestato`, `titolari`) with `books.attribution.Resolver`
  (an accepted bilateral agreement, else the person's private row for an external holder, else an EQUAL split among the holders: 50% for two), and the owners of
  an asset (`finance.asset_owner.share_percent`) with the link of a loan to its assets (`allocation_percent`). Nothing tied a loan instalment to the asset quotas.
- A recurring row whose `next_due` was before today was listed as is (`Subscriptions.calendar()` only sorted).
- Two holders who each connect their bank get two account rows (one per person, different ids). Nothing recognised them as one: both were counted.

### 1010.1 Share of a recurring payment

Detection stays on the FULL amounts (a stable stream whoever holds the account; `sid`, decisions and the match crate's golden vectors are untouched).
Afterwards each row gets the viewer's part, by precedence (`plan/recurring_share.py`):

1. **a loan instalment**: the payment is the monthly instalment (plus the insurance in force) of one of the person's loan accounts, within 2% (at least 1.00),
   and that loan is linked to assets whose allocations add up to 100%: the share is the sum over those assets of allocation times the person's owner share
   (67.97% of one asset linked at 100% gives 67.97%). Two loans that fit, or allocations that do not add up, give no match (never guess): the account rule applies.
2. **a joint account**: what the attribution `Resolver` says for that account (and the payment's category) today: agreement, private row, else equal.
3. otherwise **100%** (own account).

The cut is the attribution module's largest-remainder cut on integer cents, so two holders' parts add up to the payment. `amount` and `yearly` of the row are
the viewer's part; **new optional fields** `total_amount`, `total_yearly`, `share_percent` (and `share_source`: `own | loan_asset | joint_default |
joint_agreed | joint_private`) carry the whole payment. `yearly_total` (Plan) and `yearly_active` (`/recurring`) sum the viewer's parts only. An older app shows
the share as if it were the amount, which is what was asked; a newer app against an older server sees the fields absent and shows the amount alone.

Decision, on purpose: the recurring share does **not** depend on `FINANCE_BOOKS_ATTRIBUTION`, because the whole amount stays visible beside it and the
resolver is read only. Budgets, categories and cash flow stay at full amounts until that flag is turned on; `/recurring` is loaded unattributed and cut here,
so the share is never applied twice. Affordability keeps reading the full amounts and the stream's own date (`roll_dates=False`): it is a different
question and was not asked to change.

**Setting the quotas** (configuration data, nothing hardcoded; a joint account with two Brain holders is 50/50 by default):
- declare the account joint with both holders: `accounts_cli plan --person P --plan-file F.json --revert-file R.json --apply` with
  `{"accounts": [{"account": ID, "tipo": "cointestato", "titolari": ["p1", "p2"]}]}` (a dry run without `--apply`). A joint account with ONE Brain holder counts the
  other holder as external and is also 50/50 by default;
- another split: the agent/app operation `attribution_propose` (`percent` of the proposer, or `parts` of every holder; accepted by the other holder with
  `attribution_respond`), or, with an external holder, `attribution_set` (the person's own percentage, private);
- loans: the owners of the asset (`asset_update` owners with `share_percent`) and the loan's link to the asset (`asset_link_liability`, `allocation_percent`),
  or the batch `accounts_cli asset`.

**One quota everywhere (2026-12-30, branch `fix/finance-loan-share-source`).** The cash forecast, the year coverage and the spendable month read the full
amount of a loan instalment while the recurring rows showed the person's part, so the same payment had two figures. They now read the decision of
`plan/recurring_share.py` (`decide` and `part`, the same two functions `apply_shares` uses): an outgoing occurrence is cut like its recurring row (loan quota,
else the joint-account split, else whole) and the loan debts of the cash plan (`scale_debts`, by `liability_id`) pay their quota of the instalment and of the
insurance. Precedence when both exist: **the explicit per-loan quota (asset owner share x the loan's allocation) overrides the joint-account split (50% by
default)**. A loan with no quota the rules can prove (allocations not adding up to 100%, two loans that fit) stays whole: never guessed. The routes pass
`view.recurring_shares.load(...)`; a store that is down leaves the whole amount, as for the recurring rows. Tests: `tests/test_loan_share_everywhere.py`.

### 1010.2 One shared account, counted once

Design, native layer only (the raw ledger and its tables are not read for writing and have no schema change here; no schema is added at all).

**Evidence** (`native/account_link.py`), pure functions on the accounts of two DIFFERENT people (two accounts of the same person are refused): same institution
(case/space-folded), same currency, same kind (bank or savings), both active, not already linked. `strong`: the bank's identification hash is the same on both
(kept in `account_ref` at session adoption, when the bank sent one: read only), or a meaningful identical last four (at least 4 letters or digits, not a repeated
or sequential placeholder such as 0000 or 1234) AND at least 6 identical movements (same day, signed amount AND description) on at least 2 distinct days,
making up at least 60% of the smaller side's movements inside the common window. `possible`: the same meaningful last four with too little to compare, or no
usable last four and at least 8 such movements making up at least 80%. Two different last fours, two different hashes, another currency, kind or institution are
never a candidate. The full account number is never stored (§904), so a hash or the last four are all there is; this is why a `possible` pair needs
`--accept-possible` and a human look. Equal amounts alone prove nothing: a couple at one bank can share a last four and a few equal payments. Every refusal says why.
An account is offered in at most one pair, the strongest first. The primary is the copy with the longer history.

**The link** is expressed with the fields every reader already honours, in one reversible plan: the primary becomes `cointestato` with the union of both holders;
the alias is archived (`active = False`) and marked `cointestato` with the same holders (so the app's "restore" refuses it: a joint account is changed by the
operator). An archived account is already out of the net worth, the lists, the budget, cash flow, categories, recurring detection and the derive layer, and the
sync only syncs active accounts: the transactions are deduplicated by reading ONE copy, and each holder reads the primary through the holders list
(`scopes_extra`, `store.accounts(person)`). The alias keeps its rows and its connection. The default share between the two holders is the equal one of 1010.1.

**Commands** (`python -m finance_agent.native.accounts_cli`): `link-detect --person P` (read only: counts, opaque ids, tier and evidence words, never a name, a
number or an amount); `link --person P --primary ID --alias ID --revert-file R [--accept-possible] [--allow-history-loss] [--apply]` (dry run by default, which names both holders; `--apply` also needs both ids typed back with
`--confirm-primary` and `--confirm-alias`; the revert file holds both accounts' `tipo`, `titolari`, `active` and owner before AND after, no movement data, and is
created new with O_CREAT|O_EXCL|O_NOFOLLOW, mode 0600, in a folder only its owner can write: an existing file or a symlink is refused, never overwritten; it is
written BEFORE the first write; idempotent); `link-revert --person P --revert-file R [--apply] [--force]` refuses when an account no longer matches the state
recorded after the link (edited since), listing the changed fields, unless `--force`; a file that is not private (0600, yours, regular) is not trusted.
`link` refuses an alias that has movements older than the primary's first one (they would be hidden) unless `--allow-history-loss`.

**Risks, said plainly.** (a) A bank re-link creates a NEW account id (new session): the old link no longer covers it and the pair must be linked again.
(b) The archived copy stops syncing, so the primary's consent decides freshness: when it lapses, revert and link the other way round. (c) Movements the alias had
and the primary lacks, in the overlap window, are hidden (the evidence requires a high overlap, but a bank may deliver a late movement to one holder only).
(d) Joint accounts of two holders where only one is a Brain user are not linkable (there is no second copy): they use the equal split with an external holder.

### 1010.3 Labels and dates

- **Label** (`plan/merchants.clean_label`): generic leading bank words (`SERVICE`, `COMMISSION(S) SERVICE`, `COMMISSION(S)`, `COTISATION`, `FRAIS (DE)`, `ABONNEMENT`) are
  dropped from the DISPLAY, then Title Case; when only a generic word would be left the original is kept. A small rules table (`_LABEL_RULES`, invented words only) is
  extendable with `extend_label_rules`, and the person's own rename (`user_label`) and a name from a merchant profile always win. The merchant KEY is not changed:
  it identifies stored definitions and the golden vectors. Applied to `/subscriptions` and `/recurring`.
- **Dates** (`plan/subscriptions.roll_due`, applied after detection in `read_subs._due` and `bank.recurring_view`): a due date before today is moved forward by whole
  periods of its cadence (month-end anchor kept) and the row carries `expected_on` (the date that was expected and not seen) and `overdue` (late beyond the grace of the
  `late` event: 3 days or 10% of the cadence). A stream that looks stopped (no charge for 1.6 cadences, the `ended_candidate` rule) has `next_due = null`: a stopped
  payment is not a payment to come. The `late` / `ended_candidate` events are unchanged, so the missed payment stays visible. Example: monthly, last seen 2026-10-30,
  next was 2026-11-30, today 2026-12-29: stopped by the rule, no next payment, `expected_on = 2026-11-30`, listed under «Expected and not seen». The app's calendar also
  drops any date before the answer's `as_of`.

### 1010.4 Contract, strings, tests

`schema.json`, the `recurring` example and the embedded demo are regenerated (`RecurringItem` gets three optional fields; the Plan route is hidden JSON outside the
schema: `SubscriptionItem` gets `total_amount`, `total_yearly`, `share_percent`, `expected_on`, `overdue`, all optional). Strings `pl_subs_share_of_total`,
`pl_subs_shared_note`, `pl_subs_not_seen(_title)`, `fin_budget_recurring_share` in English and Italian. Tests: `tests/test_recurring_share.py`,
`tests/test_account_link.py`, `FinancePlanTest`, `FinanceFormatTest`, the contract-files test. The row layout has no instrumented UI test in this module (the
module's tests are logic tests): the share/overdue decisions are pure properties of the model (`isShared`, `calendar()`) and are tested there.

Not verified here: the real data (no second native person is configured, so no real pair exists to detect), the screens on a device.
