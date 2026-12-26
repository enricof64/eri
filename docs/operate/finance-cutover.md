# ERI Finance: cutover from the host workflow to the native feed (runbook)

Contract: SPEC §904 (store, sync), §925 (raw ledger), §932 (call budget, adoption). Everything is flag-gated; each phase has a check and a rollback.
The wrapper person stays `wrapper` until phase 6. **One provider per account during the pilot** (two providers on one account duplicate movements until the reconcile mode exists).

## The rule that shapes everything: ERI must not cost the other consumer a 429

During the parallel run an external workflow and ERI may fetch the same account the same day. Banks allow few background fetches (often 4 per day, some 1), and some count
them on the session. So each connection has a **policy** (SPEC §932): calls per account/day, an allow-list of endpoints, calls **reserved for the external consumer**, a 6-hour persisted
block after a 429, and a one-fetch-per-day mode (booked transactions only; ERI makes no call while an external consumer is configured). Check any plan with
`docker exec <finance-agent> python -m finance_agent.native.sync --dry-run` (prints the planned calls, makes none). ERI never sends PSU headers from a scheduled run.

## Phase 0: prerequisites (operator only)

1. Database role from `integrations/portfolio-tracker/sql/finance-native-role.sql`, DSN in a 0600 host file (`FINANCE_NATIVE_PG_DSN_FILE`); a read-only role and DSN file for the legacy table.
2. Enable Banking: the **same application id and RSA key as the workflow** (so its sessions can be adopted; do not create a second application), mounted read-only
   (`FINANCE_EB_APP_ID_FILE`, `FINANCE_EB_KEY_FILE`); register the redirect URL; check the tier terms. Powens, if used: own application, files, token vault in the backup set.
3. Raw key (SPEC §925): create once, 0600, a copy kept apart and in the backup set.
4. Export the workflow and a few executions; **measure its real calls per account and day** (the budget input, written in `n8n_reference`); the bank-specific allowance (1 or 4 per day) is the operator's knowledge.
5. One daily cron `docker exec ... python -m finance_agent.native.sync` (absolute python path, minimal PATH) at a time that does not collide with the workflow.
6. Snapshot before each phase (dump of the `finance` schema, the legacy table, a wrapper export), kept 60 days.
7. The real bank consent, if ever needed, is done by the person: ERI never sees bank credentials.
Check: `sync --dry-run` plans 0 calls (no connection yet). Rollback: nothing deployed to users.

## Phase 1: deploy dark
Native store only, nobody native. Check: wrapper views unchanged (before/after compare), schema applies twice. Rollback: unset `FINANCE_NATIVE_ENABLED`.

## Phase 2: history and shadow
History import for ONE pilot account (not the one-fetch bank), strictly before the boundary date (slice C). Check: counts equal between preview and commit, re-run adds 0, parity passes. Rollback: per-account purge of the imported rows after a dump.

Duplicate clean-up after the ledger migration: `python -m finance_agent.native.history purge-duplicates --person P --account NATIVE_ID [--dry-run] [--apply --dump-confirmed PATH] [--include-same-source]` removes imported rows that `derive preview` reports as `legacy_only` when they are provably the same movement as a ledger-linked row (same account, day, signed amount and currency, one to one, different provider), and never one that has a category, a reference, or an opposite-sign movement of the same size on another own account. The default is a dry run that prints counts only; `--apply` needs a fresh dump, runs in one transaction, writes an audit row and deletes 0 on a re-run. The history import itself holds back the second provider's copy of a movement (reported as `doubtful`).

Raw ledger (SPEC §925): the same history also goes into the encrypted ledger with `finance-migration-from-workflow.md` (migration and parity), before phase 3. Changing provider later: `finance-provider-switch.md`.
Ledger parity (`rawmigrate parity`) passes only when row count, sum, checksum AND the wrapper's monthly split (income, spending, transfers) agree. The ledger keeps each migrated row's activity kind (`legacy_kind`), so a transfer is a transfer on both sides.

## Phase 3: adopt, shadow
`python -m finance_agent.native.adopt --person P --session-id S [--one-fetch-per-day] [--one-session-per-user]` (or the card of the link routes). One counted `GET /sessions/{id}`; the connection starts with
`external_consumer` on, so ERI's allowance is 0 and it makes **no bank call**. Check: the account uids equal the workflow's, the workflow ran today. If the answer is `different_application`: STOP. A new consent
could expire the live session on banks that allow one session per user: the owner decides (recommended: stay on the workflow for that bank until its natural renewal). Rollback: delete the native connection (no bank call).

### Adopting several sessions from the other workflow's file (hand-over file)
The workflow keeps its sessions in a plain file next to its data (`banking/sessions.json`, under its data volume), not in its database: no database client is needed. That file also holds account numbers, so ERI never reads it directly; the operator makes a copy with ONLY the session ids and end dates, on tmpfs:

1. `umask 077; python -m finance_agent.native.adopt --export-from <data dir>/banking/sessions.json --to /dev/shm/eb-handover.json` (writes a new 0600 file with `session_id` + `consent_expires_at` only; refuses to overwrite).
2. Dry run (the default; no bank call, nothing written, only the local store is read): `python -m finance_agent.native.adopt --from-file /dev/shm/eb-handover.json --person P` prints one line per session (`would_adopt`, `expired`, `already_linked`) and the number of bank calls planned. A file readable by others is refused.
3. Only with the owner's go: the same command plus `--apply` (add `--one-fetch-per-day` / `--one-session-per-user` for a restricted bank). One counted `GET /sessions/{id}` per session, in shadow mode (ERI makes no fetch). Output has counts and stable codes only; the run stops at the first `rate_limited` / `daily_budget`.
4. The file is shredded after a clean `--apply` (`--keep-file` to keep it); otherwise `shred -u /dev/shm/eb-handover.json`.

Limits to know first: a session past its end date (`consent_expires_at`) is reported `expired` locally and is never sent to the bank; ERI must run with the SAME application id and key as the workflow (otherwise `different_application` and nothing else is tried); an application in the provider's *restricted* mode only serves accounts pre-authorised in its portal; each GET counts against the connection's call budget (3 per session and day), and the real per-account daily limit of the bank is the operator's figure (`n8n_reference`).

## Phase 4: parallel run (at least 2 sync cycles and a month end)
Give ERI a share: on a normal bank set `external_reserved_per_day` to the workflow's measured use (ERI gets `max_calls_per_day - reserved`, raw ledger and pending included only if they fit); on a one-fetch bank keep ERI at 0.

Tool: `python -m finance_agent.native.policy` (host, same environment as `adopt`; no bank call, only the local store).
1. `list --person P`: per connection the id (opaque), institution label, account count, state, consent end date, `max_calls_per_day`, `external_reserved_per_day`, `one_fetch_per_day`, `external_consumer`, ERI's allowance per account and today's calls (max and total). No account numbers or names.
2. `set --person P --connection ID --max-calls N --reserved M [--one-fetch|--no-one-fetch]`: a dry run that prints the policy and ERI's allowance before and after. Rules: `0 <= M <= N <= 8`; a one-fetch bank takes `N <= 1`; a connection of another person is refused like an unknown one. Add `--apply` to write: one `finance.audit` row (who, old -> new, no secret); the same values again write nothing. Example for a pilot that shares the session: `--max-calls 2 --reserved 1` gives ERI 1 call per account and day.
3. `reset --person P --connection ID [--apply]`: back to the adoption defaults (reserved = max, ERI allowance 0).

Compare daily with the parity report (read only). Check: no 429 in the call ledger, no `deferred: blocked`, zero missing/extra, tolerated differences signed. Rollback: set the allowance back to 0.

## Phase 5: cutover of the pilot account
Deactivate (not delete) the workflow's download for the connection (accounts of one session share it), clear `external_consumer`, raise the allowance (a one-fetch bank: 1 call, transactions only, balance typed or derived), enable the legacy feed if the wrapper needs it (slice D).
Check two days: new movements arrive once, no 429. Rollback: re-activate the workflow, set ERI's allowance to 0; for a gap longer than its window run it once with an extended range.

## Phase 6: per-person switch, then retire
Per person switch with a card (SPEC §924), the one-fetch bank last and only after one consent renewal proven natively. Retire the workflow (archive its table as a dump, never drop in the same step) only after at least 60 days, one renewal and one month end.

## Who can approve a finance card

Finance cards (link, adopt, remove, import, source switch) are approved **on the phone app only**. If you open the web chat or a dashboard you see «approve on your phone» and no button; the phone gets the push. A phone must be enrolled as an approver for this to work at all. Scripts and agents that use a token of scope `all` get 403 `finance.token_unrestricted` on the finance routes: give them a token issued for the person, or use the app.

## Revoking a bank session from ERI (opt-in, operator only)

Ending a session at the bank is the person's right and sometimes the only clean exit (a bank that allows one authorisation per user, a
person leaving, a doubt about a key). ERI can do it, but only on purpose:

```
python -m finance_agent.native.connections revoke --person P --connection ID                    # dry run: nothing is sent or written
python -m finance_agent.native.connections revoke --person P --connection ID --allow-revoke --apply
```

- **Dry run is the default.** It prints the short reference of the connection, the number of accounts, whether `external_consumer` is on and the effect.
  `--apply` without `--allow-revoke` is refused: the opt-in is explicit, per connection and per run.
- **The external workflow shares the session.** Revoking ends its access too: its next download fails until the person authorises again, and a
  bank that allows one authorisation per user will then need the person at the bank. So a connection with `external_consumer` on is refused with a clear
  message. Switch the workflow off first (phase 5), or an operator who accepts that passes `--ignore-external-consumer`.
- **The call goes through the call ledger.** One `DELETE` of the session, counted in its own bucket (3 a day, so a retry after a failure fits).
  The daily data allowance, a persisted 429 block and the endpoint list do not stop it, and it does not use them up. A session the bank no longer
  knows counts as revoked and the clean-up continues; a refusal (another application owns the session) or a 429 changes nothing and says a code.
- **Afterwards.** A tombstone (a digest of the session id, never the id) makes ERI refuse to adopt that session again (`session_revoked`); the
  connection row, which holds the session reference, is deleted; the accounts and their movements stay as accounts fed by statement files (the same as removing a
  connection from the app). One audit row says who, for whom, the short reference and the number of accounts. Messages, logs and the audit row never carry the
  session id or the application's key. A new authorisation is a new session, made by the person.
- A provider without a revoke call answers `revoke_unsupported`.

## When a consent is renewed
The new session has new account uids: match accounts by the identification hash (kept in the call ledger at adoption), and make sure the workflow is already off, because a new authorisation expires the old session on one-session banks. `ensure_new_consent_allowed` refuses a new authorisation for a bank flagged one-session.

## What the guard says, and what to do

| `deferred` code | Meaning | Action |
|---|---|---|
| `blocked` | a 429 persisted a block (6 h minimum) | wait; do not run the workflow more often |
| `daily_budget` | the account used its allowance today | none; tomorrow |
| `external_consumer` | one-fetch bank shared with the workflow | cutover phase 5 when ready |
| `already_synced_today` | `runs_per_day` reached | none |
| `endpoint_not_allowed` | the policy forbids what the plan needs | review the policy |
| `ledger_unavailable` | the database is down: no call is made | fix the database |
