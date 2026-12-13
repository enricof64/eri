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

1. Create the database role once: `integrations/wealthfolio/sql/finance-native-role.sql` (a dedicated role that owns the `finance` schema and has no
   access to anything else; finance-agent refuses to run if it is a superuser). finance-agent creates and updates the tables itself.
2. Pick **your** provider. `enable_banking` and `powens` are implemented (Enable Banking's free tier is for personal use, sandbox and evaluation: check their current terms; Powens
   needs your own application, SPEC §910, and has not been run against the live service yet). Other providers
   implement `BankFeedProvider` (`finance_agent/native/providers.py`). No provider? Import statement files.
3. Schedule the sync from the host: `docker exec finance-agent python -m finance_agent.native.sync` once a day. It is idempotent: running it twice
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
