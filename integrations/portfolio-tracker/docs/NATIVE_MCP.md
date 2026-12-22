# Wealthfolio's native MCP server in ERI Finance

SPEC §878 (reads) and §879 (writes). Wealthfolio 3.13 ships its own MCP server. ERI Finance uses it as the **primary,
generic backend** for Wealthfolio data, reads and writes, and keeps its own tools (`finance-agent`) only where they add
something the native interface lacks. This page is the setup guide, the verified tool catalogue and the decision table. The machine-readable
versions are `mcp/catalog.json` and `mcp/decisions.json` (the tests read them); the general pattern is in
[`docs/dev/integration-contract.md`](../../../docs/dev/integration-contract.md).

Verified on 2026-12-11 against Wealthfolio **3.13.1**: the tool list of the real instance with a read-only token
(`tools/list`, plus the shape of a few read calls, keys and counts only, also from inside the `finance-agent` container), and
the whole write side on throwaway instances with an empty data directory (deleted afterwards): all 83 tools listed with a
full-scope token and per scope; **all 26 write tools run to success or to their documented refusal, and all 24 previews called
and shown to store nothing** (state compared before and after). The catalogue's *Observed* column records, for each tool, the
argument shape, what came back and the side effect. Nothing was written to the real instance.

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
python3 integrations/portfolio-tracker/scripts/mcp_token.py create --preset read --name eri-finance-read \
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
| Full | `full` | bookkeeper + `accounts:write holdings:write` | also creates accounts, holdings snapshots and alternative assets (83 tools). What the packaged ERI Finance preset (2.3.0) needs for its account, snapshot and alternative-asset tools: the preset's allowlist (54 of the 83 tools) and the phone card of every commit are the barriers, not the token alone |

A write scope needs its matching `read`/`draft`/`suggest` scope (the server answers `AGENT_SCOPE_DEPENDENCY`).
Give the **narrowest** preset the use case needs: the token is the only thing that stops a tool from existing, and a
token that only reads cannot be talked into a write. Two tokens are normal: `wf_mcp_read` (read) and `wf_mcp_write`
(bookkeeper or full) in two secret files; the connector in brain-assist and `finance-agent` each take the one they need. Revoke with `mcp_token.py revoke`; a token can also carry an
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
4. The packaged preset «ERI Finance» (2.3.0) allows 54 native tools next to 40 `oapi__finance__` names (44 operations; three
   globs, `simula_*`, `*_calendar`, `spese_*`, stand for seven read-only ones, because an agent's `tools` list is capped at 200
   names): 19 reads and 17 previews that run at once, and 18 writes (each a phone card, arguments frozen). Without the
   connector those names match nothing. **Raise `MCP_MAX_TOOLS`** (default 40, one cap for ALL tool servers, ordered by server slug) to 100: the
   Finance agent then offers 44 + 54 = 98 tools, and `finance` sorts before `wealthfolio`, so at 40 the native tools are cut
   first. **The cap is `MCP_MAX_TOOLS >= 98 + (MCP tools of the servers offered to ERI)` unless `AGENT_TOOLS_MODE=scoped`** (the reference
   install): then only the agent's listed tools count and 98 is the whole figure; in `legacy` mode the tools of every `offer_to_eri` server are in the block
   and count too, and the first ones cut are the native writes. Watch the log for `only the first N offered (MCP_MAX_TOOLS)`. Both are tool-server schemas in every prompt of that agent. Writes are NOT offered unless `OPS_APPROVER_TOKENS` is set.
   An install **without** the native connector registers the agent with `register.py` (no `WF_MCP_URL`): it drops the native
   names and puts back the three `oapi__finance__` reads the preset prunes (`storico_patrimonio`, `obiettivi`,
   `cerca_operazioni`), so it behaves as before. The Agent Studio template path does not do that: use the script there.
   The preset ships every `commit_*` tool as **Ask** (the default); an owner may free the reversible ones per agent under *Tool permissions* (§891), never the preset.
5. Check it any time (read-only, never calls a tool):
   `WF_MCP_URL=http://wealthfolio:8088/mcp WF_MCP_TOKEN_FILE=... python3 integrations/portfolio-tracker/scripts/mcp_conformance.py --expect read`.
   It fails when a listed tool's `readOnlyHint`/`destructiveHint` differs from the catalogue (ERI's approval policy
   trusts those annotations) or when the token is stronger than `--expect`, and warns about tools it does not know
   (a Wealthfolio update): review them, then add them to `mcp/catalog.json`.

### 2.4 How ERI treats the tools

- `readOnlyHint: true` tools run at once: all reads, and every `prepare_*` / `record_*` preview. All 24 previews were
  observed on the throwaway to store nothing (including `create_categorization_rule`, which only returns a draft rule and
  leaves `list_categorization_rules` at 0, and the eight whose success path was first seen on 2026-12-11).
- Every `commit_*`, `link_transfer_activities`, `unlink_transfer_activities`, `refresh_market_data` and
  `rerun_categorization_rules` is a write: the call becomes an **approval card on the phone** with the arguments
  frozen; only the person's app token approves; nothing is `trusted` by default. The server's own annotations are
  pinned (SPEC §19.3): a write that later claims `readOnlyHint` stays a write until the owner re-approves it.
- Results are fenced as untrusted data, truncated, and labelled with the server and tool.

### 2.5 finance-agent (writes inside our own tools)

`finance-agent` calls the native `prepare_*` then `commit_*` from inside its own approval-carded operations (`registra_operazione`,
`modifica_operazione`, `elimina_operazione`, `riclassifica_trasferimento` (undo), `aggiorna_prezzo_manuale`,
`imposta_fonte_prezzo`), so the arithmetic, previews, guards and backups stay ours. It is off until the token file exists:

| Variable (finance-agent) | Value | Why |
|---|---|---|
| `FINANCE_WF_MCP_TOKEN_FILE` | `/run/secrets/finance/wf_mcp_write` | a 0600 file readable by the container user (`65534`); a token with at least `activities:draft activities:write market-data:write activities:read`. Unset: REST, exactly as before |
| `FINANCE_WF_MCP_URL` | optional, e.g. `http://wealthfolio:8088` | the address of the Wealthfolio the token belongs to, **the same one the person's Wealthfolio connector uses** (with or without `/mcp`; it is the MCP endpoint when given). Default: `WEALTHFOLIO_URL`, which is what the reference install sets. **A token is one person's portfolio: it is used only for a caller whose connector URL is this one**; every other caller (another person's Wealthfolio) stays on REST. Setting it to a different host than the connector's turns native OFF for everyone |

`GET /health` shows `wf_mcp`: `off` (variable unset), `on`, or `unreadable` (set, but the file is missing, unreadable or empty:
a warning is logged without the path or the value, and REST is used). If the server refuses the token or its scopes
(`Scope denied`), that request drops to REST **before anything was written**; a refusal after a write started is never retried.
Always REST, because the MCP server has no such tool: the database backup before an edit, convert-to-transfer, custom
providers, reading activities and assets, and the deletion of a same-day quote of another source.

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

### Added on 2026-12-11 (all 26 writes and 24 previews observed)

- **A refusal comes in three shapes, and only one is `isError`.** `isError: true` (a stale review, an unknown category, a
  scope); `committed: false` with `errors` (`commit_asset_update` when the provider returns no quote, `commit_quote_import`
  on a conflict); a non-empty `errors: [...]` or a `duplicate_skipped` row (`commit_activity_deletions`, `link/unlink`,
  `commit_activity_updates`, `commit_activity_import`). A caller must read the payload: `finance-agent` does, for each.
- **`prepare_*` hands over the commit's arguments**: for the review/commit pairs (rules, categories, budgets, events and tags,
  splits, allocation clear) the preview returns a `change` object that goes to the commit **unchanged** (`expected` is the
  frozen state; a stale one is rejected: prepare again). For the others (`account_change`, `quote_import`, `asset_update`,
  `holdings_snapshot`, `activity_*`, `alternative_asset`) the commit takes the same arguments as the preview.
- **`commit_asset_update` asks the provider first** (`prepare_asset_update` shows it as `providerCheck.price`): with no quote
  it saves NOTHING. REST bound the provider anyway and the caller found out after the sync, so with the native path
  `imposta_fonte_prezzo` answers "no quote from the provider, nothing saved" instead. The price of a bound custom provider
  arrives within seconds by itself (no explicit sync is needed; ours queues `refresh_market_data` and waits briefly).
- **The import preview behaves like REST's check**: an ISIN that no provider knows is valid only with an `exchangeMic` (rung 2) or an
  `instrumentType`/`quoteMode` (rung 3), identically on both backends, so our ladder is unchanged. Errors are a list of
  `field: message` strings, `isDuplicate` has no id, the new activity id is in `financialRows[].activityId`.
- **Edits use `date` and `notes`** (REST: `activityDate`, `comment`); `search_activities` returns `notes`; `splitReview`
  from the preview goes to the commit.
- **Deleting one leg of a linked transfer needs both ids**; linking is idempotent; unlinking a pair that is not linked is an
  `errors` entry. A holdings snapshot replaces the WHOLE day (omitted `averageCost` becomes 0, `cash: []` removes the cash).
  `refresh_market_data` requires `mode` (`latest|recent|history|replace`); `replace` refuses a MANUAL asset.
- **Spending tools work only for accounts opted in to Spending** (`PUT /spending/settings`): `rerun_categorization_rules` ran
  over 0 accounts until one was.

## 4. Catalogue (83 tools, Wealthfolio 3.13.1)

"Kind": `read`; `preview` (declares `readOnlyHint`, changes nothing, runs without a card); `write` (needs the card).
"Scope" is the scope the tool needs (a commit also needs the preview scope of its family). "Preset": in the packaged
ERI Finance allowlist (54). "Observed": what was seen on the throwaway (or the real read-only instance); `ran` = the commit
succeeded; argument shapes are the ones the Observed text names.

| Tool | Scope | Kind | Approval | Preset | Replaces / overlaps | What it lacks | Observed |
|---|---|---|---|---|---|---|---|
| `get_holdings` | holdings:read | read | no | yes | `posizioni` | no concentration column or tax wrapper; treemap/table modes; gain/loss in base currency incl. FX | read, real (shape only) |
| `get_accounts` | accounts:read | read | no | yes | `conti` | no tax wrapper, no scope by person (one token = one Wealthfolio user) | read, real+throwaway |
| `get_cash_balances` | accounts:read | read | no | - | `conti`, `controlla_cassa` | - | called |
| `search_activities` | activities:read | read | no | yes | `cerca_operazioni` | no ERI-ownership marker; read-only | read, real+throwaway |
| `get_goals` | financial-planning:read | read | no | yes | `obiettivi` | - | read, real (shape only) |
| `get_valuation_history` | holdings:read | read | no | yes | `storico_patrimonio` | - | listed |
| `get_income` | holdings:read | read | no | yes | `redditi_da_investimenti` | no per-security/per-account breakdown by year in our shape | listed |
| `get_asset_allocation` | holdings:read | read | no | yes | `allocazione` | taxonomies only (asset class, region, sector, custom): no tax-wrapper or currency dimension | listed |
| `get_performance` | performance:read | read | no | yes | `rendimento` | TWR by period only: no MWR/IRR and no per-account data-quality note | listed |
| `get_health_status` | health:read | read | no | yes | - | - | read, real+throwaway |
| `list_categorization_context` | spending:read | read | no | - | - | - | listed |
| `list_asset_taxonomies` | classification:read | read | no | yes | - | - | called |
| `get_asset_taxonomy_assignments` | classification:read | read | no | - | - | - | listed |
| `get_portfolios` | accounts:read | read | no | - | - | - | listed |
| `get_net_worth` | holdings:read | read | no | yes | `patrimonio`, `storico_patrimonio` | no staleness flags on prices, no tax-wrapper split; liabilities and missing-FX status included | read, real+throwaway |
| `get_contribution_limits` | financial-planning:read | read | no | yes | - | - | read, real (shape only) |
| `record_activity` | activities:draft | preview | no | - | `registra_operazione` | no BOND percentage-of-nominal arithmetic, no ISIN to ticker fallbacks (Frankfurt), no price-source binding to custom providers, no backup before write, no convert-to-transfer of the bank outflow | stored nothing |
| `record_activities` | activities:draft | preview | no | - | `registra_operazione` | - | stored nothing |
| `propose_transaction_categories` | spending:read | preview | no | yes | - | - | stored nothing |
| `create_categorization_rule` | spending:read | preview | no | yes | - | - | stored nothing |
| `prepare_asset_classification` | classification:suggest | preview | no | yes | - | - | stored nothing |
| `commit_activity_draft` | activities:write | write (destructive) | card on the phone | - | `registra_operazione` | stateless (takes the whole draft again), duplicate check built in, but no ERI backup file and no rule 'refuse rows ERI did not write' | ran (draft object from record_activity); duplicate refused |
| `commit_activity_drafts` | activities:write | write (destructive) | card on the phone | - | `registra_operazione` | - | ran (several drafts) |
| `commit_asset_classification_draft` | classification:write | write (destructive) | card on the phone | yes | - | - | ran: {assetId, taxonomyId, assignments:[{categoryId, weightBasisPoints}]} replaces ALL assignments of that taxonomy ([] clears; weights need not sum to 10000; source becomes ai) |
| `commit_categorization_rule` | spending:write | write | card on the phone | yes | - | - | ran: {rule} exactly as create_categorization_rule returned it -> {created} |
| `commit_transaction_categories` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: {assignments:[{activityId, taxonomyId, categoryId}]} atomic and idempotent (source manual); a category outside the taxonomy is isError |
| `list_categorization_rules` | spending:read | read | no | yes | - | - | called |
| `rerun_categorization_rules` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: {onlyUncategorized?} -> counts (eligible, changed, protectedSplits...); only over accounts opted in to Spending; preview_categorization_rules gives the same counts first, writes nothing |
| `preview_categorization_rules` | spending:read | preview | no | - | - | - | stored nothing |
| `prepare_categorization_rule_change` | spending:read | preview | no | yes | - | - | stored nothing (valid ruleId); {ruleId, changes:{pattern?, priority?...}\|null} -> {change{expected, proposed}, historicalApplication:'none'} |
| `commit_categorization_rule_change` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: arguments are prepare's `change` ({expected, proposed\|null}); proposed null deletes ({deleted:true}); a stale expected is isError 'Rule change rejected' |
| `list_categorization_presets` | spending:read | read | no | - | - | - | called |
| `prepare_categorization_preset` | spending:read | preview | no | - | - | - | stored nothing; {presetId, action} -> {change, presetVersion, bundledRuleCount, currentRules, policy} |
| `commit_categorization_preset` | spending:write | write (destructive) | card on the phone | - | - | - | ran: {presetId, action:'import'\|'remove'} -> {result{added, updated, skippedExisting, total}} (preset 'us' = 41 rules, no rerun of history) |
| `get_spending_context` | spending:read | read | no | - | - | - | called |
| `search_spending_transactions` | spending:read | read | no | yes | `cerca_movimenti` | - | listed |
| `get_budget` | spending:read | read | no | yes | - | - | called |
| `list_spending_events` | spending:read | read | no | yes | - | - | called |
| `get_spending_report` | spending:read | read | no | - | `flussi_mensili`, `spese_per_categoria` | needs the Spending feature (CASH accounts, spending settings); our bank-feed analytics read the raw bank transactions | listed |
| `get_spending_insight` | spending:read | read | no | - | `spese_anomale` | - | listed |
| `get_event_spending_summaries` | spending:read | read | no | - | - | - | listed |
| `prepare_spending_splits` | spending:read | preview | no | yes | - | - | stored nothing; the lines must sum to the transaction (valid, proposedTotal, remaining) -> {change, ...} |
| `commit_spending_splits` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: arguments are prepare's `change` ({expected{activity, assignments, splits}, splits[]}); replaces the allocations atomically; the same change again is rejected (stale); passing expected:null is 'Invalid split change' |
| `prepare_spending_allocation_clear` | spending:read | preview | no | - | - | - | stored nothing; {activityId, taxonomyId} -> {change, removedSplits, removedAssignments, retainedAssignments} |
| `commit_spending_allocation_clear` | spending:write | write (destructive) | card on the phone | - | - | - | ran: arguments are prepare's `change` ({expected, taxonomyId}) -> {draftStatus:'applied'}; a stale expected is rejected |
| `prepare_budget_change` | spending:read | preview | no | yes | - | - | stored nothing; {change:{operation:'set_target', target{periodKey, targetType, taxonomyId, categoryId, amount:'300'}}} or remove_target{id} -> {change, effects, reviewRequired, atomicity} |
| `commit_budget_change` | budget:write | write (destructive) | card on the phone | yes | - | - | ran: arguments are prepare's `change` ({expected, operation, periodKey, currency}); one operation per commit; stale expected = isError 'Budget change rejected'; returns the new budget state |
| `prepare_spending_event` | spending:read | preview | no | yes | - | - | stored nothing; {event} creates, {eventId, event} edits, {eventId, event:null} deletes -> {change, removedTagCount} |
| `commit_spending_event` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: arguments are prepare's `change` ({expected\|null, proposed\|null, expectedTagCount}); create (draft id kept), update, or delete (proposed null: removedTagCount) |
| `prepare_spending_event_tag` | spending:read | preview | no | yes | - | - | stored nothing; {activityId, eventId\|null} -> {change, transaction} |
| `commit_spending_event_tag` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: arguments are prepare's `change` ({activityId, eventId\|null, expectedEventId}); null untags -> {draftStatus:'applied'} |
| `prepare_spending_import_metadata` | spending:read | preview | no | - | - | - | stored nothing; {rows:[{activityId, taxonomyId, categoryKey, eventId\|eventName}]} -> categoryAssignments for commit_transaction_categories and eventChanges for commit_spending_event_tag; unknown event name = needs_review |
| `get_import_mapping` | activities:read | read | no | - | - | - | listed |
| `prepare_activity_import` | activities:draft | preview | no | yes | `registra_operazione` | - | stored nothing; errors are a list of 'field: message', isDuplicate (no id), resolved assetId/exchangeMic/instrumentType/quoteMode to merge into the commit; same answer as REST /activities/import/check for an ISIN with exchangeMic or instrumentType |
| `commit_activity_import` | activities:write | write (destructive) | card on the phone | yes | `registra_operazione` | - | ran: {activities:[row]} -> {financialRows:[{activityId, financialStatus:'imported'\|'duplicate_skipped'}], importRunId, summary}; a duplicate is skipped WITHOUT isError |
| `find_transfer_matches` | activities:read | read | no | - | `cerca_trasferimenti_mancanti` | cash legs only: securities TRANSFER_IN against a bank outflow (our purchase flow) is not matched | listed |
| `link_transfer_activities` | activities:write | write (destructive) | card on the phone | - | `riclassifica_trasferimento` | links two existing legs; cannot convert one outflow into a transfer and create the other leg (POST /activities/convert-to-transfer is REST only) | ran: {pairs:[{activityAId, activityBId}]} -> {linked:[{transferInId, transferOutId}], errors:[]}; repeating is idempotent; an unknown id is errors[] with NO isError |
| `unlink_transfer_activities` | activities:write | write (destructive) | card on the phone | - | `riclassifica_trasferimento` | - | ran: same pairs -> {unlinked, errors}; a pair that is not linked is errors:[{message:'Both activities must already be linked'}] |
| `prepare_quote_import` | market-data:write | preview | no | yes | `aggiorna_prezzo_manuale` | no percent-of-nominal handling for bonds; one price per asset and day | stored nothing |
| `commit_quote_import` | market-data:write | write (destructive) | card on the phone | yes | `aggiorna_prezzo_manuale` | - | ran: {quotes:[{assetId, date, price, currency, overwrite?}]}; committed:false (no isError) with outcome conflict when a MANUAL quote of that day has another price unless overwrite; the same price is skip (saved 0) |
| `prepare_activity_updates` | activities:draft | preview | no | yes | `modifica_operazione` | edits any row (incl. broker-synced); our guard refuses rows ERI did not write; has void/approve which ours lacks | stored nothing; row status ready\|invalid, changes[{field, current, proposed}], splitReview to pass to the commit |
| `commit_activity_updates` | activities:write | write (destructive) | card on the phone | yes | `modifica_operazione` | - | ran: {updates:[{activityId, date, quantity, unitPrice, amount, fee, notes, splitReview?}]} -> {updated:[{changes}], errors}; notes is the comment; an unknown id is errors[] with NO isError |
| `prepare_activity_deletions` | activities:draft | preview | no | yes | `elimina_operazione` | deletes any row; our guard refuses rows ERI did not write | stored nothing; a linked leg alone is status invalid (names the other id), both ids are ready (linkedActivity, deletedWith) |
| `commit_activity_deletions` | activities:write | write (destructive) | card on the phone | yes | `elimina_operazione` | - | ran: {activityIds:[...]} -> {deleted:[{activityId, activity, linkedActivity?}], deletedWithPair:[{activityId, deletedWith}], errors:[]}; a linked pair is ONE deleted entry plus the second leg in deletedWithPair; an unknown id is errors:[{message}] with NO isError; one leg of a pair needs both ids |
| `list_transaction_categories` | spending:read | read | no | yes | - | - | called |
| `prepare_transaction_category` | spending:read | preview | no | yes | - | - | stored nothing |
| `commit_transaction_category` | spending:write | write (destructive) | card on the phone | yes | - | - | ran: {category} exactly as prepare_transaction_category returned it (id kept) -> {created}; the same id again is isError 'already exists' |
| `prepare_transaction_category_change` | spending:read | preview | no | - | - | - | stored nothing; {expected, proposed\|null} -> {change, references{children, splits, rules, budgetTargets...}, canCommit} |
| `commit_transaction_category_change` | spending:write | write (destructive) | card on the phone | - | - | - | ran: arguments are prepare's `change` ({expected, proposed\|null}); stale = isError 'changed since review'; proposed null deletes ({deletedCount}) |
| `get_asset` | holdings:read | read | no | yes | - | - | called |
| `get_quote_history` | holdings:read | read | no | yes | - | - | called |
| `get_market_data_providers` | holdings:read | read | no | - | - | - | read, real+throwaway |
| `refresh_market_data` | market-data:write | write (destructive) | card on the phone | - | - | - | ran: {mode:'latest'\|'recent'\|'history'} queues a job; {mode:'replace', assetIds} refetches now (<=10, MARKET assets; a MANUAL one is isError; may answer 'Already refreshing') |
| `prepare_asset_update` | market-data:write | preview | no | yes | `imposta_fonte_prezzo` | binds an existing custom provider (CUSTOM:<code>); creating the provider itself (Boerse Frankfurt ISIN pages) is not in MCP | stored nothing; providerCheck{resolvedProvider, price} is a real quote; ready:false + errors when the provider has none |
| `commit_asset_update` | market-data:write | write (destructive) | card on the phone | yes | `imposta_fonte_prezzo` | - | ran: {assetId, quoteMode?, preferredProvider:'CUSTOM:<code>'}; the provider is asked for a quote first, none = committed:false + errors and NOTHING saved (no isError); success queues the price sync (quote there within seconds) |
| `prepare_account_change` | accounts:write | preview | no | yes | - | - | stored nothing |
| `commit_account_change` | accounts:write | write (destructive) | card on the phone | yes | - | - | ran: {name, accountType, currency, trackingMode} creates (-> {account{id}}), {accountId, ...fields} edits; a duplicate name is committed:false unless allowDuplicateName |
| `get_holdings_snapshots` | holdings:read | read | no | - | - | - | called |
| `prepare_holdings_snapshot` | holdings:write | preview | no | yes | - | - | stored nothing; same arguments -> added/changed/unchanged/removed per position, cash before/after, firstPrices, warnings |
| `commit_holdings_snapshot` | holdings:write | write (destructive) | card on the phone | yes | - | - | ran: {accountId, date, positions[{assetId \| symbol+exchangeMic+quoteCcy+instrumentType, quantity, averageCost?}], cash?[{currency, amount}]} replaces the WHOLE snapshot of that date; averageCost omitted = 0; cash [] = no cash; a new listing creates an asset |
| `get_exchange_rates` | holdings:read | read | no | - | `fx_rate` | stored Wealthfolio rates only; ECB reference rates and history are ours (fx_rate) | listed |
| `prepare_alternative_asset` | holdings:write | preview | no | yes | - | - | stored nothing |
| `commit_alternative_asset` | holdings:write | write | card on the phone | yes | - | - | ran: {kind:'PROPERTY'\|..., name, currency, currentValue, valueDate} -> the new asset; later values go through the quote-import pair |

## 5. Decision table: the 47 finance-agent operations

`keep` = our tool stays as it is. `replace` = the native tool is the primary: the preset 2.3.0 no longer lists ours
(`register.py` puts it back for an install without the native connector). `wrap` = the native tool does the generic part and
ours adds what it lacks. Phase: 0 nothing changes, 1 the native read is the default in the preset, 2 our wrapper calls the
native `prepare_*`/`commit_*` inside the same approval card (§2.5).

| Operation | Decision | Native tools | Why | Phase |
|---|---|---|---|---|
| `patrimonio` | **wrap** | `get_net_worth` | native for the totals (assets, liabilities, missing-FX status); ours for the tax-wrapper split and the stale-price flag (native has get_health_status for staleness) | 1 |
| `storico_patrimonio` | **replace** | `get_valuation_history`, `get_net_worth` | daily valuations with net contributions; the month/quarter roll-up is a few lines of python in the model turn (dropped from the packaged preset 2.3.0 once the native read is on; scripts/register.py puts it back when no native connector is configured) | 1 |
| `conti` | **wrap** | `get_accounts` | native for the account list; ours for per-currency cash, the tax-wrapper label and the date of the data (cash balances: get_cash_balances is not offered, `conti` covers it) | 1 |
| `posizioni` | **wrap** | `get_holdings` | native for holdings, cost and gain/loss incl. FX; ours adds the concentration and weight columns | 1 |
| `allocazione` | **wrap** | `get_asset_allocation` | native covers taxonomies (class, region, sector); the tax-wrapper and currency dimensions stay ours | 1 |
| `rendimento` | **wrap** | `get_performance` | native TWR by period; ours adds MWR/IRR and the data-quality note per account | 1 |
| `redditi_da_investimenti` | **wrap** | `get_income` | native income summary by period; ours adds the per-security and per-account breakdown by year | 1 |
| `costi_e_commissioni` | **keep** | `search_activities` | fees and taxes per year/account plus the TER-to-check list: derived analytics, no native equivalent | 0 |
| `obiettivi` | **replace** | `get_goals` | same data, native (dropped from the packaged preset 2.3.0 once the native read is on; scripts/register.py puts it back when no native connector is configured) | 1 |
| `cerca_operazioni` | **replace** | `search_activities` | native adds needsReview and the running cash balance (dropped from the packaged preset 2.3.0 once the native read is on; scripts/register.py puts it back when no native connector is configured) | 1 |
| `registra_operazione` | **wrap** | `prepare_activity_import`, `commit_activity_import`, `prepare_asset_update`, `commit_asset_update`, `refresh_market_data` | the generic write is native (prepare_activity_import then commit_activity_import, price binding through prepare/commit_asset_update); ours keeps BOND percent-of-nominal arithmetic, ISIN/Frankfurt fallbacks, the price-source binding, the backup file, the ERI-ownership tag and the convert-to-transfer purchase flow (REST: not in MCP) | 2 |
| `cerca_uscita_collegata` | **keep** | - | finds the bank outflow of a purchase paid from another account (amount tolerance, date window, operator patterns): no native tool | 0 |
| `modifica_operazione` | **wrap** | `prepare_activity_updates`, `commit_activity_updates` | native does the edit (prepare_activity_updates then commit_activity_updates, splitReview passed through); ours keeps the guard that refuses rows ERI did not write and the backup (native also offers void/approve, as a separate tool of the preset) | 2 |
| `elimina_operazione` | **wrap** | `prepare_activity_deletions`, `commit_activity_deletions` | native does the delete (both legs of a linked transfer named together); ours keeps the ERI-ownership guard and the backup | 2 |
| `riclassifica_trasferimento` | **wrap** | `unlink_transfer_activities`, `link_transfer_activities` | ours converts one outflow into a transfer and creates the other leg (REST convert-to-transfer, not in MCP); undoing goes through native unlink_transfer_activities, the edit and delete through the native pairs; link_transfer_activities (two existing legs) stays in the catalogue, not offered | 2 |
| `cerca_trasferimenti_mancanti` | **keep** | `find_transfer_matches` | ours matches cash legs AND securities against bank outflows; native find_transfer_matches matches cash legs only, so it is not offered | 0 |
| `controlla_cassa` | **keep** | `get_cash_balances`, `search_activities` | negative-cash diagnosis with the causing activities; native gives the inputs (cash and running balance), the diagnosis stays ours | 0 |
| `aggiorna_prezzo_manuale` | **wrap** | `prepare_quote_import`, `commit_quote_import` | native saves the manual quote (prepare_quote_import then commit_quote_import, overwrite on); ours converts percent-of-nominal for bonds and refuses where a source is bound | 2 |
| `imposta_fonte_prezzo` | **wrap** | `prepare_asset_update`, `commit_asset_update`, `refresh_market_data`, `get_market_data_providers` | native binds an existing provider (prepare_asset_update checks that it returns a quote, commit_asset_update saves) and refreshes; ours picks the provider/symbol for a bond ISIN, checks the 100x scale and installs the providers | 2 |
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

Summary: 3 replace, 12 wrap, 32 keep. Our code stays where it adds value: bank-feed cash-flow analytics, the market-data
layer, scenarios, price-source binding for bonds through custom providers, the convert-to-transfer purchase flow, ISIN
and Frankfurt fallbacks, link rules, and the ERI-ownership guard on edits and deletions.

## 6. Phase 2 (done, SPEC §879)

1. A **write** token in its own secret file (`wf_mcp_write`), never the read token; `finance-agent` reads it from
   `FINANCE_WF_MCP_TOKEN_FILE` and the brain-assist connector uses the same or a second one.
2. `registra_operazione`, `modifica_operazione`, `elimina_operazione`, `riclassifica_trasferimento` (undo),
   `aggiorna_prezzo_manuale`, `imposta_fonte_prezzo` keep their names, previews (`conferma=false`), arithmetic, fallbacks,
   guards, backups and the purchase flow, and call the native pair inside (§2.5). REST when the token file is absent.
3. The generic native writes the owner wants are offered behind the phone card, through the agent allowlist of the preset
   2.3.0: accounts, holdings snapshots, alternative assets, asset classification, transaction categories (create),
   categorization rules (+ rerun), spending splits, budgets, events and tags, categories of transactions, quote import,
   asset update, activity import, updates (void, approve), deletions. Not offered, on purpose: `commit_activity_draft(s)`
   and `record_activity(ies)` (ours is `registra_operazione`), link/unlink (ours is `riclassifica_trasferimento`), bundled
   categorization presets (US/Canada rule sets), category edit/delete, allocation clear, spending import metadata,
   `refresh_market_data`, snapshot listing: the budget of 100 tools. Add any of them in a local copy of the preset.
4. Pruned from the preset: `storico_patrimonio`, `obiettivi`, `cerca_operazioni` (native reads replace them), and the native
   `get_cash_balances` and `find_transfer_matches` (ours cover them: `conti`, `cerca_trasferimenti_mancanti`).

## 7. Risks

- **Annotations are the server's claim.** The scope of the token is the real barrier; ERI pins the annotations, and
  `mcp_conformance.py` fails when they drift. Run it after every Wealthfolio update.
- **Commit without prepare.** Any model that can call a commit can call it directly: the phone card is the only gate, so
  never mark a `commit_*` tool `trusted`. The card shows the frozen arguments; read them.
- **Native edits and deletions touch any row**, including broker-synced and bank-imported ones: the preset routes one row ERI
  wrote through `modifica_operazione` / `elimina_operazione` (guard and backup) and tells the model to name the rows first
  when it uses the native tools (`void`, batches); this is an instruction, not a barrier, and **the native tools take no
  backup**. Revoke the write token (or leave the native writes out of a local preset) if that is not acceptable.
- **A pruned read is gone without the connector** in the Agent Studio template path (the script restores it): see §2.3.
- **Tool cap.** 98 tools fit `MCP_MAX_TOOLS=100` only in `scoped` agent-tools mode (production) or while the owner offers fewer than 3 other MCP tools to ERI; see §2.3.
- **Prompt cost.** 54 native + 40 finance names (98 tools, 52 of them with long schemas) sit in every prompt of that agent
  (each tool is roughly 60-400 tokens). A smaller local preset is the way to cut it.
- **One token = one portfolio.** `finance-agent` binds its token to one Wealthfolio URL and uses REST for any other; a token on
  a shared account gives everyone in it that portfolio.
- **Behaviour change of the native path**: a price source whose provider returns no quote is NOT bound (REST bound it and
  reported the missing quote); a duplicate is skipped by Wealthfolio itself. Both are reported in the answer.
- **A new Wealthfolio version** may add or rename tools: the conformance script reports them.
