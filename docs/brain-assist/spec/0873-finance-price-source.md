## 873. ERI Finance: automatic price source for instruments no built-in provider prices (2026-12-11, branch `wf-price-source`)

After §871 a bond could be recorded, but its price stayed manual or relied on Wealthfolio's built-in `BOERSE_FRANKFURT`, whose history
endpoint answers an empty object for these bonds, while Yahoo skips bonds. The result was a position nobody could value without typing
prices. §873 binds the instrument to a Wealthfolio **custom provider** on the Börse Frankfurt `price_information` JSON.

### 873.1 Contract

- **Providers** (`integrations/portfolio-tracker/providers/`): `bf-isin` (price as quoted: bonds in % of nominal, funds in currency) and
  `bf-isin-frac` (same, `factor 0.01`: a fraction of nominal). `install_providers.py --url ...` creates the missing ones through
  `POST /custom-providers`; dry run by default, `--apply` writes, an existing provider is never overwritten, the password comes from
  `WEALTHFOLIO_PASSWORD(_FILE)`. No personal data in the files.
- **Why two**: Wealthfolio values a position as `quantity × latest quote`, no `/100`. §871 records a bond as `quantity = nominal`,
  `unitPrice = pct/100`, so a bond MUST use `bf-isin-frac`; a % quote on a nominal quantity values it 100 times too high.
- **`imposta_fonte_prezzo(simbolo, fonte = auto | bf-isin | bf-isin-frac | manuale, conferma?)`** (POST, approval card, `conferma=false`
  is a dry run that reads only). `auto` = `bf-isin-frac` for `instrumentType BOND`, `bf-isin` otherwise. It refuses, naming how to create
  them, when the provider is not in `GET /custom-providers`; refuses an instrument with no ISIN. Sequence: (1) a MANUAL asset goes back to
  `MARKET` (`PUT /assets/pricing-mode/{id}`); (2) `PUT /assets/profile/{id}` with the profile from `GET /assets/profile?assetId=` minus the
  read-only fields, plus `providerConfig {preferred_provider: CUSTOM_SCRAPER, custom_provider_code}`; (3) only quotes of ANOTHER source
  dated today are deleted (`DELETE /market-data/quotes/id/{id}`), because they make the incremental sync skip the day; older history is kept;
  (4) `POST /market-data/sync {assetIds, refetchAll: true}`; (5) `GET /market-data/quotes/history?symbol=<assetId>` and the holdings: it
  reports the first quote, quantity and value. `manuale` only sets the pricing mode to `MANUAL`.
- **Scale check**: for a BOND, a quote or a value per unit above 5 is reported as «100 VOLTE TROPPO ALTO» (a % quote on a nominal quantity),
  below 0.05 as «TROPPO BASSO», both loudly and with the fix. An explicit `bf-isin` on a bond warns in the preview too.
- **`registra_operazione`**: new optional `fonte_prezzo` (`auto | bf-isin | bf-isin-frac`). For a BUY/TRANSFER_IN of an ISIN-symbol
  instrument the binding runs after the import inside the SAME approved write; the preview announces it and warns if the provider is
  missing. A binding failure never turns a recorded activity into an error: the reply says the source is not set. Without `fonte_prezzo`,
  when the instrument ended manual or no quote arrived, the reply tells to call `imposta_fonte_prezzo`.
- **Agent**: the `eri-finance` preset (version 2.1.0) lists the tool and the playbook; instructions stay under the 8000-character limit.
- **Terms**: `api.boerse-frankfurt.de` is an undocumented website API, personal use, a few requests a day (one sync per instrument per
  day), it may change. No Financial Times or Borsa Italiana scraping is added (README of the providers folder).
- Tool count 43 → 44; `register.py` keeps `imposta_fonte_prezzo` under the phone approval (§19.3), never trusted.

### 873.2 Verified

**Live on a throwaway Wealthfolio 3.13.1 (by the coordinator, 2026-12-11, before this change):** the two custom providers price real ISINs;
the profile PUT binding, the stale-quote DELETE, the sync (204) and the history read work in the order above. `PUT /assets/pricing-mode`
is from the same runbook.

**Mocked only (this change):** every code path of `imposta_fonte_prezzo`, `fonte_prezzo`, `install_providers.py` and the 100x checks, against a
fake Wealthfolio behind `httpx.MockTransport`. **Not run against the real portfolio**, and the real provider list is untouched: the
providers must be installed there with `install_providers.py --apply` before the first binding.
