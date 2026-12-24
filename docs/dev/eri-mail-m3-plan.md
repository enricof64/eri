<!-- SPDX-License-Identifier: MPL-2.0 -->
# ERI Mail M3: real time and sync quality, plan

Roadmap row M3 (`docs/design/2026-12-eri-mail-roadmap.md` §7). This is the plan for the server part; it lists what already
exists so nothing is rebuilt, and the four slices that are delivered as separate pull requests. Everything new is off by default
and runs on invented data in tests; nothing here touches a real mailbox.

## What is already merged (read before this plan)

- **Backend contract** (`assist/mailclient/backend.py`): `changes(since) -> Changes(cursor, added, updated, removed, reset)`;
  `caps` tell the sync what a provider can do (`meta_by_id`, `id_listing`). The IMAP adapter's `changes` watches the INBOX only and
  its cursor is `{uv, next}` (UIDVALIDITY, UIDNEXT): new mail by UID, a UIDVALIDITY change is `reset`. Flag changes and removals
  are found by the service with a diff of ids (`_prune`), because plain IMAP gave no feed.
- **Sync** (`service.py`): `sync(box)` -> `_sync_inbox`; a `reset` lists the window again and forgets only what the whole listing
  proves missing; gaps (`sync_gaps`, `gap_reasons`) and `last_errors` are kept in the mailbox state and retried by the worker
  (`sync_retry_due`). `version` in the store state bumps on every real change.
- **Gmail API** (`gmail_api.py`, `adapters/gmail.py`): `history_list` from the stored `historyId`, 404 -> `HistoryGone` ->
  `reset`; retry with jitter and `Retry-After`, a shared cool-down per client. **Missing:** a per-account unit budget (quota is
  6 000 units/min/user: `messages.get` 20, `history.list` 2, `messages.list` 5).
- **Worker** (`worker.py`): `python -m assist.mailclient.worker`, `MAIL_WORKER=external` in the chat process. **Missing:** a
  compose service (the docs say "add one yourself").
- **Conformance** (`tests/test_mail_backend_contract.py`, kit over the Gmail, IMAP, JMAP fakes and an optional real Stalwart) and
  the fake IMAP server `tests/_mailfakes.py::FakeImap` with its "malice knobs" (`fail_uids`, `drop_on_fetch`,
  `uv_bump_after_status`, ...). The knobs are the extension point for this plan.
- **Not there:** IMAP IDLE / CONDSTORE / QRESYNC, any `/events` stream, `new_mail` notifications, FTS over bodies, a
  compose service for the worker.

## Slices (one branch, one PR each, sequential from `origin/main`)

1. **IMAP IDLE + CONDSTORE/QRESYNC** (adapter only). Capability probe (`CAPABILITY`); `STATUS ... HIGHESTMODSEQ`; cursor gains
   `ms` (HIGHESTMODSEQ) and stays readable from the old `{uv, next}`. With CONDSTORE `changes` returns flag changes as `updated`
   (`UID FETCH 1:* (FLAGS) (CHANGEDSINCE n)`); with QRESYNC removals as `removed` (`VANISHED`); without them the existing diff
   still runs (nothing breaks on a server that offers neither). `idle_wait(timeout)` on its own connection, capped under 29
   minutes, returns whether something changed; reconnect with jittered exponential backoff; UIDVALIDITY change stays `reset`, and
   the ids already stored are re-matched by Message-ID, not downloaded again. The guard learns IDLE/DONE and the HIGHESTMODSEQ and
   CHANGEDSINCE forms and nothing else. `FakeImap` gains `caps`, `modseq`, idle events and `idle_drop` knobs.
2. **Gmail history reconciliation + unit budget.** A per-account budget (token bucket of units/min, default well under the
   quota) charged by operation; when it is dry the call waits or, for a bulk scan, stops with what it has and says
   `quota_reached`. History: a start id older than Google keeps (404) is a `reset` that re-lists ids and fetches **only the ids
   the store does not know**; history pages are bounded; a reset never clears stored rows unless the listing was whole.
3. **`/events` SSE + `new_mail` through `notify()`.** Cross-process by design (worker and chat process are different): sync appends
   counts-only rows to an `event` table in each mailbox's `meta.db`; `GET /v1/mail/events` tails the person's mailboxes with
   `Last-Event-ID`. `new_mail` notifies once per message (`dedupe_key`), with no subject or sender by default, and mail quiet hours
   hold the notification (the stream is not affected). A watcher in the worker uses IDLE where offered, polls otherwise.
4. **The worker as an opt-in compose service**, a healthcheck (a heartbeat the worker writes), env rows and the operator doc.

Not in these four (left in the roadmap row): FTS over bodies for `full`, the real 10k backfill measurement (needs the owner's
mailbox), and the remaining resync paths for JMAP (`cannotCalculateChanges`).

## Status

- **Slice 1 built** (`adapters/imap.py`): the capability probe is cached per connection; the cursor is `{uv, next, ms}` and an old
  `{uv, next}` cursor is read as before; CONDSTORE gives `updated` (flags changed elsewhere), QRESYNC gives `removed`
  (`VANISHED (EARLIER)`) after `ENABLE QRESYNC`; more than `MAX_CHANGED` (500) changes at once is a `reset`; a UIDVALIDITY
  change is a `reset`. The plain-IMAP id diff (`_prune`) still runs in the service as the safety net, so a server that lies
  about QRESYNC loses nothing. `idle_supported()` / `idle_wait(seconds)` run on the adapter's own connection (never the shared
  one), wait at most 25 minutes, and a broken connection is dropped and reported as `mail.unreachable`; `reconnect_delay(n, rand)`
  is the jittered backoff the watcher (slice 3) uses. Gmail over IMAP never idles (one connection under Google's cap). The
  guard learned two fetch forms (`(UID FLAGS) (CHANGEDSINCE n [VANISHED])`), `HIGHESTMODSEQ` in STATUS, `ENABLE` of
  CONDSTORE/QRESYNC only, and IDLE/DONE; the source scan for write verbs still passes. The fake server has "sync knobs"
  (`caps_extra`, `change_flags`, `expunge_msg`, `idle_events`, `idle_drop`), all off by default.
- **Slice 2 built.** `gmail_api.UnitBudget`: a token bucket per `(user, account)` at module level (every client of one account
  in a process shares it; the worker and the chat process are two processes, so the default `GMAIL_UNITS_PER_MIN=3000` keeps each
  under half of the 6 000 a user gets; `0` turns the budget off, the test suite does). Every request is charged before it is sent
  (`list` 5, `get` 20, `get` full or raw 60, `attachment` 5, `thread` 10, `history` 2, `labels` and `profile` 1); an empty
  budget waits for the refill up to `GMAIL_UNIT_WAIT_S` (30), longer than that is a `RateLimited` (`mail.rate_limited`) with
  nothing sent, counted as `budget`/`unit_budget` in `last_errors`. A stale history id (404) is a reset that no longer re-reads
  the window: `GmailAdapter.list_ids` lists ids only, `_reconcile` reads the metadata of the ids the store lacks, and the unread
  and starred state of the ones it holds comes from two more id listings. Labels other than those two, on a message the store
  already holds, are refreshed the next time that message changes (a deliberate saving: 20 units each). Gmail over IMAP keeps
  its own reset path (`GmailImapOrRest` has no `list_ids`).
- **Slice 3 built.** `mailclient/events.py`: a counts-only `event` table in each mailbox's `meta.db` (cut to the newest 200 rows),
  written by the sync (`new_mail`, `changed` when the store's version moved, `needs_reauth` once per transition), tailed by
  `GET /v1/mail/events` (`routes_events.py`: person-only, 404 unless `MAIL_EVENTS_ENABLED`, `Last-Event-ID` carries one cursor per
  mailbox, a heartbeat comment every 15 s, `X-Accel-Buffering: no`). The stream is a plain async generator with injectable sleep
  and clock, so tests bound it. `new_mail` counts only unread, not-own, recent Inbox messages of an INCREMENTAL pass, so a first
  fill, a reset re-listing or a backfill never pushes. The push goes through `notify()` (category `message`, dedupe key per event,
  no subject or sender), held in the person's quiet hours (read from the digest settings; `notify_policy` itself is untouched) and
  sent as one summary afterwards. `mailclient/watch.py`: one task per synced mailbox in the worker, IDLE where offered, polling
  otherwise, jittered backoff, at least 2 s between two syncs of one mailbox; `MAIL_WATCH_ENABLED`.
- **Slice 4 built.** The compose service `mail-worker` (profile `mail-worker`, so it only starts when the operator asks): the
  brain-assist image running `python -m assist.mailclient.worker`, the same env file, `brain-assist-data:/data`, no port, the
  same store and key mounts as brain-assist (the operator's overlay), `MAIL_WATCH_ENABLED` and `MAIL_EVENTS_ENABLED` on for it.
  The healthcheck reads a heartbeat file touched every 30 s by a task of its own, so an hours-long backfill does not make it look
  dead. `brain-assist` does not default to `MAIL_WORKER=external`: without the profile the chat process keeps running backfills.
  Operator steps and rollback: docs/operate/mail-client.md, «The mail worker».
- **Not in this change (left in the roadmap row):** FTS over message bodies for `full` mailboxes, the 10k-message real-mailbox
  backfill measurement (needs the owner's mailbox), the JMAP resync path (`cannotCalculateChanges`), the `job` event with
  progress, Gmail over IMAP idling and its own reconcile, per-mailbox notification settings (M4), and anything against a real
  server: every figure above is verified only against fake servers.
