## 877. ERI Finance: securities bought with cash from another account use Wealthfolio's internal-transfer model, never an unlinked TRANSFER_OUT (2026-12-11, branch `fix/finance-reclass`)

Incident 2026-12-11: securities bought with cash held in another account were recorded as `TRANSFER_IN` in the investment account, with only a
reference in the comment. The matched bank outflow stayed a `WITHDRAWAL`, so Wealthfolio's Spending view counted about 217k EUR of investment
purchases as spending (spending 373k instead of about 156k).

**First attempt (rejected, never shipped):** turn that outflow into `TRANSFER_OUT` with a `PUT /activities`. Verified wrong on a throwaway
Wealthfolio 3.13.1: the Spending view keeps an UNLINKED `TRANSFER_OUT` as `cashFlowBucket: spending` (`transferLinkStatus: unlinked`); `PUT`
ignores `sourceGroupId`; `POST /activities/link` refuses a securities `TRANSFER_IN`. Only a LINKED pair is out of spending.

### 877.1 The model (verified live on a throwaway 3.13.1, empty data dir, 2026-12-11; the real instance was never touched)

1. The imported bank outflow (cash `WITHDRAWAL`) is converted into an internal cash transfer to the investment account:
   `POST /activities/convert-to-transfer {"activityId": <outflow>, "counterpartAccountId": <investment account>}` (a prior read-only
   `POST /activities/convert-to-transfer/split-effects` with the same body reports category splits that would be discarded). The row becomes
   `TRANSFER_OUT` (amount, date, notes unchanged, no duplicate), Wealthfolio CREATES the cash `TRANSFER_IN` leg in the investment account, both share
   one `sourceGroupId`, `metadata.transfer.kind = internal_cash`. Spending search: `transferLinkStatus: linked`, `cashFlowBucket: saving` (the
   investment account is not a spending account; two spending accounts would be `neutral`), `visibleSpendingAmount: 0`.
2. A `BUY` in the investment account whose fee closes the gap: `quantity x unitPrice + fee = bank outflow`. The fee carries the declared fees, the
   accrued interest and the rounding. Verified: investment cash 0, holding cost basis = the outflow, net worth and the bank account's cash unchanged
   against the old TRANSFER_IN recording. An existing asset is reused (its price-source binding survives deleting the old TRANSFER_IN).
3. Undo: `POST /activities/unlink {activityAId, activityBId}` (leaves an unlinked `TRANSFER_OUT`, bucket spending again), `DELETE` the cash leg,
   `PUT /activities` back to `WITHDRAWAL` (`activityDate` not `date`, no symbol on a cash row). `GET /activities/<id>/transfer-pair` returns
   `{transferOut, transferIn}`. Also found: `POST /activities/transfer-pair` (cash pair from scratch: `fromAccountId`, `toAccountId`, `activityDate`,
   `sourceAmount`, `destinationAmount`, currencies, `notes`, `transferMode: cash`; not used here: the bank row already exists),
   `POST /activities/transfer-match-candidates {activityId, windowDays, limit}`, `POST /activities/link {activityAId, activityBId}` (cash pairs only).
   The Spending view needs the account type `CASH` and the account in `/spending/settings`; `POST /spending/cash-activities/search {dateFrom, dateTo}`
   returns all rows, no pagination.

### 877.2 Tools

- **`registra_operazione`, `tipo` BUY, new `uscita_collegata` (`auto` or the outflow id)**: finds the outflow (`auto`: exactly one plain
  `WITHDRAWAL` in another account within the §871 amount tolerance, date window and operator `outflow_patterns`; zero or several = refused with the list,
  nothing written). Refused too: same account, other currency, an outflow below the cost (cash would go negative), above the tolerance. Preview: the
  conversion, the total fee split `declared + accrued interest/rounding`, the backup. Approved write: backup, BUY import (fee = outflow - cost), convert
  the outflow. If the conversion fails the BUY is deleted again and the reply says `NON registrata` (nothing changed); a failed backup writes nothing.
  Reply names the backup file. `tipo` TRANSFER_IN stays for securities arriving from another broker (§875 fee folding still applies); when an outflow
  looks like its payment the preview says so and points at BUY + `uscita_collegata`. Bank rows are otherwise never edited.
- **`riclassifica_trasferimento(id, verso, conto_titoli)`** (write, approval card): `id` = the outflow still counted as spending. `TRANSFER_OUT`:
  dry run lists the steps; if a securities `TRANSFER_IN` of the investment account points at the outflow (note `(id xxxxxxxx)` or amount within the
  tolerance and window) it is replaced: backup, BUY (same account, date, symbol, quantity, unit price; fee closes the gap), delete the TRANSFER_IN,
  convert the outflow (a failure mid-way names what was done and the backup). Without such a purchase the cash lands in `conto_titoli` and waits for a BUY
  (stated in the preview). `WITHDRAWAL`: the undo of 877.1 (3), only for a linked cash pair.
- **`cerca_trasferimenti_mancanti(dal, al, limite)`** (read only): rows of the Spending search with `cashFlowBucket = spending`, not linked, whose
  description matches `cashflow.SECURITIES_PATTERNS` or the operator's `outflow_patterns`, or that an investment note names; each with the matching
  TRANSFER_IN/BUY and the action to take. Never writes.
- **`scripts/migrate_purchases.py`**: finds the legacy purchases (securities TRANSFER_IN pointing at an outflow still counted as spending), dry run by
  default, `--ids ... --apply` runs the tool per purchase. Verified on the throwaway (two legacy purchases: net worth, bank cash unchanged; investment
  cash 0; cost = outflow; both outflows linked and out of spending).

### 877.3 Analytics over the raw bank feed (unchanged by the redesign)

`raw_transactions` (Postgres, read-only) is separate from Wealthfolio and the analytics have no Wealthfolio access. `cashflow.normalize` applies
`investment_outflow` to outflows no rule called a transfer/investment: `kind = TRANSFER_OUT` becomes `trasferimento` (or `investimento` when the
description names securities); a negative row left in «Altro» whose description matches the securities patterns becomes `investimento` (counted as
`investito`). A converted outflow arrives as TRANSFER_OUT with its original bank description, so it is invested, not spent. A category rule always wins.
A purchase whose wording matches no pattern and was never converted still counts as spending: add `outflow_patterns`.

### 877.4 Preset and wiring

`eri-finance.json` (EN and `it` instructions, both under 8000 chars): BUY + `uscita_collegata`, never TRANSFER_IN for this, old purchases through
`cerca_trasferimenti_mancanti` then `riclassifica_trasferimento`. `riclassifica_trasferimento` is in `register.py`'s approval list; both new tools are
in the `api-finance` sub-pack. No new environment variable.
