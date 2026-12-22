## 874. ERI Finance: `registra_operazione` binds the price source by itself after every import (2026-12-11, branch `wf-autobind`)

Incident 2026-12-11 10:15: three bonds registered as `TRANSFER_IN` with `strumento=BOND`. Wealthfolio accepted the ISIN on the first rung
of the ladder, so `auto_mic` and `manual` were both false and §873's binding never ran (it only ran after rung 2 or 3, or with an explicit
`fonte_prezzo`). The instruments had no quote (`partialUnpriced`, `marketValue null`); the model improvised with `posizioni`, `quote` and
`aggiorna_prezzo_manuale` (which rightly refused) and a human bound them by hand. The system must do it alone.

### 874.1 Contract

- **After EVERY successful import** of a BUY/TRANSFER_IN whose symbol is an ISIN, on any rung, `registra_operazione` checks the latest
  quote of the instrument (`POST /market-data/quotes/latest`); if none, it triggers one sync and checks again. A quote there: nothing is
  touched, the reply says the price is active. No quote: it binds, inside the SAME approved write, the provider `auto` picks
  (`bf-isin-frac` for a BOND, `bf-isin` otherwise) via the §873 sequence, and reports the first quote, the position value and the 100x
  warning. The provider must exist in `GET /custom-providers`; if not, the reply says «NON impostata» and how to create it.
- **No silent failure**: when binding is not possible or yields no quote, the reply names the exact call (`imposta_fonte_prezzo`, symbol,
  `fonte auto`) and says not to use `aggiorna_prezzo_manuale`. A binding problem never turns a recorded activity into an error.
- **`fonte_prezzo`** stays an explicit override: `auto | bf-isin | bf-isin-frac` always binds (now on any rung, not only 2 and 3); new
  value **`nessuna`** = never bind, price source untouched. Left empty = the automatic behaviour above.
- **Left alone on purpose**: `quotazione=manuale` and the manual fallback (rung 3) keep the §871 behaviour (hint to `imposta_fonte_prezzo`,
  no automatic switch of a deliberately manual instrument); an existing instrument already in MANUAL mode is not switched.
- **Preview** (`conferma=false`) announces «se nessun prezzo arriva dai fornitori incorporati» the planned binding, with the provider code,
  and warns when the provider is missing; `fonte_prezzo=nessuna` is announced too. It still writes nothing, not even a sync.
- `quote` and `posizioni` are unchanged.
- **Agent**: `eri-finance` preset 2.1.1, playbook says registra handles pricing and the model must not try `aggiorna_prezzo_manuale`
  on a bond with an automatic provider; instructions 7904 characters (limit 8000, was 7915).

### 874.2 Verified

Mocked only (`httpx.MockTransport`, tests in `integrations/portfolio-tracker/server/tests/test_price_source.py`): the incident (first rung passes,
no quote) binds alone and reports value; a quote already there or arriving with the sync is left alone; provider missing; `nessuna`;
manual; preview. The real Wealthfolio, portfolio and providers were not touched.
