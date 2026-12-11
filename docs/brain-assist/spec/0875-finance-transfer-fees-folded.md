## 875. ERI Finance: fees on securities transfers are folded into the cost, never sent as `fee` (2026-12-11, branch `wf-transfer-fees`)

Incident 2026-12-11: four `TRANSFER_IN` rows (securities arriving in an investment account whose cash had already left ANOTHER account
through a linked bank outflow) were recorded with `commissioni` as the Wealthfolio `fee`. Wealthfolio charges `fee` to the account's cash,
and a transfer has no cash leg to fund it: the investment account's cash went to -177.26 EUR and net worth was understated. The fees were
already inside the linked bank outflows (price x nominal + fees + accrued interest). Fixed by hand on the real instance; this section makes
the tools do it alone.

### 875.1 Contract

- **`registra_operazione`, `tipo` TRANSFER_IN**: `commissioni` are never sent as `fee` (always 0). They go into
  `unitPrice = (quantity x quoted price + fees) / quantity` and `amount = quantity x quoted price + fees` (bonds: the quoted price is
  `prezzo / 100` when `prezzo_percentuale`). The comment records `quoted price X, fees Y folded into the cost basis`. BUY/SELL keep `fee`:
  they have a cash leg. **TRANSFER_OUT keeps `fee` too** (a real charge on the source account's cash); its preview warns that the fee will debit that account's cash.
- **Preview** (`conferma=false`) shows the folded unit price and total and states that no cash moves in this account. The link search
  against the bank outflow is unchanged (the folded amount equals the old amount + fee).
- **`modifica_operazione`** on a TRANSFER_IN whose fee is > 0 warns and offers the folding (`ripiega_commissioni=true`: fee to 0,
  unit price and amount rebuilt, comment noted). Asking to ADD a fee to a TRANSFER_IN is refused with the same offer; an unrelated edit of a
  row that already has a fee goes through with the warning.
- **`controlla_cassa`** (read, GET `/conti/controlla-cassa`): lists every account with negative cash and what caused it: fees on
  transfers (with the remedy) and, when recorded cash outflows exceed inflows, the hint that deposits may be missing. `conti` prints a
  one-line warning pointing at it whenever an account is negative.
- The preset instructions are unchanged (7904/8000); the tools carry the behaviour, the `conti` warning carries the discovery.
