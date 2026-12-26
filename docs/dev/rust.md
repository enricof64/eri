# Rust in ERI

ERI keeps its AI and agent plane in Python: brain-assist, prompts, tools and
LLM pipelines. Rust is used where an interpreter costs the most or helps the
least:

- the boundaries that hold a privilege, such as the Docker socket or the
  network exit;
- the data and control plane;
- the ingestion engine.

This page is the contract for every Rust crate in the repository: layout,
toolchain, dependencies, lints, tests, logs, CI and images.

## Layout

```
rust/                      the one workspace (MPL-2.0), Cargo.lock committed
  Cargo.toml               members = crates/* (and bins/* from the first binary on)
  rust-toolchain.toml      channel = "1.100.0" (+ rustfmt, clippy)
  deny.toml                cargo-deny policy: licences, bans, sources, advisories
  crates/
    eri-config             environment variables, NAME_FILE secrets, switches, lists
    eri-obs                JSON log lines on stdout (the tracing subscriber)
    eri-authz              the Actor, the token verdict, spaces and the REST front door: a pure port of brain_core.auth/scopes held to shared/authz-golden (D1)
    eri-pg                 Postgres side of eri-authz (D1): pool, registry snapshot, token rows, impersonation sessions; SQL copied 1:1, never DDL, refuses an old schema
    eri-files-core         ERI Files: spaces, items, the commit path, scanner, jobs, pipeline (see eri-files.md)
    eri-files-sync         ERI Files macOS client, provider-side core (M0, eri-files-mac.md): remote-tree index, change anchor, hashed fetch, `pull`
    eri-share-core         ERI Share contract: the bundle manifest, the access-event line, ids, argon2id passwords, names; the Files server writes it, the public gateway reads it (docs/dev/eri-files-share-links.md)
    eri-pim-store          ERI PIM: the Postgres access to schema pim (the single writer's SQL, the mirror's reads, the restore); never DDL (docs/dev/eri-pim.md)
    eri-pim-core           ERI PIM (native contacts and calendar): vCard/iCalendar codecs, derived indexes, the plain-file mirror; no network, no database, no send path (docs/dev/eri-pim.md)
    eri-mail-core          ERI Mail: the per-mailbox encrypted store (read and write side, schema and migrations), conversations, unified inbox (see eri-mail.md)
    eri-mail-send          ERI Mail sending: Sender trait and outcome table, SMTP sender, Gmail sender (fake HTTP only), outbox with undo and send later, `/v1/mail/cards` (see eri-mail.md)
    eri-pim-dates          ERI PIM: birthdays and special dates as a read-only calendar
    eri-pim-import         ERI PIM import: external contacts and calendars into the native store, safely
    eri-pim-sched          ERI PIM scheduling: what an invitation is, who may cause one, how it is rendered
    eri-pim-sync           ERI PIM two-way calendar sync engine and the CalDAV adapter
    eri-connect-http       read-only HTTP/1.1 transport for the import connectors
    eri-imip-bridge        hands an iMIP message from the PIM scheduling code to ERI Mail's sender
    eri-actorsig           the signed actor between services and the shadow digest (D2/D5 of the plan)
    eri-sync-core          ERI Files sync engine, the part testable without a Mac
    eri-sync-fs            ERI Files sync, the folder side
    eri-sync-watch         wake-up on folder changes from FSEvents (the one crate with `unsafe`, macOS only)
    eri-sync-ffi           the sync engine behind a C ABI and JNI, one pass per call: the library of ERI Archive on Android (E7, eri-files-shared-folders.md)
    eri-netguard           the network exit guard: outbound, browser and mail profiles (shared/netguard-golden)
    eri-finance-match      ERI Finance matching cores: own-account transfer reconciliation, recurring payments, rules, joint-account attribution (eri-finance-match.md, shared/finance-match-golden)
    eri-finance-engine     ERI Finance numeric engine: performance (TWR, XIRR, attribution) and Monte Carlo forecasting, pure and seeded (eri-finance-engine.md)
  bins/                    one binary per trust level (never one "infra" binary)
third-party/dav-server     vendored WebDAV engine (Apache-2.0, patches in PATCHES.md): outside rust/ on purpose, NOT a member
apps/eri-desktop/src-tauri NOT a member: its own Cargo.lock and targets
```

- **Members are picked up by globs.** Adding a crate does not edit
  `rust/Cargo.toml`: only `Cargo.lock` changes. Two PRs that add dependencies
  conflict only on the lock, so they are merged in order and the later one is
  rebased.
- **One binary per trust level.** The binary that holds the Docker socket does
  not share a binary with the one that parses user files. Code that a binary
  does not run stays out of it, through crate boundaries and cargo features.
- **No empty crates.** A shared crate (for example a protocol crate) appears
  when a second Rust consumer of the same contract exists, not before.
- **Rust never runs DDL, with one exception.** The database schema belongs to the Python migration
  runner. A Rust service refuses to start under the minimum schema version it
  needs. The exception, approved 2026-12-23, is the per-mailbox SQLite stores of ERI Mail
  (`eri-mail`): their schema and versioned, one-way migrations belong to the Rust core, with a backup
  before any migration of a real store. Postgres and every other database stay DDL-free. Limits in
  [eri-mail.md](eri-mail.md).

## Services in Rust

| Binary | Replaces | Trust level | Contract | State |
|---|---|---|---|---|
| `eri-docker-proxy` (`rust/bins/eri-docker-proxy`) | `code-docker-proxy` (Python): `code-docker-proxy` and `attachment-docker-proxy` in compose, two policy profiles | T0: holds the Docker socket | `shared/docker-proxy-golden/cases.jsonl` (923 cases, Python and Rust) | shadow: `compose.shadow.yml` + `parity/shadow.py`, no real socket; cutover and rollback in its `DEVIATIONS.md` |
| `eri-files` (`rust/bins/eri-files-server`, crates `eri-files-core`) | ERI Files, new: the document archive, the WebDAV bridge and the sync API | T4': parses the files of users; no database credentials, no Docker socket | [eri-files.md](eri-files.md): litmus, the href golden test on the real `doc_id` list, the `kill -9` chaos test | F1: runs next to what is in use today; stage 6 (the RAG writer) is off |
| `eri-finance-match` (`rust/bins/eri-finance-match-server`, crate `eri-finance-match`) | the deterministic cores of `finance_agent/plan` (transfers, subscriptions, rules, merchants) plus attribution, new | T4: pure computation on what the request carries; loopback only, no database, no outgoing connection | [eri-finance-match.md](eri-finance-match.md), `shared/finance-match-golden/cases.jsonl` (Python and Rust) | not wired: nothing calls it yet, Python still runs in production |
| `eri-pim` (`rust/bins/eri-pim`, crates `eri-pim-core`, `eri-pim-store`) | ERI PIM, new: native contacts and calendar; the single writer of schema `pim` | T3: reads and writes the Brain's contacts and serves CardDAV to devices with their own tokens; no Docker socket, no network client, no code that can send mail or invitations | [eri-pim.md](eri-pim.md), [eri-pim-contract.md](eri-pim-contract.md): `shared/pim-golden` over HTTP (`ERI_PIM_TEST_DSN`), the round trip of the mirror | P3: CardDAV and CalDAV, `/v1/crm`, `/v1/calendar`; not deployed; no image, no compose entry; flag off |
| `eri-files-hostro` (`rust/bins/eri-files-hostro`) | ERI Files host-ro, new: the owner's read-only view of the server's disks and shares | T5: sees the whole host read-only, unprivileged, no database, no dependency on `eri-files-core` | spec 992, [eri-files.md](eri-files.md) (F4) | F4: not deployed; no image, no compose entry |
| `eri-files-migrate` (`rust/bins/eri-files-migrate`) | ERI Files import, new: copies a WebDAV tree into ERI Files spaces (`scripts/eri-files-migrate`) | T4': a client run by hand; reads the source (PROPFIND, GET, HEAD only), writes only through the Files API with a device token; no database, no Docker socket; links neither the Files core nor the server | dry run by default; the mapping, the state file and the verification are described in the runbook ([files-migration.md](../operate/files-migration.md)) | not deployed; run by the owner when the move is decided |
| `eri-share` (`rust/bins/eri-share`) | ERI Share gateway, new: the public link gateway (password, expiry, ZIP) | T6: PUBLIC. Reads a read-only copy of the bundles; no credential, no connection to anything, no dependency on `eri-files-core` | [eri-files-share-links.md](eri-files-share-links.md), [operate/share-gateway.md](../operate/share-gateway.md) | MVP: not deployed; image in the catalog, off by default |
| `eri-finance-engine` (`rust/bins/eri-finance-engine-server`, crate `eri-finance-engine`) | The numeric part of ERI Finance, new: performance analytics and Monte Carlo forecasts for the Python finance agent | T4: pure compute, no database, no Docker socket, no network egress, no files; loopback only | [eri-finance-engine.md](eri-finance-engine.md): the versioned JSON envelope, `shared/finance-engine-golden/` (numbers from the Python `pac`, `fire`, `monte_carlo`) | not deployed: image only (a compose sketch is in its doc); the Python caller is integrated by another change |
| `eri-mail` (`rust/bins/eri-mail`, crate `eri-mail-core`, `eri-mail-send`) | the engine of `brain-assist/assist/mailclient/` (store, `/v1/mail`), by strangler; AI stays in Python | T4: talks to mail providers and parses hostile mail; owns the per-mailbox stores, no Postgres | [eri-mail.md](eri-mail.md), `eri-mail-core-contract.md`, `shared/mail-golden/` | inbox, search, conversation, counts, pins; the store writer and migrations are in the library (invented copies only); sending (SMTP, Gmail fake) is a library; sync adapters are next; not deployed |
| `eri-search` (`rust/bins/eri-search`) | ERI Search, new: a web-search gateway with a SearXNG-compatible endpoint; the Python `websearch.py` stays as it is | T4: sends the query text to the configured search providers with their API keys; no database, no Docker socket, no file but its own SQLite state | [operate/eri-search.md](../operate/eri-search.md); tests with fake providers, no network | API, providers, chain, caps, cache, tokens, admin API; image and compose profile `search-gateway`; not deployed |
| `eri-import-fetch` (`rust/bins/eri-import-fetch`) | one-shot importer, new: reads a DAV or CRM source into a private bundle for `eri-pim import` | T4: read-only verbs only (GET, PROPFIND, REPORT), never touches the database | [eri-pim.md](eri-pim.md) (phase 4) | tool, not a service |

## Rust service ports

Default listen ports of the Rust services. A new service takes the next free one and adds its row here in the same PR.

| Port | Service | Bind |
|---|---|---|
| 8795 | eri-files | all interfaces |
| 8797 | eri-files-hostro / attachment gate | loopback |
| 8798 | eri-finance-match | loopback |
| 8799 | eri-mail | loopback |
| 8800 | eri-pim API (eri-share also defaults to 8800 on its own network) | loopback |
| 8801 | eri-pim CardDAV | loopback |
| 8802 | eri-finance-engine | loopback |
| 8811 | eri-search | loopback (set `server.listen` to publish it) |

## Status and next steps (2026-12-24)

This section is the honest state of the migration. The rest of the page is the contract for a crate; this part changes
whenever a step lands, and a step is not "done" until the row below says what runs where.

### What is in Rust today

| Area | In the repository | Running in production | Python still does the job |
|---|---|---|---|
| Privilege boundary: Docker socket | `eri-docker-proxy`, 923 golden cases, shadow compose | **no** (the Python `code-docker-proxy` serves both profiles) | yes |
| ERI Files | `eri-files` (F1, F2 browsing, F4 sharing), `eri-files-sync`/`eri-sync-*` (Mac client), `eri-share` (public gateway), `eri-files-hostro` (read-only server view) | `eri-files` runs next to the file server and the document manager in use; stage 6 (RAG writer) is off. `eri-share` and `eri-files-hostro`: not deployed | the document manager and the file server stay the source of truth until the cutover (F3, after F6) |
| ERI PIM (contacts, calendar) | `eri-pim` P3 (CardDAV, CalDAV, `/v1/crm`, `/v1/calendar`), import, scheduling, two-way sync, special dates | no (flag off, no image in compose) | the CRM and the calendar suite |
| ERI Mail | `eri-mail-core` (store, migrations, inbox, search, conversation, counts), `eri-mail-send` (outbox, SMTP, Gmail against a fake) | no | the mail client in `brain-assist`: sync, sending, AI triage |
| ERI Finance numerics | `eri-finance-match` (transfers, subscriptions, rules, attribution, cash-flow layer), `eri-finance-engine` (performance, Monte Carlo) | no: image only; nothing calls them | the finance agent runs every calculation |
| Data plane, first step | `eri-authz`, `eri-pg`, `eri-actorsig` (D1): the actor, the token verdict and the registry, held to `shared/authz-golden` | no consumer yet | brain-api, rag-api and the MCP servers decide access |
| Shared plumbing | `eri-config`, `eri-obs`, `eri-netguard` | used by the crates above | - |

### What stays in Python, and why

- **The AI plane**: `brain-assist` (prompts, tools, agents, voice), the LLM pipelines. Decided: it changes too fast and it
  is not where the time goes.
- **The data services**: `brain-api`, `rag-api`, the MCP servers, the ingest workers, the supervisor `eri-core`, the
  attachment gate and its sandbox. They move in groups D3-D7 below, not before.
- **The finance agent** (orchestration, database access). Only its arithmetic has a Rust twin.

### Order and gates

Groups of the plan, in the order they are taken. A group starts only when the previous gate is met; every activation has a
rollback that is a setting, not a deploy.

| Step | What | Gate to pass | Rollback |
|---|---|---|---|
| D1 (done in the repo) | `eri-authz`, `eri-pg`, golden vectors | 100% of `shared/authz-golden`, regenerated in CI | none needed: no runtime effect |
| D2 | `eri-data` as a transparent proxy in front of brain-api and rag-api, actor in shadow | 14 days with zero actor differences; added hop under 0.5 ms; first SSE event unchanged | remove the alias |
| D3 | RAG reads in Rust, double execution in shadow. **rag-api is frozen from here** (an urgent fix goes into both implementations with a golden case) | realdb green on both targets; 7 days with 2,000+ searches and no undeclared difference; p50 and p95 no worse than Python (two rounds per side) | take the route out of `ERI_DATA_ROUTES` |
| D4 | RAG writes, the job queue, then the Python rag-api is switched off | chunker golden 100%; row-for-row parity on a copy; ingest green for 7 days; resident memory down | `ERI_RAG_IMPL=python` for one release |
| D5 | identity at the edge (signed actor): **approved in principle on 2026-12-21**, to be started only after a security review | falsification tests (signature, window, replay, peer) all 403; never in the same window as G2 | empty secret = today's behaviour |
| D6, D7 | data families of brain-api; the Rust supervisor | per-family shadow of reads; no new 401/403 on the MCP | per family back to forward |
| G0-G3 | edge gateway in front of brain-assist (principal endpoint, passthrough, edge auth, spaces) | G1 7 days without new 5xx; G2 at least two weeks away from D5 | republish brain-assist on its port |

Standing constraints: the target machine needs **at least 4 GB of RAM**; Rust is not sold as a memory win for the
existing server (see the baseline below); every latency gate says "no regression beyond noise, two rounds per side",
and the positive gates sit on resident memory, surface, parity and long durations, where a gain is larger than the noise.

**The next unit with no production change** is the measurement itself: `scripts/bench/rust_vs_python.py` (below) repeats
the Rust-against-Python comparison for the two finance services after every change, on invented data. The next code steps
that need no deployment are D2 (the proxy and its shadow, which needs a compose file but no cutover) and the
engine/match wiring behind a flag with the Python as fallback.

### Measured baseline (December 2026, a shared and busy server: orders of magnitude, not decimals)

- In a chat turn the Python code of ERI itself is about 0.5-1% of the time; the model is about three quarters of it.
- Outside the model loop there is a fixed cost per turn of the order of tens of milliseconds, mostly synchronous SQLite
  access on the event loop. That is a design defect and is fixed in Python as well; it is not a reason for Rust.
- A RAG search is about 160 ms p50, dominated by the reranker, the embedding call and the database; the interpreter is
  about 1% of it. A new database connection per request costs about 10 ms: a design cost, again.
- The resident memory of the first-party essential profile is about 0.5 GB; the interpreter and imported libraries are most of
  it. Porting the data services would save of the order of 0.1-0.2 GB.

Consequence: the case for Rust here is **privilege boundaries, one copy of the access policy, small static images and
predictable memory**, and the heavy numeric and parsing work. It is not request latency of the existing services.

### Night benchmark

`scripts/bench/rust_vs_python.py` runs the Rust finance services against the Python they port, on the invented cases of
`shared/finance-match-golden/` and `shared/finance-engine-golden/`, and writes a markdown report (and raw JSON). It starts
the Rust binaries itself on loopback ports and stops them; it touches no live service and no data.

```sh
# build the two release binaries once (nice, limited, a fixed -j; see "Building locally")
cd rust && cargo build --locked --release -j4 -p eri-finance-match-server -p eri-finance-engine-server
# quick check, no binary needed
python3 scripts/bench/rust_vs_python.py --python-only --rounds 1 --quick
# the real run, in a quiet window
nice python3 scripts/bench/rust_vs_python.py --match-bin rust/target/release/eri-finance-match \
  --engine-bin rust/target/release/eri-finance-engine --rounds 5 --out report.md --json raw.json
```

It is also the `rustpy` step of `scripts/bench/run_all.sh` (set `BENCH_MATCH_BIN` and `BENCH_ENGINE_BIN`; skipped loudly
when unset), so the quiet-window gates of the night run apply. The script refuses to start above a load average of 2.0
unless `--force`. Read the report with its caveats: Python is timed in process and Rust over a loopback HTTP round trip, so
very small cases favour Python; the table therefore also shows a "compute only" ratio net of the measured transport floor.
Monte Carlo uses different random streams, so only speed is compared. Mark a ratio as noise when the two rounds disagree
by more than 15%, and never quote a result from a single round. Reports are results, not source: do not commit them.

## Toolchain

- **Pin.** `rust/rust-toolchain.toml` pins **1.100.0**, the same version as
  `RUST_VERSION` in `.github/workflows/desktop-release.yml`. Every crate
  inherits `rust-version = "1.100"` and edition 2024 from `[workspace.package]`.
  This is an application, not a library, so MSRV = pin.
- **Bumps.** One bump a year, in a PR of its own. That PR updates the toolchain
  file, the desktop workflow and the `rust:<version>` base images together (see
  [pinning.md](pinning.md)).
- **The desktop app.** It still declares `rust-version = "1.85"` and is built
  with 1.100.0. When it starts depending on a workspace crate by path, it moves
  to 1.100 in the same PR.

## Dependencies

- **Exact versions.** Every dependency is pinned with `=x.y.z` in
  `[workspace.dependencies]`, and members use `{ workspace = true }`. Builds use
  `--locked`.
- **Renovate.** Renovate groups crate updates of `rust/` once a week (`renovate.json`).
- **Licences.** `cargo deny check licenses bans sources` is **blocking**.
  - Allowed: MIT, MIT-0, Apache-2.0 (with or without LLVM-exception),
    BSD-2/3-Clause, ISC, Zlib, Unicode-3.0, MPL-2.0 and CDLA-Permissive-2.0.
  - GPL, AGPL and unknown licences fail.
  - Crates come from crates.io only (no git dependencies).
  - Banned outright: `epub` (GPL-3.0) and `openssl`/`openssl-sys` (rustls only;
    there is no system OpenSSL in a `scratch` image).
- **Advisories.** `cargo deny check advisories` runs in the same job but does
  **not** block, like `pip-audit` and `npm audit`: a new advisory must not
  turn red a PR that did not touch the dependency. Read it in the job summary.
  Accepted advisories live in `deny.toml` (`[advisories] ignore`), each with its id, the reason, the date and a review date. Today:
  `RUSTSEC-2026-0543` (`chrono` unmaintained, informational): ten workspace crates plus `rrule` and `dav-server` use it; the way out
  (`jiff` or `time`) is a migration of the PIM date code, to be planned, not a drive-by bump. Review on 2027-03-26.
- **Notices.** Every direct dependency has a row in `THIRD_PARTY_NOTICES.md`
  (§2.3c). `.github/scripts/licence-check.py` fails when one is missing, and
  when a member's `Cargo.toml` does not say `license = "MPL-2.0"` literally (do
  not inherit it from the workspace: the check reads the literal).
- **Smaller is better.** Prefer few, well-known dependencies, especially in
  the binaries that hold a privilege. `eri-obs` depends on `tracing` alone and
  writes its JSON itself.

## Lints and formatting

- `[workspace.lints]`: `unsafe_code = "forbid"`, `clippy::all = "deny"`.
  Every member has `[lints] workspace = true`. An exception (FFI) is declared
  in that crate's manifest, with the reason. A `forbid` cannot be lowered inside a
  crate, so the exception crate does not inherit the table: it sets `unsafe_code =
  "allow"` and repeats the clippy rule. Three today: `eri-sync-watch`
  (FSEvents on macOS: nine C declarations and one callback, every `unsafe` block
  carries a `SAFETY` comment, the module exists on macOS only) and
  `eri-files-sync-ffi` (the C ABI of the File Provider extension, `src/lib.rs`
  only, `SAFETY` on every block, a test keeps the hand-written header in step
  with the exports; `docs/dev/eri-files-file-provider.md`) and `eri-sync-ffi`
  (the sync pass for Android: `src/lib.rs` and the `jni` feature's `jni_entry.rs`,
  `SAFETY` on every block, header `include/eri_sync.h`).
- `cargo fmt --all --check` and
  `cargo clippy --locked --workspace --all-targets -- -D warnings`.

## Tests

- `cargo test --locked --workspace`. No test reaches the network. A test that
  needs a server starts a fake one on a loopback port or on a unix socket in a
  temporary directory.
- **Golden files.** A policy can exist in Python and Rust for a while (a
  proxy's allowlist, an authorisation verdict, a chunker). It then has **one**
  set of cases in `shared/<name>-golden/`. The cases are generated by a Python
  script next to them (`gen.py`, `--check` fails when the file is stale) from
  the Python implementation, and read by both `pytest` and `cargo test`.
  Whoever changes the rule breaks both test suites until both agree.
  `shared/board-golden/` is the model.
- **Deviations.** A Rust service that replaces a Python one lists every
  accepted difference in a `DEVIATIONS.md` next to its code: error text,
  stricter parsing, log fields. Anything not listed there is a bug.

## Configuration (`eri-config`)

The same conventions as the Python services:

- `NAME`: an empty value counts as unset.
- `NAME_FILE=/run/secrets/x`: wins over `NAME` for secrets. One trailing
  newline is removed.
- Switches: on for `1`, `true` or `yes`.
- Lists: comma separated, items trimmed.
- A setting that is missing or wrong stops the service at startup (fail
  closed). The error names the variable, never its value.

## Logs (`eri-obs`)

- **Format.** One JSON object per line on stdout:
  `{"ts":…,"level":…,"service":…,"msg":…,<fields>}`.
- **Messages.** Short English sentences; the facts go in fields.
- **Level.** `ERI_LOG_LEVEL` sets it (default `info`).
- **Never logged:**
  - request or response bodies, header values, query strings;
  - tokens, user names, e-mail addresses;
  - host paths chosen by a user.

  Log the kind of thing instead: a route template (`/containers/{ref}/kill`),
  a reason code, a status, a duration, a count. The client still gets the full
  error message in the response.
- **User text.** When it must appear in a log, pass it through `eri_obs::clip`
  (no control characters, bounded length).

## CI

Two jobs in `tests.yml`, part of the full CI of every non-draft PR. Their
results count in "Checks result" like the other tests:

| Job | Runs when the PR touches | Steps |
|---|---|---|
| `Rust (workspace)` | `rust/`, `shared/*-golden/`, `tests.yml` | toolchain from `rust-toolchain.toml`, fmt, clippy `-D warnings`, test, cargo-deny (licences/bans/sources blocking, advisories reported) |
| `eri-desktop (Rust tests)` | `apps/eri-desktop/src-tauri`, `apps/eri-desktop/ui`, `tests.yml` | toolchain 1.100.0, WebKitGTK headers from apt, `cargo test --locked` (171 tests on Linux: one test is macOS-only) |

The gating lives in `checks.yml` (outputs `rust` and `desktop`). A
documentation-only PR runs neither.

- **No third-party actions.** `rustup` is on the runner image. `cargo-deny`
  is a pinned release tarball checked by sha256, the same pattern as gitleaks.
  The cache is `actions/cache`.
- **Cache.**
  - Workspace: registry and `rust/target`, keyed on the toolchain and
    `rust/Cargo.lock`.
  - Desktop: the registry only. Its target directory is several GB and would
    push the other caches out.
- **No global concurrency group.** A GitHub concurrency group keeps one
  running and one *pending* job and cancels the others, so three PRs pushed
  together would cancel Rust jobs and turn their full CI red.
- **Self-hosted runner.** If one ever comes back, one Rust build at a time is
  enforced by cargo's own lock on a shared `CARGO_TARGET_DIR`, not by a
  concurrency group.

## Building locally

```sh
cd rust
cargo fmt --all --check
cargo clippy --locked --workspace --all-targets -- -D warnings
cargo test --locked --workspace
cargo deny --locked check licenses bans sources     # cargo install cargo-deny --locked, or the release binary
```

On a machine without Rust, use the pinned image. Keep the build polite on a
shared host: limit CPU and memory, use a fixed `-j`, and point `CARGO_HOME`
and `CARGO_TARGET_DIR` at a persistent cache directory. Mount them at their
own paths, not over `/usr/local/cargo`, where cargo itself lives.

```sh
docker run --rm --cpus 4 --memory 8g -v "$PWD":/src -w /src/rust \
  -v "$HOME/.cache/eri-cargo":/cache -e CARGO_HOME=/cache/home -e CARGO_TARGET_DIR=/cache/target \
  rust:1.100.0-bookworm sh -c 'rustup component add rustfmt clippy && cargo test --locked -j4'
```

The desktop app on Linux needs `libwebkit2gtk-4.1-dev libxdo-dev libssl-dev
libayatana-appindicator3-dev librsvg2-dev`, and a writable checkout (its build
script writes `src-tauri/gen/`).

## Images

A Rust service image is a two-stage build from the repository root (the same
build context as every other image, `.github/images.json`):

```dockerfile
FROM rust:1.100.0-alpine@sha256:<digest> AS build      # musl: a static binary
WORKDIR /src
COPY rust/ rust/
RUN cd rust && cargo build --locked --release -p <bin> \
 && install -D -m 0755 target/release/<bin> /out/<bin>

FROM scratch
COPY --from=build /out/<bin> /<bin>
USER 10001:10001
HEALTHCHECK CMD ["/<bin>", "--health"]
ENTRYPOINT ["/<bin>"]
```

- **No shell or libc.** The binary answers `--health` itself, because there
  is no `curl` in `scratch`.
- **Signals.** It is PID 1, so it handles SIGTERM itself (stop accepting,
  drain, exit).
- **User.** A different user is a declared choice of that service's compose
  block. One example: a proxy that must open a root-owned socket.
- **Compose.** `read_only: true`, `cap_drop: [ALL]`,
  `no-new-privileges:true`, and a `mem_limit`.
- **Build and attestations.** The image goes through the normal pipeline
  (`images.yml`, "build once, promote the digest"), so it gets the same
  provenance and SBOM attestations as the Python images.
- **Rollback.** When a Rust service replaces a Python one, the Python image
  keeps being built for one release after the cutover. Going back is changing
  the image in the compose file.

## Repository rules that apply to Rust too

- Every `.rs` file starts with `// SPDX-License-Identifier: MPL-2.0`
  (`scripts/spdx-headers.py --fix`). Every manifest says `license = "MPL-2.0"`.
- Fixtures and tests use `example.org`/`example.com` and documentation
  addresses (192.0.2.0/24, 2001:db8::/32). The privacy guard reads `.rs` files
  and fixtures like any other.
- Code, comments, logs and documentation are in English.
- One feature = one branch = one PR; sub-steps are commits on that branch.
