## 879. ERI Finance writes through Wealthfolio's native MCP: the wrapper pattern and the generic native writes (2026-12-11, branch `wf-native-writes`)

**Decision (owner, 2026-12-11).** ERI Finance must be able to do everything Wealthfolio's native MCP does, every write behind the
existing phone-approval card, keeping our own tools only where they add value. Phase 2 of §878: (1) our write operations call the
native `prepare_*` then `commit_*` inside; (2) the generic native writes are offered as the native tools, through the agent
allowlist; (3) all 26 write tools and all 24 previews were observed on a throwaway; (4) the packaged preset prunes the reads the
native ones replace. Guide, catalogue (Observed column) and decision table: `integrations/portfolio-tracker/docs/NATIVE_MCP.md`,
`mcp/catalog.json`, `mcp/decisions.json`; pattern: `docs/dev/integration-contract.md`.

### 879.1 What was verified (2026-12-11, Wealthfolio 3.13.1)

- **Real instance, read token only**: `tools/list` = 46 tools through our own client (`wfmcp.py`) and from inside the
  `finance-agent` container; `get_accounts`/`get_health_status` answered (counts and keys only). The write token file is readable by
  the container user. No write or commit tool was called there, no token or account was created.
- **Throwaway (empty data directory, loopback, `WF_MCP_ENABLED`, deleted afterwards)**: the 19 writes and 8 previews §878 had not
  seen were run with valid arguments, plus the 7+16 it had: the Observed column gives argument shape, result and side effect for each.
  Facts that decide the design: `prepare_*` returns the commit's arguments in `change` for the review pairs (rules, categories,
  budgets, events, splits); refusals come as `isError`, as `committed: false`, or as a non-empty `errors` with NO `isError`;
  `commit_asset_update` asks the provider for a quote first and saves nothing without one; the import preview resolves an
  unknown ISIN exactly as REST's check does (valid only with an `exchangeMic` or an `instrumentType`), so rungs 2 and 3 of our
  ladder are unchanged; deleting one leg of a linked transfer needs both ids; every one of the 24 previews left state unchanged
  (hash of rules, categories, budgets, spending, events, snapshots, activities, accounts before and after).

### 879.2 Contract

- **Wrapper** (`finance_agent/wealthfolio.py`, client `wfmcp.py`: streamable HTTP, SSE, session id, one re-initialize on 404, token
  from a file, never in a log or an error). `registra_operazione` (import check and import), `modifica_operazione`,
  `elimina_operazione`, the undo and rollback of `riclassifica_trasferimento`, `aggiorna_prezzo_manuale` and
  `imposta_fonte_prezzo` keep their names, previews (`conferma=false`), bond arithmetic (quantity = nominal, unit price = pct/100),
  ISIN/Frankfurt fallbacks, price-source binding with the 100x check, the ERI-ownership tag guard, the backup and the
  BUY + linked transfer purchase flow; only the call underneath changes. The backup, convert-to-transfer, custom providers,
  reads and the deletion of a same-day foreign quote stay REST.
- **Switch**: `FINANCE_WF_MCP_TOKEN_FILE` (a token file). Unset: REST, unchanged. Set but unreadable: `/health` says `wf_mcp:
  unreadable`, a warning is logged (no path, no value), REST is used. **The token is bound to one Wealthfolio** (`FINANCE_WF_MCP_URL`,
  default `WEALTHFOLIO_URL`): a caller whose connector points elsewhere always gets REST. A token the server refuses or whose scope
  does not cover the tool drops that request to REST before anything was written.
- **Payload checks**: each commit is preceded by its preview (the edit passes `splitReview`), and the result is read for
  `committed: false`, `errors`, `duplicate_skipped`, `status` of each row; a failure is a `WealthfolioError` with Wealthfolio's words.
- **Preset «ERI Finance» 2.3.0** (instructions 7947/7965 characters, < 8000, EN and IT): 54 native tools (19 reads, 17 previews that
  run at once, 18 writes that ask on the phone) + 40 finance names (44 operations; three globs stand for seven read-only ones
  because an agent's list is capped at 200 names) = 98 MCP tools, within `MCP_MAX_TOOLS=100` **in `AGENT_TOOLS_MODE=scoped`** (production: only the agent's own list counts); in `legacy` mode the tools of the servers offered to ERI count too (`MCP_MAX_TOOLS >= 98 + those`; tested both ways). The generic native writes: accounts,
  holdings snapshots, alternative assets, asset classification, transaction categories (create), categorization rules (+ change and
  rerun), spending splits, budgets, events and tags, transaction categories, quote import, asset update, activity import, updates
  (void, approve, batches) and deletions. Nothing is trusted: every commit is a card with frozen arguments; the previews run at once.
- **Pruned from the preset**: `storico_patrimonio`, `obiettivi`, `cerca_operazioni` (native reads replace them: decision table) and the
  native `get_cash_balances`, `find_transfer_matches` (ours cover them). `register.py` without `WF_MCP_URL` registers the agent without
  the native names and WITH the three reads back.
- **Routing**: the preset sends one row ERI wrote to `modifica_operazione`/`elimina_operazione` (ownership guard, backup) and allows the
  native `*_activity_updates`/`*_activity_deletions` only to void/approve, for batches, or for a row the user names, after naming the rows.

### 879.3 Behaviour changes and risks (stated, not hidden)

- **A general change in brain-assist, named on purpose** (`mcp_client/registry.py`, `nothing_saved`): an APPROVED MCP write whose answer is not
  `isError` but changed nothing now ends «failed» (with the server's own text for the model) instead of «done»: `committed: false`, an
  `errors` list beside result lists that are all empty (deletions, updates, link/unlink), an import with no `imported` row. A server that
  does not use these keys is unaffected. Without it the card said «done» for a refused `commit_asset_update` or `commit_quote_import`.
- **A likely latent bug fixed**: on a 3.13.1 throwaway `GET /custom-providers` lists providers by `id`, not `code`. `_provider_codes` and
  `install_providers.py` read `code`, so on such an instance auto-bind would say «the provider does not exist» (since §873). Both accept `id`
  now. Not verified on the real instance (its REST password was out of bounds); there `get_market_data_providers` does list
  `CUSTOM:bf-isin` and `CUSTOM:bf-isin-frac`.

- **The native update refuses to bind a price source whose provider returns no quote** (REST bound it anyway and reported the gap): the
  answer says "no quote, nothing saved". Duplicates are skipped by Wealthfolio itself (reported as DOPPIONE as before).
- **Native edits and deletions have no ERI backup and no ownership guard**: the routing above is an instruction, not a barrier; the
  phone card shows the frozen arguments. The write token is the stronger setting than the old read token: keep it in its own file.
- **Without the native connector the Studio template path lacks the three pruned reads** (the registration script restores them).
- **Prompt cost**: 98 tool schemas in every Finance turn. Not offered although catalogued (add them in a local preset): record/commit
  activity drafts, link/unlink (ours: `riclassifica_trasferimento`), categorization presets (US/Canada rule sets), category edit and
  delete, allocation clear, spending import metadata, `refresh_market_data`, snapshot listing.

### 879.4 Tests

`integrations/portfolio-tracker/server/tests`: the `client` fixture is parametrized over `rest` and `native` (`fake_mcp.py` answers like
the observed server on the same state as the REST fake): every write test runs twice (364 passed, 2 skipped); `test_native_writes.py` covers the
client (SSE, session expiry, typed errors without the token), the token binding, an unreadable file, a refused or read-only token, refusals
without `isError`, a linked pair, the row sent. `brain-assist/tests/test_wealthfolio_native_mcp.py` against `fake_wealthfolio_mcp.py`, which now answers the preset's tools as OBSERVED
(review pairs return `change` and reject a replay; refusals without `isError`; a linked pair as one `deleted` entry plus `deletedWithPair`):
allowlist = catalogue, 98 <= 100 (and the legacy-mode count), instructions cover every tool; each of the 18 commits waits for the card and
runs its frozen arguments; each review pair hands the commit its `change` and a replay fails; four refusals without `isError` end «failed»
with the server's words; `nothing_saved` only reads the shapes it knows; catalogue observed for all 26 + 24; guide. `test_register_native.py`:
the agent registered with and without the native connector.

### 879.5 Activation (owner)

1. `FINANCE_WF_MCP_TOKEN_FILE=/run/secrets/finance/wf_mcp_write` in finance-agent's environment (`FINANCE_WF_MCP_URL` only if `WEALTHFOLIO_URL`
   is not the address the person's connector uses: it must equal that address, or native is off); the secret file is already there. Check `GET /health` for `"wf_mcp": "on"`.
2. brain-assist: register the connector `wealthfolio` (template or `register.py` with `WF_MCP_URL` and `WF_MCP_TOKEN_FILE`) with a token
   that has every scope the preset's commits need (`full`); `MCP_MAX_TOOLS=100`; `OPS_APPROVER_TOKENS` set; Wealthfolio's
   `WF_MCP_ALLOWED_HOSTS` and brain-assist's `MCP_ALLOWED_HOSTS` list the host name. Re-run `register.py --commit` to update the agent.
3. Run `mcp_conformance.py` with each token (`--expect read` for the read one).
