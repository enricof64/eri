# ERI Finance, native mode: your own accounts, your own open-banking provider

The **wrapper** mode of ERI Finance reads a portfolio provider (Wealthfolio). The **native** mode keeps the accounts and the movements in ERI's own
`finance` schema and answers the same screens. It replaces the host-side workflow that pulled bank data into a raw table. Contract: SPEC §900;
store, providers and sync: SPEC §904. **Off by default; nothing here is needed to use the wrapper.**

## Switch it on

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_NATIVE_ENABLED` | `1` turns the native mode on (it also needs `FINANCE_VIEW_ENABLED`) |
| `FINANCE_NATIVE_USERS` | who uses native: user ids, comma separated, `*` = everybody. People with no Wealthfolio connector are native anyway |
| `FINANCE_NATIVE_PG_DSN_FILE` | file with the DSN of the role below (a secret file, never in the compose) |
| `FINANCE_EB_APP_ID(_FILE)`, `FINANCE_EB_KEY_FILE` | Enable Banking application id and its RSA private key (PEM), as files on the host |
| `FINANCE_POWENS_DOMAIN`, `FINANCE_POWENS_CLIENT_ID(_FILE)`, `FINANCE_POWENS_CLIENT_SECRET(_FILE)`, `FINANCE_POWENS_TOKEN_FILE` | Powens: the sub-domain of your application, its credentials as host files, and the file where the per-link user tokens are kept (created with mode 0600) |

1. Create the database role once: `integrations/portfolio-tracker/sql/finance-native-role.sql` (a dedicated role that owns the `finance` schema and has no
   access to anything else; finance-agent refuses to run if it is a superuser). finance-agent creates and updates the tables itself.
2. Pick **your** provider. `enable_banking` and `powens` are implemented (Enable Banking's free tier is for personal use, sandbox and evaluation: check their current terms; Powens
   needs your own application, SPEC §910, and has not been run against the live service yet). Other providers
   implement `BankFeedProvider` (`finance_agent/native/providers.py`). No provider? Import statement files.
3. **Call budget (SPEC §932).** Every bank call goes through a persisted per-connection budget (policy, 6-hour block after a 429, calls reserved for an external consumer, one-fetch-per-day banks). `sync --dry-run` prints the planned calls and makes none; `python -m finance_agent.native.adopt` registers an existing Enable Banking session without a new consent. The cutover phases are in `finance-cutover.md`. No new environment variable: policies are stored per connection.
4. Schedule the sync from the host: `docker compose exec -T finance-agent python -m finance_agent.native.sync` (from the stack folder; the plain container name is `second_brain-finance-agent-1`) once a day. It is idempotent: running it twice
   changes nothing, and one bank failing never stops the others.

## What happens to your data

- Only the **last four characters** of an account number are stored; the provider's credentials stay in files on the host.
- A consent has an end date (about 90 to 180 days, set by the bank): the Today screen shows a card when it is near or over, and the sync stops calling
  that bank until you link it again.
- Statement files (CSV, whose columns are recognised from its header or given as a mapping, OFX, QIF) are read, never kept: only the movements are stored, each with a fingerprint so a file imported
  twice, or two overlapping statements, never counts a movement twice.
- Bank logos come from the provider at run time and are cached on the device; the repository ships none.

## Limits, on purpose, for now

Linking a bank and uploading a statement are functions of `finance_agent/native/service.py`; their HTTP endpoints and screens come with the apps (they
need the approval card). The native store holds balances and movements, not priced positions: lots, per-period movers, regions and sectors are
declared unavailable and the screens hide them. Rollback: unset `FINANCE_NATIVE_ENABLED`; the `finance` schema stays and nothing else changes.

## Household view (SPEC §917)

Two or more people can see each other's **totals** (never spending, categories or merchants), each only if they turned sharing on. The operator lists the household in
the scope file (`"households": {"home": ["alice", "bob"]}`); the figures are kept in the `finance` schema, so `FINANCE_NATIVE_ENABLED` must be on even if everybody stays on
the wrapper (put nobody in `FINANCE_NATIVE_USERS`). Joint accounts are counted once, when all their holders share. Turning sharing off deletes the person's figures.

## The raw ledger and its key file (SPEC §925, off by default)

`FINANCE_RAW_ENABLED=1` (with `FINANCE_NATIVE_ENABLED=1`) turns on the raw ledger: an append-only, provider-neutral copy of every downloaded or imported
transaction, kept in the `finance.raw_*` tables. Today the daily sync (`python -m finance_agent.native.sync`) feeds it from one bank-feed adapter only (the others come in later phases): each account is
downloaded once and the result goes both to the existing tables, unchanged, and to the ledger. **Statement files** (CSV, OFX, QIF) go through it with a preview
first (`POST /app/view/v1/native/raw/import/preview`: how many rows are already present, new or doubtful, nothing written) and then an explicit commit that applies
exactly that plan once (`.../commit`); importing the same file again changes nothing, a doubtful pair is decided once and remembered, and nothing is ever deleted.
With the flag off nothing is created and the key file is never read. If the ledger fails (no key file, store down) the sync report says `raw ledger: <code>` and the
existing sync still completes.

| Variable (finance-agent) | What |
|---|---|
| `FINANCE_RAW_ENABLED` | `1` enables the raw ledger |
| `FINANCE_RAW_KEY_FILE` | a **host file** with the key that protects the stored provider payloads (counterparty names, account numbers, free text) |

**The key file is mandatory and is part of your backup set.** Create it once, mode 0600, outside the repository and outside the database:
`python -m finance_agent.native.rawcrypto genkey --out /path/to/finance-raw.key` (it refuses to overwrite an existing file, because a new key would
orphan every stored payload). Mount it read-only and point `FINANCE_RAW_KEY_FILE` at it. Back it up **together with** the database dumps, and keep a copy
apart from them: **without this exact file the stored payloads cannot be read** (the neutral columns, the dedup and `account_ref` do not depend on it and keep working).

- **If the file is missing, unreadable, world-readable or not the one that protected the ledger**, only the raw ledger (and what needs it) stops, with a
  clear `503` and a code (`raw_key_missing`, `raw_key_invalid`) that names `FINANCE_RAW_KEY_FILE`. The rest of ERI, the wrapper mode and the other native
  screens keep working, and there is never a plaintext fallback.
- Payloads are AES-256-GCM, one data key per person, wrapped by this file; the person's own full account number inside a payload is cut to its last
  four characters before storage. Only the owner can ever read a payload back (the export is a later phase); no agent tool, log or push contains one.
- Retention is forever. Nothing deletes a row; a payload purge on request comes with a later phase.
- **Schema and rollback.** finance-agent creates the tables itself when both flags are on (`finance_agent/native/schema_raw.sql`, idempotent, owner role
  of the `finance` schema, nothing of the existing tables is touched). The normal rollback is to turn the flag off. To remove the empty ledger
  completely, take a dump and run `schema_raw_rollback.sql` as the owner role: it drops every `raw_*` table, the guard function and the version row.

## Setting it up with the configuring agent, and choosing the source per person (SPEC §937)

- **The Settings chat can check the setup, never do it for you.** With `SECRET_CARD` and `FINANCE_VIEW_ENABLED` on, the chat has two read-only tools,
  `setup_finance_status` and `setup_finance_guide`. For an administrator the status lists, per bank provider, which variables or files are missing,
  unreadable or open to other users (names only), plus the history-boundary file, the raw-ledger key file and the feed flags; a member sees only their
  own banks, consent end and call budget. A provider's reachability is checked only when the person asks (`probe`, one call to its bank list, cached 10 minutes).
  **Provider credentials stay host files** (the secure card is not used: the cron sync cannot read its rows). A key is never typed in a chat.
- **Per-person source.** `finance.person_setting` (applied by the switch itself, `native/schema_setting.sql`, rollback `schema_setting_rollback.sql`) stores
  `wrapper` or `native` per person. It beats `FINANCE_NATIVE_USERS` (which now only seeds people without a stored choice); `FINANCE_NATIVE_ENABLED` still beats all.
  The person switches from the Finance screen through `POST /v1/finance/source`, which asks a phone card (`finance_source_switch`); no agent can. A switch flips one row:
  nothing is copied or deleted and the same card switches back. Native is refused until the person has a native account; wrapper until a portfolio connector is linked.
  Rollback of the whole feature: delete the rows (or drop the table); people fall back to the bootstrap rule.
- **Tool budget.** The Finance agent's tool list is capped at 200 names, and `MCP_MAX_TOOLS` counts every MCP tool of the turn: with the three native reads of SPEC §936
  it must be **101** (`MCP_MAX_TOOLS=101` in the brain-assist environment) before they ship (**106** while the plan of `finance-plan.md` is on).

## Logs: no query string, no body

The finance service never writes a request's query string or body to its logs. Amounts, search terms and account ids travel in the query (`?q=...&amount=...`), and
uvicorn's own access line would print them. On start `finance_agent.accesslog` drops uvicorn's access records and writes **one line per request**
instead: `METHOD /route/{template} STATUS 12.3ms`: the route template (never a path value such as an account id; `(no route)` for a 404), status and duration, nothing else. It is applied from the application code, so it holds whatever the uvicorn
command line says, and it needs no deployment change. A test starts a real uvicorn server and checks that a request with `?q=SECRET&amount=123` leaves neither in the output.

Paths can still contain an opaque id (for example an account id in `/accounts/<id>/bank`); the routes themselves print counts and opaque ids only.

## Linking one shared account (operator command)

`python -m finance_agent.native.accounts_cli link-detect | link | link-revert` (SPEC 1010.2). A `strong` match needs the bank's identification hash, or a meaningful
last four plus at least 6 identical movements (day, amount and description) on at least 2 days. `link` is a dry run that names both holders; `--apply` also needs
`--confirm-primary ID --confirm-alias ID`. The `--revert-file` must be a NEW path in a folder only you can write (an existing file or a symlink is refused); it
holds account fields only, no movements. `link-revert` refuses when either account was edited after the link (it lists the fields); `--force` overrides.
