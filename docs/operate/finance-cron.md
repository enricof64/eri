# ERI Finance: the host jobs, in one place (entry points, order, what each one may call)

The finance-agent container has no scheduler of its own. Everything unattended is one `docker exec` from the **host's cron**. Absolute python path and a minimal `PATH`
(the host cron has none): the examples use `/usr/local/bin/python3` and a container named `finance-agent`; use yours. Every job is idempotent, exits 0 when its
feature flag is off ("nothing to do") and is safe to run twice. None of them sends a PSU header, ever (SPEC §932).

> Container name: no compose file sets `container_name`, so the repo's stack names it `second_brain-finance-agent-1` (project `second_brain`). `finance-agent` below is the name on the reference install; use yours (`docker ps`), or `docker compose exec -T finance-agent` from the stack folder.

| Order | Job | Command (after `docker exec finance-agent /usr/local/bin/python3 -m`) | Needs | Calls out? |
|---|---|---|---|---|
| 1a | Scheduled bank sync (status per connection, backoff, consent alarms; see `finance-sync-job.md`) | `finance_agent.native.syncjob run` (`--dry-run`, `--person`, `--connection`, `--force`; also `health`, `status`) | `FINANCE_NATIVE_ENABLED`, the call ledger | the bank, within the per-connection budget |
| 1 | Bank sync | `finance_agent.native.sync` (`--dry-run`, `--person`, `--connection`) | `FINANCE_NATIVE_ENABLED`, the call ledger | the bank, within the per-connection budget |
| 1b | Raw ledger to native store (copy, attach, never delete; `finance-derive.md`) | `finance_agent.native.derive {preview,apply}` | `FINANCE_DERIVE_ENABLED`, `FINANCE_RAW_ENABLED`, the raw key file | no |
| 2 | History import (once, per account, before the boundary date) | `finance_agent.native.history {check,accounts,alias,preview,commit,parity}` | `FINANCE_NATIVE_ENABLED`, a read-only DSN file for the legacy table | no (reads the legacy table) |
| 3 | Native to wrapper feed | `finance_agent.native.legacy_feed run [--dry-run] [--person P]`, `grant` / `revoke` / `export --out FILE` | `FINANCE_LEGACY_FEED`; the Wealthfolio push also `FINANCE_LEGACY_FEED_WF_PUSH` and a stored per-person grant | the person's Wealthfolio, only with the push flag and the grant |
| 4 | Portfolio prices and FX | `finance_agent.native.portfolio.cli sync --person P [--dry-run] [--max-requests N]` | `FINANCE_PORTFOLIO_ENABLED` | the opt-in price providers, within their daily caps |
| 5 | Portfolio parity against Wealthfolio (daily, `--record`; ready-made host script `scripts/finance-portfolio-parity.sh`, see `finance-portfolio.md`) | `finance_agent.native.portfolio.parity` | `FINANCE_PORTFOLIO_ENABLED` | the person's Wealthfolio (read only) |
| 6 | Session adoption (one-off) | `finance_agent.native.adopt --person P --session-id S [--one-fetch-per-day] [--one-session-per-user]` | the provider's credential files | one counted `GET /sessions/{id}` |
| 6b | Call policy of a connection | `finance_agent.native.policy list\|set\|reset --person P [--connection ID] [--apply]` | the local store | none (dry run unless `--apply`) |

## Suggested order and timing

* **Sync first, once a day**, at a time that does not collide with any other consumer of the same bank session (the budget guard makes a second run the same day a no-op,
  but the bank's own allowance is shared). Run the jobs that read the synced data **after** it, in the order of the table: feed, prices, then (if you use it) the plan's
  transfer matcher (`finance_agent.plan.run match`, see `docs/operate/finance-plan.md`). The sync job already runs `finance_agent.plan.run link` itself after a pass that synced something (own-account transfers, counts only); run it by hand with `--horizon-days 400` to backfill.
* Take the table's step 2 and 6 as **operator actions**, not cron lines: they are phases of the cutover runbook (`docs/operate/finance-cutover.md`), run by a person
  who reads the preview first.
* One crontab line per job, each with its own `flock` so a slow run never overlaps the next, and a log that never contains an amount or a description (the jobs
  print counts and opaque ids only):

```
17 6 * * *  /usr/bin/flock -n /tmp/finance-sync.lock docker exec finance-agent /usr/local/bin/python3 -m finance_agent.native.sync
37 6 * * *  /usr/bin/flock -n /tmp/finance-feed.lock docker exec finance-agent /usr/local/bin/python3 -m finance_agent.native.legacy_feed run
```

## Scope file entries that have a native twin

The scope file (`FINANCE_SCOPES_FILE`) may still list the legacy (wrapper) accounts of a person who now has the native twins. The account alias table
(`finance.account_alias`, written by the history import) maps each wrapper id to its native id. When a person sees **both** ids, the wrapper id is left out of that
person's account list for every screen and tool, because the same movements under two account ids would be counted twice. Nothing is deleted: the entry stays in the file.

* The rule is per person: a wrapper id is dropped only for someone who also sees its native twin. A joint wrapper account whose twin is held by one person stays visible to the other.
* It fails closed: when the alias table cannot be read, nothing is dropped.
* What the operator changes: for a cleaner file, remove the aliased wrapper ids of people in native mode from the scope file once their native accounts are filled. Leave `FINANCE_LEGACY_FEED` unset (the frozen legacy table is then not read for those ids at all); turn it on only for people who stay in wrapper mode.

## Before you rely on a job

1. Run it with `--dry-run` (sync, legacy_feed, portfolio sync support it): it prints what it would do and does nothing.
2. Check `native_status` in chat or `/status`: the connection states, the consent end and today's call budget are there (counts and dates only).
3. A job that cannot reach its database or ledger **fails closed**: no bank call, no write, a non-zero exit and one line saying which part is down.

## The renewal drill (before retiring any other consumer of a bank session)

A renewed consent is a **new session with new account ids**. Rehearse it once, on the account you migrated first:

1. Turn the other consumer of that session off *first*: on a bank that allows one session per user a new authorisation expires the old one, and `ensure_new_consent_allowed`
   refuses a new authorisation for a bank flagged one-session.
2. Start the new link from the card (never from a job). After the consent, list the new accounts: each carries the bank's identification hash that the call ledger
   kept at adoption; match old to new accounts by that hash, not by name.
3. Run `sync --dry-run` and confirm the planned calls are within the policy of the new connection; then one real run; then check that no movement is duplicated (the
   history before the boundary date and the feed after it are disjoint by construction).
4. Only then archive the old connection. The tooling for step 2 is by hand today: a helper that prints the old-to-new mapping is not built (it would need one counted
   bank call to read the new session).

## Budget day and ledger outage

* The daily call budget counts on the bank's calendar day, not on the UTC day: `FINANCE_BUDGET_TZ` (default `Europe/Paris`). A run just after local midnight and the morning run are the same budget day, so a 1-call-per-day bank is not asked twice. The "again after" time the status shows is the start of the next budget day. After deploying, the first local-midnight hour may count one call against the new day; this is harmless.
* When the raw ledger is on but its store cannot start, the sync job and the CLI stop before any bank call, print `error: raw ledger: ...`, and the job exits 1 with `failed=1` so the cron alerts. An unattended pass never runs without the ledger.
