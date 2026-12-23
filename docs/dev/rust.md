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
    eri-mail-core          ERI Mail: the per-mailbox encrypted store (read side), conversations, unified inbox (see eri-mail.md)
    eri-mail-core          ERI Mail: the per-mailbox encrypted store (read and write side, schema and migrations), conversations, unified inbox (see eri-mail.md)
    eri-mail-send          ERI Mail sending: Sender trait and outcome table, SMTP sender, Gmail sender (fake HTTP only), outbox with undo and send later, `/v1/mail/cards` (see eri-mail.md)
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
| `eri-pim` (`rust/bins/eri-pim`, crates `eri-pim-core`, `eri-pim-store`) | ERI PIM, new: native contacts and calendar; the single writer of schema `pim` | T3: reads and writes the Brain's contacts and serves CardDAV to devices with their own tokens; no Docker socket, no network client, no code that can send mail or invitations | [eri-pim.md](eri-pim.md), [eri-pim-contract.md](eri-pim-contract.md): `shared/pim-golden` over HTTP (`ERI_PIM_TEST_DSN`), the round trip of the mirror | P2: CardDAV; not deployed; no image, no compose entry; flag off |
| `eri-pim` (`rust/bins/eri-pim`, crates `eri-pim-core`, `eri-pim-store`) | ERI PIM, new: native contacts and calendar; the single writer of schema `pim` | T3: reads and writes the Brain's contacts; no Docker socket, no network client, no code that can send mail or invitations | [eri-pim.md](eri-pim.md), [eri-pim-contract.md](eri-pim-contract.md): `shared/pim-golden` over HTTP (`ERI_PIM_TEST_DSN`), the round trip of the mirror | P1: not deployed; no image, no compose entry; flag off |
| `eri-finance-match` (`rust/bins/eri-finance-match-server`, crate `eri-finance-match`) | the deterministic cores of `finance_agent/plan` (transfers, subscriptions, rules, merchants) plus attribution, new | T4: pure computation on what the request carries; loopback only, no database, no outgoing connection | [eri-finance-match.md](eri-finance-match.md), `shared/finance-match-golden/cases.jsonl` (Python and Rust) | not wired: nothing calls it yet, Python still runs in production |
| `eri-pim` (`rust/bins/eri-pim`, crates `eri-pim-core`, `eri-pim-store`) | ERI PIM, new: native contacts and calendar; the single writer of schema `pim` | T3: reads and writes the Brain's contacts and serves CardDAV to devices with their own tokens; no Docker socket, no network client, no code that can send mail or invitations | [eri-pim.md](eri-pim.md), [eri-pim-contract.md](eri-pim-contract.md): `shared/pim-golden` over HTTP (`ERI_PIM_TEST_DSN`), the round trip of the mirror | P3: CardDAV and CalDAV, `/v1/crm`, `/v1/calendar`; not deployed; no image, no compose entry; flag off |
| `eri-files-hostro` (`rust/bins/eri-files-hostro`) | ERI Files host-ro, new: the owner's read-only view of the server's disks and shares | T5: sees the whole host read-only, unprivileged, no database, no dependency on `eri-files-core` | spec 992, [eri-files.md](eri-files.md) (F4) | F4: not deployed; no image, no compose entry |
| `eri-share` (`rust/bins/eri-share`) | ERI Share gateway, new: the public link gateway (password, expiry, ZIP) | T6: PUBLIC. Reads a read-only copy of the bundles; no credential, no connection to anything, no dependency on `eri-files-core` | [eri-files-share-links.md](eri-files-share-links.md), [operate/share-gateway.md](../operate/share-gateway.md) | MVP: not deployed; image in the catalog, off by default |
| `eri-finance-engine` (`rust/bins/eri-finance-engine-server`, crate `eri-finance-engine`) | The numeric part of ERI Finance, new: performance analytics and Monte Carlo forecasts for the Python finance agent | T4: pure compute, no database, no Docker socket, no network egress, no files; loopback only | [eri-finance-engine.md](eri-finance-engine.md): the versioned JSON envelope, `shared/finance-engine-golden/` (numbers from the Python `pac`, `fire`, `monte_carlo`) | not deployed: image only (a compose sketch is in its doc); the Python caller is integrated by another change |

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
| `eri-mail` (`rust/bins/eri-mail`, crate `eri-mail-core`) | the engine of `brain-assist/assist/mailclient/` (store, `/v1/mail`), by strangler; AI stays in Python | T4: talks to mail providers and parses hostile mail; owns the per-mailbox stores, no Postgres | [eri-mail.md](eri-mail.md), `eri-mail-core-contract.md`, `shared/mail-golden/` | first slice: read-only inbox, conversation, counts on stores written by the Python oracle; search and the writer are next; not deployed |
| `eri-mail` (`rust/bins/eri-mail`, crate `eri-mail-core`) | the engine of `brain-assist/assist/mailclient/` (store, `/v1/mail`), by strangler; AI stays in Python | T4: talks to mail providers and parses hostile mail; owns the per-mailbox stores, no Postgres | [eri-mail.md](eri-mail.md), `eri-mail-core-contract.md`, `shared/mail-golden/` | inbox, search, conversation, counts, pins; the store writer and migrations are in the library (invented copies only); sync adapters are next; not deployed |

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
  "allow"` and repeats the clippy rule. The only one today is `eri-sync-watch`
  (FSEvents on macOS: nine C declarations and one callback, every `unsafe` block
  carries a `SAFETY` comment, the module exists on macOS only).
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
