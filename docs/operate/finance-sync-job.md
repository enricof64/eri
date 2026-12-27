# ERI Finance: the scheduled sync (`finance_agent.native.syncjob`)

`native.sync` (see `finance-cron.md`) is one run of the bank sync. `native.syncjob` is the scheduler's entry point around it: it decides
**which connections are due**, runs the same incremental sync for each one (same code, same call guard of SPEC §932, same provider
interface), records what happened per connection, and **tells the person** when a consent is about to end or a bank keeps failing.
It is off with `FINANCE_NATIVE_ENABLED` (exit 0, "nothing to do") and never picks a provider or de-duplicates anything itself.

## Job definition

Every 6 hours (the guard still lets a bank be called once a day: a pass in between is a no-op that costs no bank call):

```
11 */6 * * *  /usr/bin/flock -n /tmp/finance-syncjob.lock docker exec finance-agent /usr/local/bin/python3 -m finance_agent.native.syncjob run
```

* `flock -n` on the host and a Postgres advisory lock inside the job: two passes never overlap; a second one says "another pass is
  running" and exits 0.
* Other commands: `run --dry-run` (says which connections are due, calls nothing, writes nothing), `run --person P`, `run --connection C`,
  `run --force` (ignore `next_run_at`; the call guard still applies), `status` (opaque refs, codes, dates), `health` (exit 1 when unhealthy).
* The host crontab is the operator's: this repository only documents the line. Use your own container name and a minimal `PATH`.

## What a pass does, per connection

1. People in native mode only (`FINANCE_NATIVE_USERS` / stored choice; a person set to the wrapper is skipped).
2. Consent alarms (below), whether or not the sync is due.
3. If `next_run_at` is in the future, skip. Otherwise run `sync_all` for that one connection and classify the result.
4. Update `finance.sync_status`: `last_run_at`, `last_success_at`, `last_result`, `last_error_class`, `failure_streak`, `next_run_at`.

Backoff: success or "nothing to do" = next run in one interval (`FINANCE_SYNC_INTERVAL_HOURS`, default 6). Failure = interval x 2^(streak-1),
capped at `FINANCE_SYNC_BACKOFF_CAP_HOURS` (default 24); a bank's 429 also waits for the guard's block. A crash on one connection is recorded
as `unexpected` and does not stop the others.

Result codes: `ok`, `deferred` (the guard left nothing to do today), `no_accounts`, and the failures `consent_expired`, `rate_limited`,
`provider_error`, `provider_unconfigured`, `ledger_unavailable`, `raw_ledger`, `unexpected`.

## Consent alarms and failure alarm

The notice goes to the **person who owns the connection**, through brain-assist's internal notify (their own channel preferences decide how
it arrives). Text has no amounts and no account numbers.

| When | Message | Sent |
|---|---|---|
| 14, 7, 3, 1 days left | "ends in N days" | once per threshold and consent end; if several are crossed at once (a missed pass) only the smallest |
| consent over | "link the bank again" | once per consent end |
| 3 failed runs in a row | the error class | once per streak (re-armed by the next success) |

A renewed consent has a new end date, so it re-arms every threshold. A notice that could not be delivered is **not** marked as sent: the
next pass tries again. Configure the delivery with `FINANCE_NOTIFY_URL` (brain-assist's base URL, reachable from the finance-agent
container) and `FINANCE_NOTIFY_TOKEN_FILE` (a file outside the repository, mode 0600, holding the secret of brain-assist's `finance-notify` route, i.e. `PUSH_ROUTE_SECRET_FINANCE_NOTIFY` or `finance-notify` in `PUSH_ROUTE_SECRETS_FILE`; **never** brain-assist's internal token, which also opens erase and export). The route is notify-only: it accepts a person, a title, a body and a severity and nothing else. Without them the job still
runs and logs `notify: not configured`; alarms stay pending.

## Reading the state

* `GET /app/view/v1/native/sync/status` (identity header, the view flag): the caller's own connections: bank label, state, last success,
  last result and error **class**, failure streak, next run, consent end, days left. Another person's row is never returned; no provider
  session id, account number or bank text is in it.
* `GET /app/view/v1/native/sync/health`: `ok`, `reason` (`ok`, `no_connections`, `never_ran`, `pass_stale`, `connections_overdue`),
  last pass time, counts of connections, overdue and failing ones. Same data from the host: `... syncjob health` (exit code 0/1).

Healthy = the last pass ended within two intervals plus an hour and no connection is more than two intervals late. Point your uptime monitor at
the host command, or at the route with a service identity.

## Logs

One line per connection: an opaque 8-character ref of the person and of the connection, the result code and the streak. Never an amount,
a description, a bank's error text, an account number or a name. To map a ref to a person, hash with the same function offline
(`syncjob.ref`) over the people you know.

## Failure runbook

| Symptom | Likely cause | What to do |
|---|---|---|
| `health` says `never_ran` / `pass_stale` | cron line missing, container renamed, flock stuck | `docker ps`, run the line by hand with `--dry-run`, check `/tmp/finance-syncjob.lock` is not held by a dead process |
| `last_error_class=consent_expired` | the bank consent ended | the person links the bank again from the app (a renewal is a NEW session with new account ids: follow the renewal drill in `finance-cron.md`) |
| `rate_limited` | the bank answered 429; the guard blocked the connection | nothing: `next_run_at` waits for the block; do not use `--force` |
| `provider_unconfigured` | provider credentials or `FINANCE_BANK_PROVIDER` files missing | fix the provider's credential files, then `run --connection C` |
| `provider_error`, streak >= 3 | the bank or the provider is failing | check the provider's status page; `run --dry-run`; one `run --connection C` after the fix |
| `ledger_unavailable` / `raw_ledger` | the call ledger or the raw ledger database is down | restore the database; no bank call is made meanwhile (fails closed) |
| alarms never arrive, log says `notify: ...` | brain-assist unreachable, or the route secret is wrong or not set (HTTP 401/403) | check `FINANCE_NOTIFY_URL`, the token file, the container network |

Rollback: stop the cron line; `native.sync` keeps working on its own. The tables are `finance.sync_status`, `finance.sync_alarm`,
`finance.sync_pass` (`schema_syncjob_rollback.sql` drops them; no bank data is in them).
