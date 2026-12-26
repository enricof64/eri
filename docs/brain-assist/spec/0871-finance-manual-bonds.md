## 871. ERI Finance: instruments no provider covers, manual prices, bond prices in %, transfers, linking, editing (2026-12-11, branch `feat/wf-manual-bonds`)

`registra_operazione` validates the symbol against Wealthfolio's market data (Yahoo, OpenFIGI). Euronext/SEND government bonds are in
neither, so recording a bond failed with `Could not find '<ISIN>' in market data`, and the first attempt at a purchase also showed the
arithmetic trap: a bond is quoted in % of nominal, so `quantity × price` gave 40.000 × 98,50 = 3.940.000 instead of 39.400.

### 871.1 Contract

- **New optional fields** on `registra_operazione`: `strumento` (`BOND|EQUITY|ETF|FUND`, ETF/FUND are sent to Wealthfolio as `EQUITY`, the
  type it already gives to a fund), `quotazione` (`auto` default | `manuale`), `prezzo_percentuale` (default true for `BOND`, false
  otherwise). With a percentage price the activity carries `quantity = nominal`, `unitPrice = prezzo/100`, `amount = nominal × prezzo/100`.
  Existing calls are unchanged.
- **Ladder** when the check fails with ONLY a «symbol not found» error (any other error, or a symbol that is not an ISIN and not
  `strumento=BOND`, ends in «NON registrata» as before: no silent retry): (1) the activity as sent; (2) if the symbol is an ISIN, again with
  `exchangeMic` = `borsa` (default `XFRA`; Wealthfolio 3.13.1 has the keyless BOERSE_FRANKFURT provider for stocks/ETFs/bonds and OpenFIGI) and
  `instrumentType` = `strumento` or `BOND`: auto-priced, no `quoteMode`; (3) only if that also fails, `quoteMode: "MANUAL"` (with the
  `instrumentType` the caller asked for, no BOND guess). `quotazione=manuale` skips (1) and (2). Preview and result say which rung was used.
  After a rung-2 import the tool reads the latest stored quote and reports «prezzo automatico attivo» with its date, or honestly «nessun
  prezzo ancora». `borsa` is a 4-letter MIC.
- **`aggiorna_prezzo_manuale(simbolo, prezzo, data?)`** (POST, approval card like the other write): finds the asset by symbol/ISIN
  (`GET /assets`), refuses if it does not exist or its quote mode is not `MANUAL`, converts a % price to a unit price for bonds, and writes the
  quote the way Wealthfolio's own editor does: `PUT /market-data/quotes/{assetId}` with
  `{id: "<assetId>_<YYYY-MM-DD>_MANUAL", createdAt, dataSource: "MANUAL", timestamp: "<YYYY-MM-DD>T00:00:00Z", assetId, open=high=low=close=adjclose, volume: 0, currency}` (204). Future dates refused.
- **Agent**: the `eri-finance` preset knows the flow and asks for the «Lista movimenti» screenshot, because the «Dettaglio titolo» screen
  has no purchase date or price paid.

- **Transfers**: `registra_operazione` accepts `TRANSFER_IN` / `TRANSFER_OUT` (securities with a quantity and unit price, no cash leg in that
  account). Use `TRANSFER_IN`, not `BUY`, when the money already left ANOTHER account (a `BUY` would make cash negative there).
- **Linking the outflow**: `cerca_uscita_collegata(importo, data, nome, tolleranza_giorni, tolleranza_importo)` (read) lists `WITHDRAWAL`
  rows of any account near an amount and a date, name/ISIN/quantity matches first; a coupon bond's cash value exceeds price × quantity +
  fees by the accrued interest, hence a percentage tolerance. For a `TRANSFER_IN` the preview names the best candidate (other account only)
  and the activity comment starts with «Collegata all'uscita <conto> del <data> di <importo> (id xxxxxxxx)». Bank-imported rows are never
  modified; no match is said, and never blocks the recording.
- **Generic, per-operator rules**: nothing bank-specific is in the repository. Optional `FINANCE_LINK_RULES_FILE` (JSON, next to the
  categories file; example `integrations/portfolio-tracker/link-rules.example.json` with invented patterns): `amount_tolerance_pct`,
  `days_window`, `outflow_patterns` (only matching descriptions are candidates), `name_patterns` and `quantity_patterns` (regex, group 1).
  Absent or invalid file (a bad regex is skipped) = generic defaults: amount, date window, instrument name or ISIN in the description.
- **Edit and delete**: `modifica_operazione(id, data, quantita, prezzo, importo, commissioni, nota, prezzo_percentuale)` and
  `elimina_operazione(id)` (POST, approval card, `conferma=false` = dry run showing before/after). The id is the 8-character prefix the
  tools print. Rows are matched by the tag `[ERI Finance]` the tools put in the comment they write (Wealthfolio gives `sourceSystem: CSV` to
  API imports and bank imports alike, so it cannot tell them apart): any other row is refused unless the person explicitly asks
  (`riga_non_mia`). A database backup (`POST /utilities/database/backup`) is taken before every edit or delete and its file name is
  reported. Payloads: `PUT /activities` with `{id, accountId, activityType, activityDate, quantity, unitPrice, amount, currency, fee, comment,
  isDraft, symbol: {id: assetId}}` (`symbol` omitted for cash rows; `activityDate`, not `date`), `DELETE /activities/{id}`.
- **Agent**: the preset carries `can_consult: true` and a «TAX SPECIALISTS (consult_agent)» paragraph (ERI Fiscale Italia / Francia for
  cited tax answers, both in one step for cross-border questions, each limited to its country); nothing about one person's residence in
  the repository. The two tax presets are not stored in the repository, so their `callable` flag is not set here.

### 871.2 Verified

**Not verified:** that Boerse Frankfurt really delivers a price for these ISINs after the first real import (the check was verified by the coordinator, not the quote); only tests with a mocked Wealthfolio cover rung 2.


Against a throwaway Wealthfolio 3.13.1 (empty data, no network access to the real portfolio): check with `quoteMode MANUAL` +
`instrumentType BOND` is valid; import creates a manual-priced BOND asset; `PUT` of a manual quote returns 204 and, after a recalculation,
an invented 50.000 nominal bought at 99,30 and quoted 99,44 values 49.720 with cost 49.660 (fee 10 included). `TRANSFER_IN` with a symbol, quantity and unit price checks and imports valid; `PUT /activities` (200) and `DELETE /activities/{id}` (200) work
with the payloads above; the backup endpoint answers `{filename}`. Unit tests use a mocked Wealthfolio (the backup is never run live from tests).

### 871.3 A bond that reaches maturity (2026-12-12)

Wealthfolio never closes a bond at maturity: the position stays open at its last price until a row says otherwise. No new tool is needed;
`registra_operazione` already carries every piece, and the preset (`eri-finance.json` 2.4.0, both language variants, under 8000 characters) says how:

1. `SELL`, `strumento` BOND, `quantita` = the NOMINAL, `prezzo` = the redemption price in % of nominal (100 at par, below par for a call or a
   restructuring), on the redemption date. The same percentage arithmetic as a purchase (§871.1): 40.000 at 100 gives amount 40.000,00.
2. `INTEREST` with `importo` = the last coupon, if it is paid that day.
3. `TAX` with `importo` = the withholding actually taken.

The amounts come from the broker's movement list and are never computed; when the cash that arrived differs from SELL + INTEREST − TAX the agent
asks. A redemption dated in the future is refused (400): it is recorded once it has happened. `conferma=false` gives the dry run, the phone
approval is the confirmation. Tests: `integrations/portfolio-tracker/server/tests/test_bond_redemption.py` (invented bond, nominal and coupon).
