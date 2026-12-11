# Wealthfolio's native MCP server in ERI Finance

SPEC §878. Wealthfolio 3.13 ships its own MCP server. ERI Finance uses it as the **primary, generic backend** for
Wealthfolio data, and keeps its own tools (`finance-agent`) only where they add something the native interface
lacks. This page is the setup guide, the verified tool catalogue and the decision table. The machine-readable
versions are `mcp/catalog.json` and `mcp/decisions.json` (the tests read them); the general pattern is in
[`docs/dev/integration-contract.md`](../../../docs/dev/integration-contract.md).

Verified on 2026-12-11 against Wealthfolio **3.13.1**: the tool list of the real instance with a read-only token
(`tools/list`, plus the shape of eight read calls, keys and counts only), and the write side on throwaway instances with
an empty data directory (deleted afterwards): all 83 tools listed with a full-scope token and per scope; 16 of the 24
previews called and shown to store nothing (state compared before and after); 7 of the 26 write tools run to success
(`commit_account_change`, `commit_activity_draft(s)`, `commit_activity_updates` incl. void, `commit_activity_import`,
`commit_alternative_asset`, `refresh_market_data`). The other 19 write tools and 8 previews were only read from the
schema (or rejected by it in the probe): the catalogue's *Observed* column says which. Nothing was written to the real
instance.

## 1. What it is

`POST <base>/mcp`: MCP streamable HTTP (SSE replies, `Mcp-Session-Id`, `initialize` then `notifications/initialized`
then `tools/list` / `tools/call`), authenticated with a **personal access token** (`Authorization: Bearer ...`).
The token's **scopes** decide which tools exist: `tools/list` shows only what the token may call, and a hidden tool
that is called anyway answers `Scope denied: tool 'x' requires <scope>`. There are 17 scopes and 83 tools in 3.13.1
(a read-only token lists 46).

## 2. Setup

### 2.1 Wealthfolio

| Variable (Wealthfolio) | Value | Why |
|---|---|---|
| `WF_MCP_ENABLED` | `true` | the endpoint does not exist without it |
| `WF_MCP_AUDIT_ENABLED` | `true` | every tool call is logged (tool, arguments summary, outcome, token fingerprint): `GET /api/v1/agent-access/audit` |
| `WF_MCP_ALLOWED_HOSTS` | `wealthfolio:8088,wealthfolio.example.org` | the `Host` values the server accepts; any other gets `403 Forbidden: Host header is not allowed`. List the name the client uses |
| `WF_AUTH_PASSWORD_HASH` | set | the server **refuses to start** with MCP on, a non-loopback address and no authentication (tokens are minted through the password-protected API) |

### 2.2 The token (`scripts/mcp_token.py`)

Tokens are made with Wealthfolio's session API; the helper does it without printing anything secret and writes the
token to a file with mode 0600:

```
WF_URL=http://wealthfolio:8088 WF_PASSWORD_FILE=~/.wf-password \
python3 integrations/wealthfolio/scripts/mcp_token.py create --preset read --name eri-finance-read \
        --out /path/to/secrets/wf_mcp_read
```

`WF_PASSWORD_FILE` is read from a file (`WF_PASSWORD` works too, not recommended). The other commands are `presets`,
`list`, `scopes <id|name> --preset ...`, `revoke <id|name>`, `status` and `audit`. A server error (for example
`AGENT_SCOPE_DEPENDENCY`) is shown as it is; the helper never prints the token, the password or a header.

| Use case | Preset | Scopes | What the agent can do |
|---|---|---|---|
| **Read-only** (default) | `read` | `accounts:read holdings:read performance:read activities:read financial-planning:read health:read classification:read spending:read` | read everything, and run every `prepare_*` preview (they change nothing). 46 tools |
| **Advisor** | `advisor` | read + `activities:draft classification:suggest` | also drafts activities (`record_activity`, previews of edits, deletions and imports) and proposes classifications. No commit tool exists. 52 tools |
| **Bookkeeper** | `bookkeeper` | advisor + `activities:write classification:write market-data:write spending:write budget:write` | also commits: activities, prices and price sources, categories, rules, spending splits and events, budgets. Each commit asks for approval on the phone. 77 tools |
| Full | `full` | bookkeeper + `accounts:write holdings:write` | also creates accounts, holdings snapshots and alternative assets (83 tools). Not for an agent |

A write scope needs its matching `read`/`draft`/`suggest` scope (the server answers `AGENT_SCOPE_DEPENDENCY`).
Give the **narrowest** preset the use case needs: the token is the only thing that stops a tool from existing, and a
token that only reads cannot be talked into a write. Revoke with `mcp_token.py revoke`; a token can also carry an
expiry (`--expires-days`). Rotate by creating the new token, updating the connector, then revoking the old one.

### 2.3 brain-assist

1. Network: brain-assist must reach Wealthfolio by name (the shared `eri-bus` network in the reference install).
   `MCP_ALLOWED_HOSTS` (or `MCP_ALLOWED_NETWORKS`) must list it: the SSRF guard refuses private addresses otherwise.
   `MCP_SECRET_KEY(_FILE)` must be set (the token is stored encrypted, write-only). `OPS_APPROVER_TOKENS` must be set
   or write tools are not offered at all.
2. Add the connector: the Agent Studio template **Wealthfolio (native MCP)** (base URL + token), or, from the command
   line, `register.py` with `WF_MCP_URL=http://wealthfolio:8088` and `WF_MCP_TOKEN_FILE=/path/wf_mcp_read` (it registers
   the tool server `wealthfolio`, **agent-only** (`offer_to_eri` off), nothing trusted, and tests it).
   **No token pasted in a chat or a form:** put the file `mcp_token.py` wrote in `MCP_SECRET_FILES_DIR/<your user id>/`
   (the folder of the person who owns the connector, mounted read-only into brain-assist) and give the template's
   *Token file* field its name (`wf_mcp_read`); the token is read from the file at every call, so a rotated token
   needs no change in ERI, and the API never shows it (SPEC §891.4).
3. It is **per person, never shared**: one token is one Wealthfolio user's portfolio, so each person adds their own
   connector. Do not create it under a shared account unless that is meant (the template is not `per_person`).
   Per-tool choices: *Agent Studio → ERI Finance → Tool permissions* lists all 83 tools with `Allow` / `Ask` / `Deny`
   (SPEC §891); a `commit_*` tool is a confirm step and stays behind the card.
4. The packaged preset «ERI Finance» (2.2.0) allows 15 native **read** tools next to `oapi__finance__*`. Without the
   connector those names match nothing and the agent behaves as before. Writes are NOT offered natively yet (phase 2).
   **Raise `MCP_MAX_TOOLS`** (default 40, one cap for ALL tool servers, ordered by server slug): the Finance agent then
   offers 47 + 15 tools, and `finance` sorts before `wealthfolio`, so at 40 the native tools are cut first. 100 is
   enough. Both are tool-server schemas in every prompt of that agent.
5. Check it any time (read-only, never calls a tool):
   `WF_MCP_URL=http://wealthfolio:8088/mcp WF_MCP_TOKEN_FILE=... python3 integrations/wealthfolio/scripts/mcp_conformance.py --expect read`.
   It fails when a listed tool's `readOnlyHint`/`destructiveHint` differs from the catalogue (ERI's approval policy
   trusts those annotations) or when the token is stronger than `--expect`, and warns about tools it does not know
   (a Wealthfolio update): review them, then add them to `mcp/catalog.json`.

### 2.4 How ERI treats the tools

- `readOnlyHint: true` tools run at once: all reads, and every `prepare_*` / `record_*` preview. The 16 previews
  observed on the throwaway stored nothing (including `create_categorization_rule`, which only returns a draft rule and
  leaves `list_categorization_rules` at 0); the other 8 are trusted on their annotation and on the token scope only.
- Every `commit_*`, `link_transfer_activities`, `unlink_transfer_activities`, `refresh_market_data` and
  `rerun_categorization_rules` is a write: the call becomes an **approval card on the phone** with the arguments
  frozen; only the person's app token approves; nothing is `trusted` by default. The server's own annotations are
  pinned (SPEC §19.3): a write that later claims `readOnlyHint` stays a write until the owner re-approves it.
- Results are fenced as untrusted data, truncated, and labelled with the server and tool.

## 3. What was learned (verified)

- **Commit tools are stateless**: `commit_*` takes the same arguments as its `prepare_*` (the whole draft, not a draft
  id) and does not require a prepare first. The approval card is therefore the only gate; the preview is for the
  human and the model, not enforcement. `record_activity` returns a draft (resolving the asset against the providers,
  a network call) and `commit_activity_draft(s)` stores it.
- `commit_activity_draft` refuses a duplicate (`Duplicate activity detected ... (id: ...)`); `prepare_activity_import`
  reports `isDuplicate`/`duplicateOfId`, and `commit_activity_import` skips duplicates unless `forceImport`.
- Edits are `prepare_activity_updates`/`commit_activity_updates` with `activityId` and only the changed fields;
  `void: true` voids a posted activity (status `VOID`, stays stored, no longer counts) and `void: false` posts it
  again; `approve` posts a draft. Deletion is a separate pair. These edit **any** row, including broker-synced ones:
  ERI's guard "never edit a row ERI did not write" is not in the native tools.
- Argument names differ between tools: `record_activity` uses `activityDate`/`account`, the import pair uses `date`/
  `accountId`, the update pair `activityId`/`date`; `prepare_alternative_asset.kind` is an upper-case enum
  (`PROPERTY`, `VEHICLE`, `LIABILITY`...); classification assignments use `weightBasisPoints`; snapshot positions have
  no `currency`. A model must read the schema it is given: the tools report the accepted field list in the error.
- `commit_quote_import` reports `conflict` (and saves nothing) when a provider quote exists for that day unless the row
  sets `overwrite`. `refresh_market_data` queues a job (`status: "queued"`); `replace` refetches now.
- `prepare_asset_update` can bind an asset to a custom provider (`preferredProvider: "CUSTOM:<code>"`), but custom
  providers are created in the app, not through MCP.
- Not in MCP, so REST only: `convert-to-transfer` (turn a bank outflow into an internal transfer and create the other
  leg: ERI's securities-purchase flow, SPEC §877), custom-provider management, settings, backups.
- The spending tools need Wealthfolio's Spending feature (CASH accounts and spending settings); on an empty instance
  `get_spending_context` says `no_accounts`.
- The audit log works (`GET /api/v1/agent-access/audit`): tool, argument summary, outcome, scopes, token fingerprint.
- Token API: `POST /api/v1/agent-access/tokens {name, scopes, expiresAt?}` returns the token once; `PATCH
  /tokens/{id} {scopes}` narrows it; `DELETE /tokens/{id}` revokes it (204).

## 4. Catalogue (83 tools, Wealthfolio 3.13.1)

"Kind": `read`; `preview` (declares `readOnlyHint`, changes nothing, runs without a card); `write` (needs the card).
"Scope" is the scope the tool needs (a commit also needs the preview scope of its family).

| Tool | Scope | Kind | Approval | Replaces / overlaps | What it lacks | Observed |
|---|---|---|---|---|---|---|
| `get_holdings` | holdings:read | read | no | `posizioni` | no concentration column or tax wrapper; treemap/table modes; gain/loss in base currency incl. FX | read, real+throwaway |
| `get_accounts` | accounts:read | read | no | `conti` | no tax wrapper, no scope by person (one token = one Wealthfolio user) | read, real+throwaway |
| `get_cash_balances` | accounts:read | read | no | `conti`, `controlla_cassa` | - | called |
| `search_activities` | activities:read | read | no | `cerca_operazioni` | no ERI-ownership marker; read-only | read, real+throwaway |
| `get_goals` | financial-planning:read | read | no | `obiettivi` | - | read, real+throwaway |
| `get_valuation_history` | holdings:read | read | no | `storico_patrimonio` | - | listed |
| `get_income` | holdings:read | read | no | `redditi_da_investimenti` | no per-security/per-account breakdown by year in our shape | listed |
| `get_asset_allocation` | holdings:read | read | no | `allocazione` | taxonomies only (asset class, region, sector, custom): no tax-wrapper or currency dimension | listed |
| `get_performance` | performance:read | read | no | `rendimento` | TWR by period only: no MWR/IRR and no per-account data-quality note | listed |
| `get_health_status` | health:read | read | no | - | - | read, real+throwaway |
| `list_categorization_context` | spending:read | read | no | - | - | listed |
| `list_asset_taxonomies` | classification:read | read | no | - | - | called |
| `get_asset_taxonomy_assignments` | classification:read | read | no | - | - | listed |
| `get_portfolios` | accounts:read | read | no | - | - | listed |
| `get_net_worth` | holdings:read | read | no | `patrimonio`, `storico_patrimonio` | no staleness flags on prices, no tax-wrapper split; liabilities and missing-FX status included | read, real+throwaway |
| `get_contribution_limits` | financial-planning:read | read | no | - | - | read, real+throwaway |
| `record_activity` | activities:draft | preview | no | `registra_operazione` | no BOND percentage-of-nominal arithmetic, no ISIN to ticker fallbacks (Frankfurt), no price-source binding to custom providers, no backup before write, no convert-to-transfer of the bank outflow | stored nothing |
| `record_activities` | activities:draft | preview | no | `registra_operazione` | - | stored nothing |
| `propose_transaction_categories` | spending:read | preview | no | - | - | stored nothing |
| `create_categorization_rule` | spending:read | preview | no | - | - | stored nothing |
| `prepare_asset_classification` | classification:suggest | preview | no | - | - | stored nothing |
| `commit_activity_draft` | activities:write | write (destructive) | card on the phone | `registra_operazione` | stateless (takes the whole draft again), duplicate check built in, but no ERI backup file and no rule 'refuse rows ERI did not write' | commit ran |
| `commit_activity_drafts` | activities:write | write (destructive) | card on the phone | `registra_operazione` | - | commit ran |
| `commit_asset_classification_draft` | classification:write | write (destructive) | card on the phone | - | - | schema only |
| `commit_categorization_rule` | spending:write | write | card on the phone | - | - | schema only |
| `commit_transaction_categories` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `list_categorization_rules` | spending:read | read | no | - | - | called |
| `rerun_categorization_rules` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `preview_categorization_rules` | spending:read | preview | no | - | - | stored nothing |
| `prepare_categorization_rule_change` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_categorization_rule_change` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `list_categorization_presets` | spending:read | read | no | - | - | called |
| `prepare_categorization_preset` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_categorization_preset` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `get_spending_context` | spending:read | read | no | - | - | called |
| `search_spending_transactions` | spending:read | read | no | `cerca_movimenti` | - | listed |
| `get_budget` | spending:read | read | no | - | - | called |
| `list_spending_events` | spending:read | read | no | - | - | called |
| `get_spending_report` | spending:read | read | no | `flussi_mensili`, `spese_per_categoria` | needs the Spending feature (CASH accounts, spending settings); our bank-feed analytics read the raw bank transactions | listed |
| `get_spending_insight` | spending:read | read | no | `spese_anomale` | - | listed |
| `get_event_spending_summaries` | spending:read | read | no | - | - | listed |
| `prepare_spending_splits` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_spending_splits` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_spending_allocation_clear` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_spending_allocation_clear` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_budget_change` | spending:read | preview | no | - | - | stored nothing |
| `commit_budget_change` | budget:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_spending_event` | spending:read | preview | no | - | - | stored nothing |
| `commit_spending_event` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_spending_event_tag` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_spending_event_tag` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_spending_import_metadata` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `get_import_mapping` | activities:read | read | no | - | - | listed |
| `prepare_activity_import` | activities:draft | preview | no | `registra_operazione` | - | stored nothing |
| `commit_activity_import` | activities:write | write (destructive) | card on the phone | `registra_operazione` | - | commit ran |
| `find_transfer_matches` | activities:read | read | no | `cerca_trasferimenti_mancanti` | cash legs only: securities TRANSFER_IN against a bank outflow (our purchase flow) is not matched | listed |
| `link_transfer_activities` | activities:write | write (destructive) | card on the phone | `riclassifica_trasferimento` | links two existing legs; cannot convert one outflow into a transfer and create the other leg (POST /activities/convert-to-transfer is REST only) | schema only |
| `unlink_transfer_activities` | activities:write | write (destructive) | card on the phone | `riclassifica_trasferimento` | - | schema only |
| `prepare_quote_import` | market-data:write | preview | no | `aggiorna_prezzo_manuale` | no percent-of-nominal handling for bonds; one price per asset and day | stored nothing |
| `commit_quote_import` | market-data:write | write (destructive) | card on the phone | `aggiorna_prezzo_manuale` | - | schema only |
| `prepare_activity_updates` | activities:draft | preview | no | `modifica_operazione` | edits any row (incl. broker-synced); our guard refuses rows ERI did not write; has void/approve which ours lacks | stored nothing |
| `commit_activity_updates` | activities:write | write (destructive) | card on the phone | `modifica_operazione` | - | commit ran |
| `prepare_activity_deletions` | activities:draft | preview | no | `elimina_operazione` | deletes any row; our guard refuses rows ERI did not write | stored nothing |
| `commit_activity_deletions` | activities:write | write (destructive) | card on the phone | `elimina_operazione` | - | schema only |
| `list_transaction_categories` | spending:read | read | no | - | - | called |
| `prepare_transaction_category` | spending:read | preview | no | - | - | stored nothing |
| `commit_transaction_category` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `prepare_transaction_category_change` | spending:read | preview | no | - | - | rejected by schema, not observed |
| `commit_transaction_category_change` | spending:write | write (destructive) | card on the phone | - | - | schema only |
| `get_asset` | holdings:read | read | no | - | - | called |
| `get_quote_history` | holdings:read | read | no | - | - | called |
| `get_market_data_providers` | holdings:read | read | no | - | - | read, real+throwaway |
| `refresh_market_data` | market-data:write | write (destructive) | card on the phone | - | - | commit ran |
| `prepare_asset_update` | market-data:write | preview | no | `imposta_fonte_prezzo` | binds an existing custom provider (CUSTOM:<code>); creating the provider itself (Boerse Frankfurt ISIN pages) is not in MCP | stored nothing |
| `commit_asset_update` | market-data:write | write (destructive) | card on the phone | `imposta_fonte_prezzo` | - | schema only |
| `prepare_account_change` | accounts:write | preview | no | - | - | stored nothing |
| `commit_account_change` | accounts:write | write (destructive) | card on the phone | - | - | commit ran |
| `get_holdings_snapshots` | holdings:read | read | no | - | - | called |
| `prepare_holdings_snapshot` | holdings:write | preview | no | - | - | rejected by schema, not observed |
| `commit_holdings_snapshot` | holdings:write | write (destructive) | card on the phone | - | - | schema only |
| `get_exchange_rates` | holdings:read | read | no | `fx_rate` | stored Wealthfolio rates only; ECB reference rates and history are ours (fx_rate) | listed |
| `prepare_alternative_asset` | holdings:write | preview | no | - | - | stored nothing |
| `commit_alternative_asset` | holdings:write | write | card on the phone | - | - | commit ran |

## 5. Decision table: the 47 finance-agent operations

`keep` = our tool stays as it is. `replace` = the native tool is the primary and the preset says so when the connector
exists (our operation stays available as the fallback until phase 2 removes it). `wrap` = the native tool does the
generic part and ours adds what it lacks. Phase: 0 nothing changes, 1 the native read is the default in the preset 2.2.0, 2 later.

| Operation | Decision | Native tools | Why | Phase |
|---|---|---|---|---|
| `patrimonio` | **wrap** | `get_net_worth` | native for the totals (assets, liabilities, missing-FX status); ours for the tax-wrapper split and the stale-price flag (native has get_health_status for staleness) | 1 |
| `storico_patrimonio` | **replace** | `get_valuation_history`, `get_net_worth` | daily valuations with net contributions; the month/quarter roll-up is a few lines of python in the model turn | 1 |
| `conti` | **wrap** | `get_accounts`, `get_cash_balances` | native for accounts and per-currency cash; ours for the tax-wrapper label and the date of the data | 1 |
| `posizioni` | **wrap** | `get_holdings` | native for holdings, cost and gain/loss incl. FX; ours adds the concentration and weight columns | 1 |
| `allocazione` | **wrap** | `get_asset_allocation` | native covers taxonomies (class, region, sector); the tax-wrapper and currency dimensions stay ours | 1 |
| `rendimento` | **wrap** | `get_performance` | native TWR by period; ours adds MWR/IRR and the data-quality note per account | 1 |
| `redditi_da_investimenti` | **wrap** | `get_income` | native income summary by period; ours adds the per-security and per-account breakdown by year | 1 |
| `costi_e_commissioni` | **keep** | `search_activities` | fees and taxes per year/account plus the TER-to-check list: derived analytics, no native equivalent | 0 |
| `obiettivi` | **replace** | `get_goals` | same data, native | 1 |
| `cerca_operazioni` | **replace** | `search_activities` | native adds needsReview and the running cash balance | 1 |
| `registra_operazione` | **wrap** | `record_activity`, `commit_activity_draft`, `prepare_activity_import`, `commit_activity_import` | native for plain cash/equity rows; ours keeps BOND percent-of-nominal arithmetic, ISIN/Frankfurt fallbacks, price-source binding, the backup file and the convert-to-transfer purchase flow | 2 |
| `cerca_uscita_collegata` | **keep** | - | finds the bank outflow of a purchase paid from another account (amount tolerance, date window, operator patterns): no native tool | 0 |
| `modifica_operazione` | **wrap** | `prepare_activity_updates`, `commit_activity_updates` | native does the edit (and void/approve); ours keeps the guard that refuses rows ERI did not write and the backup | 2 |
| `elimina_operazione` | **wrap** | `prepare_activity_deletions`, `commit_activity_deletions` | native does the delete; ours keeps the ERI-ownership guard and the backup | 2 |
| `riclassifica_trasferimento` | **wrap** | `link_transfer_activities`, `unlink_transfer_activities` | native links two existing legs; ours converts one outflow into a transfer and creates the other leg (REST convert-to-transfer, not in MCP) | 2 |
| `cerca_trasferimenti_mancanti` | **wrap** | `find_transfer_matches` | native matches cash legs; ours also matches securities TRANSFER_IN against bank outflows | 2 |
| `controlla_cassa` | **keep** | `get_cash_balances`, `search_activities` | negative-cash diagnosis with the causing activities; native gives the inputs (cash and running balance), the diagnosis stays ours | 0 |
| `aggiorna_prezzo_manuale` | **wrap** | `prepare_quote_import`, `commit_quote_import` | native saves a manual quote; ours converts percent-of-nominal for bonds and refuses where a source is bound | 2 |
| `imposta_fonte_prezzo` | **wrap** | `prepare_asset_update`, `commit_asset_update`, `refresh_market_data`, `get_market_data_providers` | native binds an existing provider (CUSTOM:<code>) and refreshes; ours picks the provider/symbol for a bond ISIN and installs the providers | 2 |
| `conti_bancari` | **keep** | - | bank accounts of the raw feed, scoped per person: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `flussi_mensili` | **keep** | `get_spending_report` | monthly cash flow from the bank feed: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `spese_per_categoria` | **keep** | `get_spending_report` | spending by the owner's own categories: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `top_esercenti` | **keep** | - | top merchants: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `abbonamenti_ricorrenti` | **keep** | - | recurring-payment detection: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `spese_anomale` | **keep** | - | anomaly detection: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `cerca_movimenti` | **keep** | - | search of the raw bank transactions: reads the bank feed directly, not Wealthfolio's Spending view (which needs CASH accounts and its own settings) | 0 |
| `simula_pac` | **keep** | - | scenario engine with explicit assumptions: no native equivalent | 0 |
| `simula_fire` | **keep** | - | scenario engine with explicit assumptions: no native equivalent | 0 |
| `simula_ribilanciamento` | **keep** | - | scenario engine with explicit assumptions: no native equivalent | 0 |
| `fondo_emergenza` | **keep** | - | scenario engine with explicit assumptions: no native equivalent | 0 |
| `monte_carlo_goal` | **keep** | - | scenario engine with explicit assumptions: no native equivalent | 0 |
| `quote` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `price_history` | **keep** | `get_quote_history` | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `instrument_profile` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `search_instrument` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `compare_instruments` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `fx_rate` | **keep** | `get_exchange_rates` | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `rates_snapshot` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `macro_series` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `tax_wrapper_info` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `recent_filings` | **keep** | - | market-data layer (Yahoo, justETF, ECB, FRED, EDGAR, static tax notes): not Wealthfolio's stored quotes | 0 |
| `risk_metrics` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |
| `portfolio_stress` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |
| `benchmark_comparison` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |
| `dividend_calendar` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |
| `earnings_calendar` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |
| `news_for_holdings` | **keep** | `get_holdings` | portfolio-against-market analytics built on the holdings and live market data | 0 |

Summary: 3 replace, 13 wrap, 31 keep. Our code stays where it adds value: bank-feed cash-flow analytics, the market-data
layer, scenarios, price-source binding for bonds through custom providers, the convert-to-transfer purchase flow, ISIN
and Frankfurt fallbacks, link rules, and the ERI-ownership guard on edits and deletions.

## 6. Phase 2 (not done)

1. A **bookkeeper** token for the cases below, in its own secret file, never the read token.
2. `registra_operazione`, `modifica_operazione`, `elimina_operazione`, `aggiorna_prezzo_manuale`,
   `imposta_fonte_prezzo`: keep the tool names the preset and the approval cards use, but let `finance-agent` call
   the native `prepare_*`/`commit_*` inside (it already holds the secret as `/run/secrets/finance/wf_mcp_read`
   for the read side) and keep its extras around the call (bond arithmetic, backups, ownership guard).
3. Offer the generic native writes the owner wants directly (categories, budgets, classification, accounts) behind
   the approval card, with an agent allowlist, once the token preset is chosen.
4. Prune the `oapi__finance__` reads marked `replace` from the preset once the native ones have run in production.

## 7. Risks

- **Annotations are the server's claim.** The scope of the token is the real barrier; ERI pins the annotations, and
  `mcp_conformance.py` fails when they drift. Run it after every Wealthfolio update.
- **Commit without prepare.** Any model with a bookkeeper token could call a commit directly: the phone card is the
  only gate, so never mark a `commit_*` tool `trusted`.
- **Native edits and deletions touch any row**, including broker-synced ones; keep them out of the allowlist until
  phase 2 wraps them.
- **Prompt cost.** 15 native read schemas sit next to the 47 finance tools until phase 2 prunes the duplicates
  (each tool is roughly 60-300 tokens in every prompt of that agent).
- **A new Wealthfolio version** may add or rename tools: the conformance script reports them.
- **One token = one portfolio.** A token on a shared account gives everyone in it that portfolio.
