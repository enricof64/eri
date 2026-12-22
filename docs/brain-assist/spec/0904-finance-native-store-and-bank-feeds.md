## 904. Finance native store and bank feeds (2026-12-13, branch `finance-native`)

Step 4 (server) of ERI Finance (design `docs/design/2026-12-finance-evolution.md` §17-§20; contract §900). The **native mode** keeps the
accounts and movements in ERI's own `finance` schema, fed by the installer's OWN open-banking provider or by statement files, and answers the
**same read contract** as the Wealthfolio wrapper. It replaces what the host's n8n workflow did (pull PSD2 data with Enable Banking into a raw
table). Server only: no Kotlin, no screen, nothing deployed, nothing written to Wealthfolio. **Off by default** (`FINANCE_NATIVE_ENABLED`).

### 904.1 Contract

- **Provider-neutral bank feed**: `finance_agent/native/providers.py` defines `BankFeedProvider` (`institutions`, `start_consent`,
  `complete_consent`, `balances`, `transactions`; errors `ProviderError`, `ConsentExpired`, `NotConfigured`) and a registry. Every installer picks
  their provider; the store, the sync job and the screens only see the neutral records of `native/model.py`. The institution's **logo is a URL the
  provider gives at run time** (cached on the device, ripiego on the initials): no logo and no bank name in the repository. **Powens** has its place
  in the registry and is not implemented (the sandbox account could not be opened on 2026-12-13); Plaid was dropped.
- **Enable Banking adapter** (`native/enable_banking.py`): the n8n logic moved into ERI (RS256 token with the application id as `kid`, `/aspsps`,
  `/auth`, `/sessions`, `/accounts/{uid}/balances|transactions` with the continuation key, debits made negative, closing balance preferred). Credentials
  are **host files**: `FINANCE_EB_APP_ID(_FILE)`, `FINANCE_EB_KEY_FILE`. Only the **last four characters** of an IBAN are kept.
- **Statement import** (`native/importer.py`, `native/service.py`): CSV (configurable mapping: delimiter, date format, decimal separator, one signed column
  or debit/credit, several description columns, preamble lines, inverted card exports), OFX (SGML and XML, closing balance) and QIF. Every movement
  gets a **stable fingerprint** (account, day, amount, folded text, rank among identical ones in the file): importing a file twice, or two overlapping
  statements, never counts a movement twice, and two identical coffees stay two. Bad lines are listed, the rest is imported. 5 MB / 20,000 rows cap.
- **Schema `finance`** (`native/schema.sql`, idempotent, applied by `PgStore.ensure_schema()`): `connection`, `account` (kind, `tipo`
  personale|cointestato, `titolari`, mask, balance and whether it is `manual`), `transaction` (unique per account and fingerprint), `category_rule`,
  and, as MODEL ONLY for the later screens, `envelope`, `envelope_period`, `goal`, `goal_account`, `recurring_item`, `split_rule`, `settlement`,
  `data_health`, `audit`. Its own login role owns the schema (`integrations/portfolio-tracker/sql/finance-native-role.sql`); `PgStore` refuses a
  superuser, runs only the vetted statements (bound parameters, no string building) and never touches `raw_transactions`.
- **Native adapter** (`native/adapter.py`): net worth in three views with a `basis` (the history is rebuilt backwards from the current balance and the
  booked movements), accounts, allocation (asset, type/class, currency), the investment/savings account with movements and a computed money-weighted
  return, goals over linked accounts. Declared **false** in `capabilities`: positions with prices, lots, per-period movers, regions and sectors,
  envelopes. The bank views (`cashflow`, `categories`, `sankey`, `recurring`, `budget`, `attention`) are NOT re-implemented: `CompositeSource` serves
  native movements in the shape of the raw feed, so the same code, de-duplication and transfer pairing read them (`native/wiring.py`).
- **Mode per person**: with the flag on, a person is `native` when listed in `FINANCE_NATIVE_USERS` (`*` = everybody) or has no Wealthfolio connector,
  `wrapper` otherwise; `/status` says which. A native store that is down answers 503 to native people and never takes the wrapper or the host's own feed
  down.
- **Sync job** (`python -m finance_agent.native.sync`, from the host's scheduler): per connection, window = last day seen minus 7 days (banks book late;
  first pass 90 days), idempotent by fingerprint, one bad bank never stops the others, an expired consent is recorded without calling the bank, the
  freshness ledger (`data_health`) is written. The Today strip gets `consent_expiring` (warn within 14 days, alert within 3 or over) and `frozen_account`
  (feed in error; plus the existing no-movement card).
- **Scopes are per request** (fix 2026-12-13): the native accounts join `scopes.load()` through an app-level dependency (`native.wiring.bind_scopes`, a ContextVar), so the
  agent's cash-flow tools see them without any screen call and one failed read cannot empty them for other requests; a store that is down answers 503 (not 403) to people who live there.
- **Superseded** by §919 (the routes exist) and §932 (call budget, adoption, `sync --dry-run`).
- **Not done, on purpose**: HTTP endpoints to start a link or upload a statement (`service.start_link`, `complete_link`, `import_statement` are ready;
  they need the approval card of the apps and brain-assist forwards GET only today), the screens, writes to Wealthfolio, any deploy or flag switch,
  envelopes and split rules beyond the model, Powens.

### 904.2 Tests and what is verified

- `tests/test_native_providers.py` (Enable Banking on a fake transport: the token verifies with the public key, pagination, signs, error classes, no
  secret in any message), `test_native_importer.py`, `test_native_store.py` (memory store, vetted statements, fake psycopg, composite source parity),
  `test_native_sync.py`, `test_native_view.py` (every native route validated against the §900 models; isolation between people; the flag; 503 without
  taking the wrapper down). All data is invented.
- **Verified once against a real PostgreSQL 16** (a throwaway container with the dedicated role): the schema applies twice, inserts are idempotent,
  per-person scoping, goals, health, a superuser DSN is refused, the role cannot create objects in `public`. **Not verified**: Enable Banking's live API
  (no account here: the calls follow its public reference), a real bank's CSV, and the apps.
