# Integration contract

What a **public integration** (a connection between ERI and a self-hosted product such as Wealthfolio, Nextcloud,
Mealie or Home Assistant) must ship. SPEC §878. The reference implementation is Wealthfolio:
[`integrations/wealthfolio/`](../../integrations/wealthfolio/). Read [`tool-servers.md`](tool-servers.md) for the mechanics of
a tool server and [`connectors.md`](connectors.md) for credentials; this page is the checklist that says what "done" means.

## The principle

> A public integration ships a **complete, generic tool set built on the product's native interface**. Ad-hoc tools are
> added only where the native interface lacks something, and each one says what it adds.

Why: the product's own interface (its MCP server, its REST API, its CalDAV/WebDAV, its OpenAPI document) is maintained by
the people who change the product, carries the product's own permission model, and works for every client, not only ERI.
Our own tools are code we must keep alive on every product release. They earn their place by adding something real:
analytics over data the product does not model (bank-feed cash flow, scenarios), a market-data layer, arithmetic and
fallbacks the interface does not do (bond percent-of-nominal, ISIN lookups), safeguards (ERI-ownership guards, backups),
flows spanning several calls (convert a bank outflow into a transfer, then buy), or privacy rules.

Order of preference for the generic part: **native MCP** > native OpenAPI/REST described as an OpenAPI tool server >
a thin adapter of ours. Never the reverse because it was quicker to write.

## What an integration ships

| # | Deliverable | Reference (Wealthfolio) |
|---|---|---|
| 1 | **Native-interface connector**: an Agent Studio template (`brain-assist/assist/mcp_client/templates.py`) and a registration script, off until someone adds it. Per person or shared is decided by what the product's credential IS (one token = one person's data: not `per_person`) | template `wealthfolio-native`, `scripts/register.py` |
| 2 | **Scoped token guide and helper**: which scopes exist, three presets (read-only, advisor, bookkeeper), how to create, narrow, rotate and revoke; a helper that prints nothing secret and writes the token to a 0600 file | `docs/NATIVE_MCP.md` §2.2, `scripts/mcp_token.py` |
| 3 | **Verified tool catalogue**: every native tool with scope, read/preview/write, destructive hint, what of ours it replaces and what it lacks, and how each entry was verified (listed on a real instance, called on a throwaway, only read in the schema). Machine-readable, so tests and checks read it | `mcp/catalog.json` |
| 4 | **Decision table** for each of our own operations: keep, replace by a native tool, or wrap a native tool with our extras, with a phase | `mcp/decisions.json` |
| 5 | **Approval classes**: reads and previews run at once; every write is a phone approval with frozen arguments; nothing is trusted by default; a destructive tool says so | SPEC §19.3, §225; `readOnlyHint` / `destructiveHint` |
| 6 | **Agent preset** that says which tool to use for what and never calls duplicates; stays inside the 8000-character cap; inert when the connector is absent | `agent/eri-finance.json` |
| 7 | **Fake server and tests**: a fake of the native interface built from the catalogue with invented data (scopes, annotations, error shapes), tests of the template, the risk of EVERY catalogued tool, the preset's allowlist, the approval path, the token helper | `tests/fake_wealthfolio_mcp.py`, `test_wealthfolio_native_mcp.py`, `server/tests/test_mcp_token.py` |
| 8 | **Conformance check** an operator runs against the real server after every product update: read-only (never calls a tool), fails on a safety-annotation drift or a token stronger than intended, warns about new tools | `scripts/mcp_conformance.py` |
| 9 | **Privacy rules** (below) | the same pages |
| 10 | **Private-extension points**: where an operator adds their own rules without putting them in the repository | below |
| 11 | **A SPEC section** with the verified facts and what was NOT done on purpose | §878 |

## Rules

### Verify before you write

Discover on the real instance with a READ-ONLY credential (`tools/list`, a few read calls, keys and counts only). Learn
the write side on a **throwaway instance with its own empty data directory** (a container with no published port, or
loopback only), then delete it. Never create a write credential on the real instance for discovery. Record in the
catalogue how each fact was verified; a fact seen only in a schema is marked as such.

### Approval classes

| Class | What | Runs |
|---|---|---|
| read | no side effect | at once |
| preview | declares `readOnlyHint`, returns what a write would do, stores nothing (verify it) | at once |
| write | everything else | approval card on the phone, arguments frozen, single use |
| destructive write | delete, void, overwrite, send, pay | the same, plus `destructiveHint`; never `auto` in the approval policy |

The product's annotations are its own claim: ERI pins them (a write cannot later claim to be read-only) and the
conformance check fails on drift. The credential's scope is the real barrier: give an agent the narrowest preset that
covers its job. If a native commit does not require its preview (Wealthfolio's does not), say so in the catalogue: the
card is then the only gate, and a `commit_*` tool is never marked `trusted`.

### Privacy

- No real figures, names, account names, ISINs of a real portfolio or addresses in the repository, tests, docs or
  prompts: tests use invented people and data; the privacy guard (`scripts/privacy-guard/`) blocks the rest.
- Credentials only from `*_FILE` secrets or the encrypted connector store; never printed, logged, put in a URL, in a
  tool result or in a test snapshot. A helper prints identifiers and prefixes, never a value.
- Everything a tool returns is untrusted data (it is fenced and truncated by the registry); a preset says so for news,
  web pages and documents.
- Only what the task needs leaves the system: market-data tools take symbols, never amounts or account names.
- A tool server that serves several people takes the caller's identity from the broker (SPEC §32) and never reads
  another person's data; a native connector with one token per person is registered per person.

### Private-extension points

An operator's own tax profile, categories, scopes, link rules and prompts stay outside the repository: a local copy of the
preset (`AGENT_PRESETS_DIR`, `FINANCE_AGENT_FILE`), `FINANCE_SCOPES_FILE`, `FINANCE_CATEGORIES_FILE`, `link-rules.json`.
Name these points in the integration's docs, give them generic defaults, and test that the defaults carry nothing personal.

### Checks every PR of an integration passes

`ruff check --config .github/ruff.toml`, `scripts/spec-sections.py`, `scripts/env-audit.py --check` (new variables are
documented), `.github/scripts/server-texts-check.py` (no new Italian literal in server code: user text goes through the
texts tables), `scripts/word-guard.py`, the privacy guard, `scripts/docs-language-check.py` and the link check (docs in
English), the shared `tests/` suite including the import-cycle ratchet (no new function-local import), and the
integration's own tests.

## How the others follow

- **Nextcloud**: the native interfaces are WebDAV/CalDAV/CardDAV, OCS and the Nextcloud MCP/AI endpoints where the
  installed version has them. Ship the connector for the native interface first (files, calendars, contacts), a scoped
  app password per use case instead of the admin password, a catalogue of the verbs with their approval class (delete,
  share and move are destructive), a fake server, and keep only what is ours: ingest into the brain, the `nobrain` tag rule,
  per-person folder scoping.
- **Mealie, Paperless, Home Assistant, Immich**: same steps. Home Assistant already has `/api/mcp`: its catalogue is the
  entity-domain list with the service calls that act on the house marked as writes. Paperless and Mealie publish OpenAPI:
  the OpenAPI tool-server path applies (GET = read, other methods = write) and the catalogue records which operations
  are previews.
- **A product with no native agent interface**: write the thin adapter, but give it the same deliverables (catalogue,
  decision table with every tool marked "ours: the product has no interface", fake, tests).
- **A second product of the same kind** (Ghostfolio next to Wealthfolio): a second connector and catalogue behind the
  same preset vocabulary; the preset's routing text names tools by meaning, not by product.

## Definition of done

The checklist above is complete; the connector can be added and removed without touching anything else; with it absent
the agent behaves exactly as before; every catalogued tool has a tested approval class; a stranger can create the narrowest
credential from the docs alone; the SPEC section says what is verified, what was only read in a schema, and what is left.
