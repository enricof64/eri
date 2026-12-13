## 922. ERI Finance: assets («Beni»), liabilities, valuation providers and the links to the rest of ERI (2026-12-13, branch `docs/finance-assets-spec`)

Specification of the design `docs/design/2026-12-finance-assets.md` (read it for the research, the categories and the rejected alternatives). **Documentation only: no code, no schema file, no `schema.json` is changed by this section.** It extends the neutral read contract of §900 (v1, optional fields only), the native store of §904, the household view of §917 and the approval pattern of §919. Everything below is the target the implementation PRs (§922.8) must satisfy; **off by default** behind `FINANCE_ASSETS_ENABLED`.

### 922.1 Contract (read, v1 additions)

- **Types** (pydantic in `finance_agent/view/contract.py`, regenerated into `schema.json` at implementation; optional additions inside v1, old clients ignore them):
  - `Asset {id, name, category, subtype?, currency, status(held|sold|archived), scope, owners[{person, share_percent}], my_share_percent, value (my share), value_total, value_as_of, value_source, value_kind(declared|estimate), stale, review_interval_days, purchase?{price, date, fees, down_payment}, rental?(§922.4), attributes{}, links{liabilities[], accounts[], documents[], projects[]}, pending_estimate?}`.
  - `AssetCategory`: `real_estate, vehicle, watch, precious_metal, art, collection, jewellery, business, other`. `real_estate.subtype`: `residence_primary, residence_secondary, rental, land, other`.
  - `AssetValuation {date, amount, currency, source (manual|purchase|appraisal|import:<id>|provider:<id>), kind(declared|estimate), accepted, note?, range?{low, high}, method?}`.
  - `Liability {account_id, name, principal_initial?, principal_residual, residual_as_of, rate_annual?, rate_kind(fixed|variable)?, instalment?, instalment_every?, maturity_date?, next_due?, source(manual|bank|wealthfolio), stale}`.
  - `AssetLink {kind, from_id, to_id, role?, allocation_percent?, origin?, confirmed}`.
  - `AssetProfitability {asset_id, from, to, currency, rent_received, costs_by_kind{}, noi, gross_yield, net_yield, cash_on_cash, versus_expected, reference(value|purchase), n_confirmed, n_unconfirmed, basis}`.
- **Routes** (`GET /app/view/v1/…`, same envelope and `meta` as §900, capabilities `assets, asset_valuations, liabilities, rental_profitability, asset_documents, valuation_providers`, default false): `assets?category=&status=`, `assets/{id}`, `assets/{id}/valuations`, `assets/{id}/profitability?from=&to=`, `assets/{id}/transactions?confirmed=`, `assets/{id}/documents`, `liabilities`, `assets/reconciliation`. brain-assist forwards them as reads like every §900 route.
- **`basis` of every total** that now includes assets names them: `includes` lists asset names with their value dates; `excludes` names the stale or provider-estimated ones when shown separately; the §900 text «manually valued assets» under `excludes` is removed for a person who has assets. Equity: `value (my share) − Σ(principal_residual × allocation% )`, `source` and `as_of` the oldest of the two inputs. LTV: `debt ÷ value`, same `basis`. Gain since purchase uses `purchase.price` and is labelled.
- **Errors**: `finance.asset_not_found` 404, `finance.asset_invalid` 422, `finance.asset_not_visible` 404 (never 403: existence is not revealed), `finance.asset_link_invalid` 422, `finance.asset_disabled` 404.

### 922.2 Store (native `finance` schema, migration `schema_version` 2)

All idempotent (`IF NOT EXISTS`), applied by `PgStore.ensure_schema()` with the owner role, every row carries `person` or `scope` like the existing tables; statements are bound parameters.

| Table | Key columns |
|---|---|
| `finance.asset` | `id text PK`, `scope`, `person` (creator), `name`, `category`, `subtype`, `currency char(3)`, `status`, `acquired_on`, `disposed_on`, `purchase jsonb`, `rental jsonb`, `attributes jsonb`, `review_interval_days`, `notes`, `created_at` |
| `finance.asset_owner` | `asset_id`, `person`, `share_percent numeric(5,2)`; CHECK each share in (0,100]; a trigger-free check at write: sum ≤ 100 |
| `finance.asset_valuation` | `id bigserial`, `asset_id`, `on_date`, `amount numeric(16,2)`, `currency`, `source`, `kind`, `accepted bool`, `note`, `range_low`, `range_high`, `method`, `created_by`, `created_at`; append-only (no UPDATE except `accepted` false→true by an approved write) |
| `finance.liability_terms` | `account_id PK` → `finance.account` (`kind='loan'`), `principal_initial`, `principal_residual`, `residual_as_of`, `rate_annual`, `rate_kind`, `instalment`, `instalment_every`, `maturity_date`, `next_due`, `source` |
| `finance.asset_link` | `id bigserial`, `kind` (`liability`,`account`,`document`,`project`,`transaction`,`invoice_payment`), `asset_id` (nullable for `invoice_payment`), `target_id text`, `role`, `allocation_percent`, `cost_kind`, `origin` (`manual`,`rule`,`account_default`), `confirmed bool`, `created_by`, `created_at`; unique `(kind, asset_id, target_id)` |
| `finance.asset_rule` | `id`, `asset_id`, `match jsonb` (account, normalised substring, amount range), `cost_kind`, `enabled` |
| `finance.valuation_setting` | `asset_id`, `provider`, `enabled`, `auto_accept` (default false), `last_ok_at`, `last_error` |

Transactions are linked by `asset_link(kind='transaction', target_id=<transaction id>)`; **no column is added to `finance.transaction`**, so the wrapper's bank feed and native import link the same way. Removing an asset removes links, never the transaction. No foreign key to the project store (different service and role): a link of kind `project` stores the project id and is validated at read time; the project side stores a new link kind `finance_asset` in `brain_project_links` (additive entry in `LINK_KINDS`, `brain_core/scopes/spaces.py`). Dangling links read as «unavailable».

**Wrapper sidecar**: the same tables, with `asset.provider` and `asset.provider_asset_id` set; the asset's name, currency and value history come from Wealthfolio (read through `ReadOnlyWealthfolio`), everything else from the sidecar. Writes to Wealthfolio use `commit_alternative_asset` (kind enum upper-case: `PROPERTY`, `VEHICLE`, …; later values through the quote-import pair) behind the §919 card.

### 922.3 Ownership, visibility and the household

- **Scope decides.** An asset is readable by its owners (rows in `asset_owner`) and, for `scope=joint:<group>`, by the holders of the group. Nothing else grants sight of it: not project membership, not a link, not a conversation. A project, a document or a transaction link shows an unreadable asset as «A linked asset you cannot see» with no name when the asset is personal to somebody else.
- **Project pages and the Brain** resolve linked assets through the caller's identity: members without asset access receive nothing beyond the fact that a link exists (and only if the asset's owner allowed names to show on the project; default: name and category visible to project members, value never). `ask_brain` and the Finance agent apply the same check.
- **Household (§917)**: each owner's share, converted to the base currency, enters that person's own totals only if they opted in. A co-owned asset is counted **once** in the household as the sum of the shares of the owners who agreed (decision 1 of the design; the alternative «every owner must agree» is a flag `FINANCE_ASSETS_HOUSEHOLD_RULE=all` with default `any`); an owner who did not agree appears as «not shared» with no figure. The linked liability follows the same rule so the household net never has the asset without its debt. The household receives names, category and share-weighted value of **co-owned** assets only; never valuation notes, documents, linked transactions, profitability, or the other adult's personal assets' details. `HouseholdShare` gains optional `assets` and `asset_liabilities` totals.
- **Never in a push, a log, an error or telemetry**: values, debts, names of art or jewellery. A push may say «An asset needs a value update». Attention cards carry no amount on the lock screen.

### 922.4 Residence and rental

`rental` object (only when `subtype=rental`): `rent_expected_monthly`, `lease_start`, `lease_end`, `tenant` (free text, optional, never in a notification or in the household share), `rent_account` (account id, optional), `deposit`, `expected_costs[{kind, amount, every}]`. A residence has none of it. Changing the subtype keeps the block.

### 922.5 Transactions, rules and profitability

- **Cost/income kinds**: income `rent`; cost `condominium, property_tax, insurance, maintenance, utilities, mortgage_interest, mortgage_principal, agency_fee, other`. `mortgage_principal` is a transfer, never a cost.
- **Association**: manual (one or a batch, behind the §919 card when initiated by the agent; direct in the UI by the owner), `account_default` for every transaction of an account linked to the asset, `rule` from `asset_rule`. Rule and default associations are stored with `confirmed=false` until the person confirms in a batch; unconfirmed rows are **excluded** from every profitability figure and counted in `n_unconfirmed`.
- **Never silent on another adult**: association (any origin) runs only over accounts the caller can already read, and a joint asset may only associate movements of a joint account. A rule never reads a movement of the other adult's personal account; a description or merchant is never copied to a place the other adult can read.
- **Profitability** (per period, calendar year is a period), over confirmed links, asset currency, FX at booking date labelled in `basis`:
  `rent_received = Σ rent`; `operating_costs = Σ costs except mortgage_principal and mortgage_interest`; `noi = rent_received − operating_costs`; `gross_yield = rent_received ÷ ref × 100`; `net_yield = noi ÷ ref × 100`, `ref` = current value or purchase price (both returned); `cash_on_cash = (noi − mortgage_interest − mortgage_principal) ÷ base`, `base` = average equity over the period or `purchase.down_payment` (`reference` says which); `versus_expected = rent_received ÷ (rent_expected_monthly × months) − 1`; months with an active lease and no `rent` income are listed as vacancy candidates. Insufficient data answers `null` with a warning, never zero. No tax computation; the standing «verify with a tax advisor» line applies.

### 922.6 Valuation providers

- **Interface** (`finance_agent/assets/valuation.py`): `ValuationProvider {id, categories, needs[], valuate(asset_ref, as_of) -> Estimate|None, health()}`, errors `ProviderError`, `NotConfigured`, `RateLimited`; `Estimate {amount, currency, as_of, range?, confidence?, method, source_label}`. Registry like `native/providers.py`.
- **Nothing is hard-coded or enabled by default.** Credentials are host files or secret-store references (`FINANCE_VALUATION_<ID>_KEY_FILE`), never in the repository, database, log or push. The installer maps categories to providers; a person can switch estimates off per asset (`valuation_setting`).
- **What leaves the server**: only the descriptive `attributes` the person entered for that asset (and an address string only if they put one), while estimates are on for it; nothing about owners, balances or other assets; each call is audited (provider, asset id, time), never the response body in a log.
- **Estimate handling**: stored as an `asset_valuation` row with `accepted=false`, `kind=estimate`, `source=provider:<id>`; the UI shows a banner with Approve / Ignore; approval is an approved write (`finance_write`, §919: frozen arguments, no confirmation by the agent) that sets `accepted=true`; a manual value dated after the estimate always wins in the display; `auto_accept` (default false) is an explicit per-asset setting and the history still labels the source. An estimate older than the current value is ignored.
- **Free sources** are adapters of the same interface and return a zone range, labelled as such. **Examples, neutral and unverified** (terms, licences, prices and coverage were not checked): the Italian revenue agency's OMI per-zone quotation table (real estate), a watch price-index service such as WatchCharts, used-car valuation services such as Autouncle or the trade's Eurotax/Autovista, a spot-price feed for metals (computed from weight and fineness). None is a dependency.
- Health: `data_health` rows per provider; a failing provider never blocks any screen.

### 922.7 Documents and reconciliation

- **Links**: `asset_link(kind='document', target_id='paperless:<id>' or a RAG doc id, role in deed|insurance|invoice|lease|certificate|tax|other)`. A resolver `document_ref(id)` (read-only; title, dates, tags, optional custom fields `amount`, `due_date`) is the only new Paperless access; attachments are never opened (§844 stays).
- **Mail intake (§858)**: when the forwarding mail names an asset (subject), the filed document is *proposed* for linking in the confirmation reply and card, never linked silently.
- **Reconciliation** (`GET assets/reconciliation`): lists documents with an amount and cost transactions of the asset not yet paired; proposes a pair when amounts are equal within a tolerance (default 0.5%), dates within a window (default 30 days) and counterparty text overlaps; the person confirms (`invoice_payment` link). Output also gives «paid on {date}» and «unpaid» states. Documents are never edited.

### 922.8 Agent tools

Reads (compact text under 4000 characters, with the `basis` line): `assets_list`, `asset_detail`, `asset_profitability`, `asset_documents`, `liabilities_list`. Writes, each ONE call, approval card on the phone, frozen arguments, never confirmed by the agent: `asset_create`, `asset_set_value`, `asset_link_transaction` (one or a batch), `asset_link_document`, `asset_link_liability`, `asset_accept_estimate`. `operation_id`s are final at implementation. Tool descriptions are English, and results carry no value in any notification.

### 922.9 Screens and strings (web and Kotlin core)

Assets list; asset page (value and history with manual/estimate markers, debt, income for rentals, transactions, documents, projects, pending-estimate banner); add/edit form with a manual value first; reconciliation; the shared-assets block of the household screen. Strings are keys in the catalogues with an `en` value, `it` translations in the Italian catalogues (never the only version): `assets.title`, `assets.add`, `assets.category.<key>` (9), `assets.value.as_of`, `assets.value.source.manual`, `assets.value.estimate`, `assets.value.stale`, `assets.share`, `assets.debt`, `assets.equity`, `assets.ltv`, `assets.rental.expected`, `assets.rental.effective`, `assets.yield.gross`, `assets.yield.net`, `assets.cash_on_cash`, `assets.tx.unconfirmed`, `assets.docs.invoice_unpaid`, `assets.docs.invoice_paid`, `assets.estimate.approve`, `assets.estimate.ignore`, `assets.private_hidden` (English values in the design §12).

### 922.10 Phases (small PRs, in order)

1. Model, native store (`asset`, `asset_owner`, `asset_valuation`), manual value, API, web list and page, net-worth basis. 2. Liability terms, asset↔liability links, debt, equity, LTV, wrapper loans. 3. Residence vs rental block. 4. Transaction links, dedicated-account default, rules with confirmation, profitability. 5. Document links, resolver, reconciliation, mail-intake hint. 6. Project link kind `finance_asset`, project page block, Brain coverage. 7. Wealthfolio alternative-asset adapter with sidecar; household shares of assets. 8. Valuation provider registry, pending estimates, approval, one open-data reference adapter. 9. Kotlin core and app screens, en+it.
**Not included, on purpose**: automatic valuation without approval, any provider shipped enabled, tax computation, inheritance/beneficiary packs, non-household sharing, bare-ownership/usufruct modelling, depreciation schedules.

### 922.11 Tests and what is verified (target)

Planned, none run (this section is documentation): golden vectors (invented) for equity, LTV, split-loan allocation, yields, cash-on-cash and versus-expected, shared in `golden_vectors.json` with the Kotlin `commonTest`; privacy tests (no endpoint returns another person's asset; a project member without access gets nothing beyond a link; a rule never touches the other adult's account; household counts a co-owned asset once; values absent from logs and pushes); a pending estimate never changes the current value; the provider receives only descriptive attributes; the schema applies twice; flag off = 404 on every route. **Not verified**: Wealthfolio's alternative-asset and loan reads on the running 3.13 (shapes from `NATIVE_MCP.md`, first real call is the flag), every provider's terms and coverage.
