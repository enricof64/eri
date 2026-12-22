## 878. Wealthfolio's native MCP server is the primary, generic backend of ERI Finance; the integration contract (2026-12-11, branch `feat/wf-native-mcp`)

**Decision (owner, 2026-12-11).** A public integration ships a complete generic tool set built on the product's NATIVE interface;
ad-hoc tools exist only where the native interface lacks something. For Wealthfolio the native interface is the MCP server
of 3.13 (`<base>/mcp`, scoped personal access tokens). Phase 1 (this section) registers it as a first-class connector and
prefers it for the generic READS; the writes stay on our tools until phase 2. Guide, verified catalogue and decision table:
`integrations/portfolio-tracker/docs/NATIVE_MCP.md`, `integrations/portfolio-tracker/mcp/catalog.json` and `decisions.json`. The general
pattern: `docs/dev/integration-contract.md`.

### 878.1 What was verified (2026-12-11, Wealthfolio 3.13.1)

- **Real instance, read-only token**: `tools/list` returns 46 tools, every one with `readOnlyHint: true`; eight read calls
  answered with the documented shapes; a write preview (`prepare_activity_deletions`) is refused with
  `Scope denied: tool ... requires activities:draft`. No write or commit tool was called there.
- **Throwaway instances (empty data directory, deleted afterwards)**: all 83 tools listed with a full-scope token; per-scope
  tool lists measured (read 46, +draft 51, +suggest 52, +write scopes 77, all 83); 16 of the 24 previews called and shown to
  store nothing (state compared before and after, `create_categorization_rule` included: it returns a draft and the rule
  list stays empty); 7 of the 26 write tools run to success (account create, activity draft and drafts, activity updates incl.
  void and un-void, activity import with duplicate detection, alternative asset, market-data refresh queued); the token API
  (`POST` returns the token once, `PATCH /tokens/{id}` narrows, `DELETE` revokes), the audit log and the startup refusal (MCP
  on + non-loopback + no password hash). **Not observed**: the success path of the other 19 write tools (classification,
  categories and rules, spending splits and events, budgets, quote import, asset update, snapshots, transfer link/unlink,
  deletions) and 8 previews that the probe's arguments did not get past the schema; the catalogue marks each tool.
- **Semantics**: `prepare_*` and `record_*` store nothing; `commit_*` takes the same arguments again (no draft id) and works
  without a prepare, so the approval card is the only gate; `commit_activity_draft` refuses duplicates; edits and deletions
  reach any row.

### 878.2 Contract

- **Connector**: Agent Studio template `wealthfolio-native` (slug `wealthfolio`, type `mcp`, streamable HTTP, `{base}/mcp`,
  Bearer token, agent-only, not `per_person`), and `register.py` with `WF_MCP_URL` + `WF_MCP_TOKEN_FILE`. Off unless added.
- **Risk** (unchanged §19.3 machinery, no new switch): `readOnlyHint: true` runs at once (reads and previews); every other
  tool is a write: phone approval with frozen arguments, nothing trusted, annotations pinned. `mcp_conformance.py` fails on
  annotation drift or a token stronger than expected.
- **Tokens**: `mcp_token.py` presets `read` (8 read scopes), `advisor` (+ drafts and suggestions, no commit), `bookkeeper`
  (+ commit scopes), `full`; the token goes to a 0600 file, nothing secret is printed.
- **Per-turn cap**: ERI Finance then offers 47 + 15 tools; `MCP_MAX_TOOLS` (default 40, ordered by server slug) cuts the native
  ones first, so it must be raised (100 in the reference install). Tested both ways.
- **Preset «ERI Finance» 2.2.0**: allows 15 native read tools next to `oapi__finance__*`; instructions (still < 8000
  characters) say which native reads give the plain figures, to never call both versions of one read, and that ours stay for the
  tax-wrapper split, concentration, per-security income, wrapper/currency allocation, MWR, costs, cash check, bank flows and
  ALL writes. Without the connector nothing changes.
- **Agents (a general change, named here on purpose)**: a literal tool name of the form `mcp__<slug>__<tool>` / `oapi__<slug>__<op>` is accepted in an agent's `tools`
  before that server is connected (as a pattern already was); at run time only the caller's own servers can match. This relaxes the check for EVERY agent, not only Finance (a typo in `mcp__x__y` is no longer a 422).
- **Two templates name the preset `eri-finance`** (`eri-finance` and `wealthfolio-native`): «Create agent from this server» may offer the same agent twice; an existing one is updated by name.
- **Decision table** (47 operations): 3 replace (reads), 13 wrap (4 reads where ours adds the tax-wrapper split, concentration or per-security income, and 9 writes/reconciliation), 31 keep.

### 878.3 Not done, on purpose

(Done in §879.) Native writes are not offered to the agent (phase 2: a bookkeeper token, `finance-agent` calling native `prepare_*`/`commit_*`
inside our write tools, keeping the bond arithmetic, backups and the ERI-ownership guard). Our duplicate reads are not removed
yet. No Ghostfolio adapter. The convert-to-transfer purchase flow (§877) stays REST: it is not in the native MCP.

### 878.4 Tests and what is verified

`brain-assist/tests/test_wealthfolio_native_mcp.py` against `tests/fake_wealthfolio_mcp.py` (tools, scopes and annotations
from the catalogue, invented data): template, risk policy over all 83 tools for read/advisor/full tokens, preset allowlist
(only catalogued reads, no write leaks in with a full token), approval with frozen arguments, pins, catalogue and decision-table
consistency, conformance script (clean, token too strong, drift, unreachable). `integrations/portfolio-tracker/server/tests/`:
`test_mcp_token.py` (fake session API), `test_register_native.py`.
