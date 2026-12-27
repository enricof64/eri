# ERI Mail core in Rust (`eri-mail`)

The owner chose option B (2026-12-23): Rust owns the mail store and `/v1/mail`; Python stays for the AI only (triage, summaries, drafts,
agent tools), reading and writing through HTTP. Evaluation and the G1 gate: `_plans/audit-20261219/eri-mail-rust-eval-20261223.md`,
`eri-mail-rust-g1-20261223.md`. The HTTP contract and the golden fixtures are `docs/dev/eri-mail-core-contract.md` and
`shared/mail-golden/` (written by the M2a work; `materialise.py` is only an optional cross-check).

## State of this slice

| Piece | State |
|---|---|
| `crates/eri-mail-core` | crypto of the store format v1 (byte for byte that of `mailclient/crypto.py`), read-only store at schema v2, conversation list, hydrate, counts, one conversation, unified merge with cursors, **search** (query parser, FTS5 over the attached `fts.db`, BM25 x recency, keyset paging, highlights), sender pins |
| `bins/eri-mail` (bin `eri-mail serve`) | `/v1/mail/inbox`, `/inbox/counts`, `/search`, `/conversations/{mailbox}/{cid}`, `GET|PUT /senders/categories`, `/health` |
| writer | store creation, `upsert` with conversation grouping, `conv` maintenance, FTS index, schema migrations (invented copies only): in the library, not in `serve` |
| not yet (in the mail store core) | sync adapters (IMAP/Gmail/JMAP), semantic search, `live` mailbox mode, the writer behind HTTP. The outbox and the rate limits exist, in the separate send crate (see [Sending](#sending-crateseri-mail-send-m5)) |
| golden | `bins/eri-mail/tests/golden.rs` replays all 54 steps of `shared/mail-golden/expected.json` over HTTP: 54 pass. It works on a copy of the fixture stores because the pin steps write. |

The only write is the sender pin, behind `ERI_MAIL_PIN_WRITES` (off by default; off answers `403 mail.writes_disabled`). Python writes the same store, so turn it on only when Python no longer pins: one DML statement (`INSERT ... ON CONFLICT` / `DELETE`) on the existing `sender_pref` table through a
separate read-write connection. There is no DDL against a mailbox store in this slice (the outbox has its own `outbox.db`, created by the send crate, see below); the stores are otherwise opened `SQLITE_OPEN_READ_ONLY`
and `fts.db` is attached `mode=ro`.

The golden stores are now built **by the Rust writer** inside the test (`eri_mail_core::fixture::build_golden_stores` from
`shared/mail-golden/dataset.json`, into a temp dir); the missing-fixture case is a failure, not a skip. The Rust CI job
(`tests.yml`, `cargo test --locked --workspace`) therefore runs the golden replay for real, and `shared/*-golden` is already in its
path filter. The Python oracle stays as an optional local cross-check (`tests/materialise.sh <dir>`, then
`ERI_MAIL_GOLDEN_STORE=<dir>`): both kinds of store give 54/54.

The writer (`writer.rs`) is a statement-for-statement port of `MailStore.upsert` / `_refresh_conv` / `_index` and of `threads.py`
(grouping by `ckey`: the code is the oracle, so on a merge the smallest key survives, as contract §3 says; the module docstring of
`threads.py` says "older first message" and is stale). The oracle's grouping tests are ported (`tests/grouping.rs`: every arrival
order, merge, Gmail trust, the subject fallback with its window and shared correspondent, the owner's reply in Sent) plus a
`proptest` property: random forests group identically in any arrival order and equal the components of the parent forest.

## Schema and migrations (the DDL exception, in code)

`schema.rs` holds the DDL and the migrations (1 base, 2 conversations), ported from `store.py` and `brain_core/sqlite_migrate.py`:
all missing migrations in one `BEGIN IMMEDIATE` transaction with the `PRAGMA user_version` bump, the expected-columns check before
the commit, idempotent statements; a failure rolls back the added columns and the version. Guards:

- `eri-mail serve` and `ReadStore` never migrate and refuse a store below v2.
- `migrate_store` is a library function only (no CLI, no serve path) and **refuses any store without an `INVENTED-COPY` marker file**,
  which only fixtures and tests create. A real store never has it, so real stores cannot be migrated by this code until that guard is
  removed in a reviewed change, after the owner's go.
- `Writer::create` does not bypass it: an existing store below the latest schema (or without a data key for the mailbox) is refused, only a brand-new database is created at v2. The fixture builder is behind the `fixtures` feature, enabled only from the server's dev-dependencies.
- It takes a backup first with `VACUUM INTO` (a WAL database copied as a plain file would miss the `-wal` content) and copies
  `keys.json`; no backup, no migration.
- **`auto_vacuum=INCREMENTAL`**: both writers (`Writer::create`, `MailStore`) set it before the first table of a brand-new `meta.db` and `fts.db`, so freed
  pages CAN be given back (`PRAGMA incremental_vacuum`). The Python store calls it, bounded, after a deletion when `MAIL_STORE_RECLAIM_PAGES` is set (off by default; `MailStore.reclaim`); the Rust writer does not yet. Otherwise the file
  only shrinks when `maint vacuum <store-dir> --reclaim-only` is run. (Both need `executescript`: a plain `execute` of the pragma steps it once and frees ONE page.) Existing stores are NOT converted by opening them: SQLite needs a full `VACUUM`
  (about the file size again in free disk, exclusive lock). The opt-in command is `python -m assist.mailclient.maint vacuum <store-dir>` (dry run;
  `--yes` applies, `--reclaim-only` only frees pages of an already incremental store). Stop the service and take a backup first. The Rust library has
  `schema::enable_incremental_vacuum`, invented copies only like `migrate_store`.
- Checked against the oracle on a copy of an invented 20,000-message v1 store: the Rust migration and the Python one give identical
  `conv`, `conv_ctr` and `ckey` contents, and the Python `MailStore` opens the Rust-migrated copy at v2 without migrating again
  (`tests/migrate.rs`, `--ignored`, by hand).

## Sending (`crates/eri-mail-send`, M5)

Contract: `docs/dev/eri-mail-send-contract.md`. The crate lives inside `eri-mail` (port 8799, no new port): `send_wiring.rs` mounts
`/v1/mail/outbox/mailboxes/{m}/cards`, `/v1/mail/outbox/cards/{id}` (`/send`, `/undo`, `/cancel`, each with the card's nonce) and `/v1/mail/outbox/status` (the prefix keeps clear of the Python `/v1/mail/cards/*` routes of SPEC 263 until cut-over) only when
`ERI_MAIL_SEND_DIR` is set, and starts the scheduler loop (one pass every 5 s).

| Piece | State |
|---|---|
| `Sender` trait, outcome table (`not_sent` vs `unknown`), person proof | done |
| SMTP sender (EHLO, STARTTLS and implicit TLS through rustls with the `ring` provider and the web PKI roots, AUTH PLAIN and XOAUTH2 with a caller-supplied token, dot-stuffing, SIZE) | done; tested against a scripted server on loopback, plain and TLS (private CA, untrusted CA, wrong name). `aws-lc` was not chosen: its build brings OpenSSL-licensed code that `deny.toml` does not allow; `ring` is `Apache-2.0 AND ISC` and passes. The price: no post-quantum key exchange yet (upstream marks `ring::default_provider` deprecated for that reason) |
| Gmail API sender | trait impl and tests against a fake HTTP and fake tokens; no real HTTP client yet (after the per-message 403 work) |
| Outbox (own `outbox.db`, sealed payloads, idempotency claims, limits, audit with opaque refs) | done; new file, no DDL on any mailbox store |
| Undo window 5-30 s per mailbox, send later (IANA zone, DST), retry with backoff 1/5/15/60/60 min, `unknown` resolution through `find_sent`, restart recovery | done |
| Kill switch (`ERI_MAIL_SEND=off`), dry run, per-person/recipient/provider limits | done |
| `Engine::send_prepared` for other services (calendar invitations): one message, one idempotency key, the caller's allow-list must cover the envelope and every recipient header | done |
| Drafts sync, snooze, compose/reply prefill, attachment scan gate, IMAP Sent copy, the real connector registry behind `ERI_MAIL_SEND_MAILBOXES_FILE` | not yet |

The 11 golden cases of the contract are tests in `crates/eri-mail-send/src/tests/`. Not verified against a real SMTP server or Gmail.

## Port

`eri-mail` listens on **8799** (`ERI_MAIL_LISTEN`, default `127.0.0.1:8799`). 8798 is taken by `eri-finance-engine` and
`eri-finance-match`; 8795 and 8797 are used elsewhere in this repository. 8799 was free in the repository, in the host's compose
projects and in `ss -ltn` on 2026-12-23. Re-check before the first compose entry.

## The exception to "Rust never runs DDL" (approved 2026-12-23)

Scope: **only** the per-mailbox SQLite stores of ERI Mail (`meta.db`, `fts.db`). Everything else (Postgres, every other SQLite) keeps the
rule of `rust.md`.

1. The schema of those stores belongs to `eri-mail-core`: versioned migrations on `PRAGMA user_version`, **one-way** (no down
   migrations), each one in a single transaction together with the version bump.
2. Before the **first** migration of a **real** store, `eri-mail` copies the store (`meta.db`, `fts.db`, `keys.json`) next to it and keeps
   the copy until the next successful start; no copy, no migration.
3. A reader refuses a store whose version is **below** what it needs (`store_unavailable`) and never migrates it; migrating is an explicit
   step of the writer process, never a side effect of a GET.
4. The migration numbers continue the Python ones (1 base, 2 conversations) and the format stays readable by the Python oracle until the
   Python store is removed.
5. **No DDL against any real mailbox until the core is reviewed and the owner gives the go for the real stores.** Until then everything runs
   on invented copies. The mailbox stores are opened with `SQLITE_OPEN_READ_ONLY` and nothing here runs DDL on one; the only DDL that runs is on invented copies in tests and on the outbox's own `outbox.db`.

## Trust and deployment

- **Caller identity is the signed actor** (`eri-actorsig`, the same contract and shape as `eri-pim`, `bins/eri-mail/src/actorauth.rs`). The
  Brain side resolves the caller, signs it with a secret both share (`ERI_MAIL_ACTOR_SECRET` or `_FILE`, at least 32 bytes) and sends
  `X-ERI-Actor`, `-Ts`, `-Sig` and `X-Request-Id`. The service verifies the signature (method, path as sent, time +-30 s, request id,
  actor), refuses a repeated signature, and then OVERWRITES `X-ERI-Person` / `X-ERI-Actor-Kind` with what the signature vouches for, so the
  routes never see a header the caller wrote. No signature = `403 mail.actor_required`, whatever headers come with it. No secret with the
  flag on = the process refuses to start: there is no unsigned mode. `/health` is the only open path.
- On top of the signature the service keeps the "person only" rule of the Python reference: a service credential, a work space, an admin,
  an impersonation, the LAN break-glass identity or an anonymous caller is `403 mail.person_only` even when signed. What the actor cannot
  tell (an agent holding the person's own device token looks like the person) is the signer's job: it must apply `require_person` before
  it signs a `/v1/mail` request. **Nothing signs for this service yet**: brain-assist does not call it, so deploying it changes no behaviour.
- Query and body are not part of the signature: keep the port on a private network (no published port, no reverse-proxy route).
- **Deployable behind flags.** Image `eri-mail` (`rust/bins/eri-mail/Dockerfile`, a static binary in `scratch`, uid 10001, entry in
  `.github/images.json`, smoke test in `image-smoke.sh`), compose profile `mail-core` in `docker-compose.yml` (off by default). With
  `ERI_MAIL_ENABLED` unset the container reads no store, key or secret and serves only `/health` and `404 mail.disabled`. `eri-mail health`
  is the container HEALTHCHECK. `/health` answers `{"status","service","enabled","pin_writes"}` and nothing about people or paths.
- Variables: `ERI_MAIL_LISTEN`, `ERI_MAIL_ENABLED`, `ERI_MAIL_ACTOR_SECRET[_FILE]`, `ERI_MAIL_STORE_DIR`, `ERI_MAIL_KEY_FILE`,
  `ERI_MAIL_MAILBOXES_FILE`, `ERI_MAIL_PIN_WRITES`; sending (off unless `ERI_MAIL_SEND_DIR` is set): `ERI_MAIL_SEND_DIR`,
  `ERI_MAIL_SEND_KEY_FILE` (64 hex characters, never panics on other text), `ERI_MAIL_SEND_MAILBOXES_FILE`, `ERI_MAIL_SEND` (`off`|`dry_run`|`live`).
  An `smtp` block that names a `pass_env` which is unset or empty, or `tls: plain` for a non-loopback host, makes the start fail.
- `tests/send_rehearsal.rs` rehearses steps 3-7 and 10 of the real-provider checklist (`docs/operate/mail-client.md`) through the deployed shape
  (config files, signed HTTP, the real SMTP sender) against a fake SMTP server with invented data. It cannot show what a real provider does.
- Cut-over gaps closed (this section replaces the earlier "still open" list):
  - Sender pins are written in ONE `BEGIN IMMEDIATE` transaction per store, all opened (and the pin applied) before the first `COMMIT`: a store that is locked or fails leaves no pin anywhere (`tests/pin_atomic.rs`). SQLite has no commit across files, so a crash BETWEEN two `COMMIT`s can leave the pin on a subset; the write is idempotent and repeating the request completes it.
  - The HTTP idempotency record is a claim: one `BEGIN IMMEDIATE` transaction prunes rows older than 24 h, then reads the key and inserts a pending row (empty answer). A concurrent request with the same key answers `409 mail.in_progress` (a claim older than 120 s is taken over: a crash left it); a failed call releases the key; the answer replaces the pending row when the call succeeds.
  - Rate limits: the state change and every bucket (person, provider, each recipient) are ONE transaction: the conditional update first (a lost race is `409 mail.state` and consumes nothing), then all buckets are counted and only then recorded. A refusal rolls the state change back, so a refused send leaves neither a half-consumed bucket nor a changed card.
  - The key file is refused when its mode gives any access to "other" (`mode & 0o007`), as `crypto.load_master` does (`ERI_MAIL_KEY_FILE`; the send key file follows the same rule).
  - Mailbox `mode`: a chip in `mailboxes.json` may carry `"mode"`; `index` (default) and `full` read the store, anything else (`live`) is listed with `included:false, reason:"live"` and never read, as `unified.mailboxes_of` does (golden steps `inbox_live_mode_mailbox`, `search_live_mode_mailbox`). The oracle's archive-from-a-file kind (always `full`) is not in the chip table yet.
  - `att.db` and the filing state are CARRIED BY STAYING IN PLACE: the Rust writer only touches `meta.db`/`fts.db` (and `state`), never deletes a message and never opens `att.db`, `filing.db` or the person's `filing.json` (`tests/carry.rs`). A cut-over therefore keeps the same directories and these three keep working for the Python surfaces that read them. Not carried (dropped, and it is documented, not silent): the Rust reader does not search `att.db` (`attachment:` stays a Python-store operator) and Rust serves no filing proposals. Filing proposals and learned rules are derived from the person's choices, not from mail, so even losing them loses no mail.
- Still open before cut-over: a run against a real provider (`docs/operate/mail-client.md`), the person -> chips table from the Brain API instead of `mailboxes.json`, and the Rust side of the mail -> PIM hand-off `POST /v1/pim/sched/inbound` (a contract only: PIM is owned elsewhere).

- The person -> mailbox chips come from `mailboxes.json` (`ERI_MAIL_MAILBOXES_FILE`), until the Brain API provides them.
- Logs carry no mail text, address or query; errors carry stable `mail.*` codes.

## Known gaps

- Filing proposals (SPEC §941.3.8) are Python-only too: `filing.db` (sealed proposals) sits in the mailbox directory and `filing.json` (hints and learned rules, by folder id) in the person's directory; a Rust cut-over carries them or drops them (they are derived from the person's choices, not mail).

- Attachment text (SPEC §941.3.7) lives in the per-mailbox `att.db`, written and searched by the Python store only. The Rust reader does not search it (`attachment:` is a Python-store operator for now) and the Rust writer neither creates nor deletes it: a Rust cut-over of the store must carry `att.db` (its removal paths are in `store.py`: `remove`, `delete_all`, `att_disable`).

- A search index (`fts.db`) from before M2a has no `rcpt` column. Both writers drop it (derived data) and set `fts_rcpt=0`; the status shows `index.state = "rebuilding"` (and the reader reports `recipients_not_indexed` for `to:`) until the oracle's `reindex` has filled it. The Python store refills it on its own: every successful sync runs `reindex(limit=5000)` while the state is `rebuilding` or `behind` (`REINDEX_PER_SYNC`, commits every 500 rows, `fts_rcpt` flips to `1` only when no message is left without a row), and `POST /v1/mail/mailboxes/{id}/reindex` runs the whole refill at once (counts only: `{added, search}`). Before this nothing called `reindex`, so a store whose index the schema 2 change had dropped stayed without search rows. On a large archive allow time for the route; check the result with the archive status (`fts_missing` = 0), not the response alone. `FTS_SCHEMA` (store.py) is the version this code writes; `status.index = {state: off|rebuilding|ready, schema}` (`index_state(detail=True)` adds `behind` and `missing`, for the archive view only: the plain status is polled on every list).
- `threads.py`'s module docstring says the conversation with the older first message keeps its key on a merge; the code (and contract §3) keep the smallest key. The Rust port follows the code.

## JMAP (M8, first part)

The read adapter and the submission sender exist as library code and are **not wired to any mailbox** (no flag, no config reads them).

- Read: `brain-assist/assist/mailclient/adapters/jmap.py`, a `MailBackend` like the Gmail and IMAP adapters, and a third kit of the shared suite (`tests/test_mail_backend_contract.py`). It only issues `Mailbox|Email|Thread|Identity` `get`, `query`, `changes`; any other method name raises before the request leaves. The server's URLs must share the origin of the session URL, redirects are not followed, plain HTTP needs `allow_http` (loopback tests).
- Push: `JmapAdapter.watch()` reads the EventSource stream and yields the changed states; the caller then runs `changes()`. Measured on the in-repo server (`tests/_jmapfake.py`, real HTTP on loopback): a few milliseconds from the change to the adapter; the acceptance bound is 5 s. That says nothing about a real server or network.
- Submission: `crates/eri-mail-send/src/jmap.rs`, a `Sender` (`kind "jmap"`) behind an HTTP trait, fake-tested like the Gmail sender: upload, `Email/import` into Drafts, `EmailSubmission/set` with the identity that matches the From address, then out of Drafts into Sent. A lost answer on the last request is `unknown`. A failed submission leaves its draft in Drafts.
- Mailbox switch (off by default): a connector mailbox row with `protocol: jmap` and `jmap_url` (+ `jmap_token`, else the row's password) is read through JMAP only when the operator sets `MAIL_JMAP_ENABLED=1`; otherwise it stays on IMAP. A JMAP mailbox has a writer (`write/jmap.py`, an own allow-list of exactly `Email/set` update: flags, moves, labels; ids are stable so a move reports no new id), so the organising actions go through the same ledger as the other providers; it is tested on the in-repo JMAP test server, not yet against a real one. Known gap (found against Stalwart): the adapter only speaks `Authorization: Bearer`, and Stalwart answers 401 to an account password used that way, so a Stalwart row without a `jmap_token` (an API key) ends in `needs_reauth`; Basic authentication is not implemented. Stalwart also builds its session URLs from its configured hostname: if that differs from the host in `jmap_url`, the same-origin rule refuses the session (set the server's hostname to the public one).
- CI servers, two: (1) the in-repo fake (`tests/_jmapfake.py`), real HTTP on loopback, in the normal Python job; (2) a REAL Stalwart Mail (`stalwartlabs/stalwart`, pinned by digest in `tests/jmap_real/stalwart.sh`) in its own workflow, `.github/workflows/mail-jmap-real.yml`. It runs the shared suite (kit `jmap-real`) and `tests/test_mail_jmap_real.py` (threads, identities, bodies, attachments, push). Stalwart is AGPL-3.0: a separate container used only as a test fixture, never linked or shipped, so it does not change this repository's licence. The earlier "no acceptable image" reasoning (2026-12) is withdrawn: Stalwart does serve EventSource (`urn:ietf:params:jmap:core` §7.3) and is verified here. Domain, account and API key are invented and generated per run. To run it by hand: `JMAP_PUBLISH=1 bash brain-assist/tests/jmap_real/stalwart.sh up` (prints `ERI_JMAP_REAL_URL` / `ERI_JMAP_REAL_KEY`), export both, run the two test files, `... down`. The workflow was green twice in a row (`continue-on-error: false`) but is NOT in the "Checks result" gate until it has also been green on main.
- What a real server taught us (Stalwart 1.3.1, 2026-12): `/.well-known/jmap` answers 307 (followed, same origin only); the session may carry relative URLs, or absolute ones built from the server's configured hostname (the test plays DNS and the TLS proxy with `RewriteTransport`, the origin rule is not relaxed); the account password is NOT a bearer token (the adapter's `jmap_token` is an API key or an OAuth token); a `sinceState` the server never issued answers `invalidArguments` and an unknown-but-well-formed one `cannotCalculateChanges` (both mean resync); full-text filters (`text`, `subject`, `from`) are indexed in the background, about a second behind an import, so there is no read-your-writes on search. Push latency, measured on loopback: a few milliseconds from the import request to the adapter; the bound stays 5 s, and the stream does not replay a state on connect.
- Built since: `Email/set` (flags, moves, labels) as `brain-assist/assist/mailclient/write/jmap.py` (its own allow-list: exactly `Email/set` `update`; `writer_for` returns it for a JMAP mailbox, still behind `MAIL_JMAP_ENABLED` and the per-mailbox write switch; a move replaces the mailbox set, ids are stable so `moved` is empty; tested on the in-repo server, `tests/test_mail_jmap_write.py`; NOT against a real server yet), and the real HTTP client of the Rust senders (`crates/eri-mail-send/src/httpc.rs`: HTTP/1.1 over rustls, one request per connection, no redirect, `http://` only when explicitly allowed, bounded body and timeouts; implements both the Gmail `Http` and the `JmapHttp` trait; loopback-tested; not wired to a mailbox yet).
- Not built: `host` depth (aliases, identities, rules through a server management API), any run against a real server.
