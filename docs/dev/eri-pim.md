# ERI PIM: native contacts and calendar (P0: architecture, data model, codecs)

ERI keeps its people and its calendar in its own store and speaks the standard sync protocols (CardDAV, CalDAV) to the
phones and computers of the household. The AI stays in Python; the store, the protocols and the files are Rust.

**State: phase 0.** This page and its PR hold the design, the Postgres schema (migration `0033_pim_schema`, behind a flag
that is **off**), the contract of the Brain routes that must not change ([eri-pim-contract.md](eri-pim-contract.md)) and
the codec crate `rust/crates/eri-pim-core`. There is **no server, no DAV, no import, no deploy** yet.

## What it replaces, and what stays supported

- **Native by default**: contacts (people, cards, notes, interactions, reminders) and calendars (events and tasks).
- **External services stay supported as optional connectors**, never required: an *external address-book connector*
  (a personal-CRM service) and an *external calendar connector* (a cloud suite's CardDAV/CalDAV). Each can be imported
  once and, where useful, synchronised, exactly like any other connector ([connectors.md](connectors.md)). Until the native
  calendar and tasks exist, the external calendar stays the **live** one and nothing is switched off.
- Nothing in this design needs a specific external product. Product names live in private notes, not here.

## Architecture

```
phones, Macs, Android sync apps ──CardDAV/CalDAV──┐
ERI apps, dashboard ──────────────────────────────┤
brain-api (Python) ──/v1/pim/* (internal, HTTP)───┤──►  eri-pim  (Rust, the ONLY writer)  ──►  Postgres schema `pim`
brain-assist, ingest ── read-only SQL views ──────┘            │
                                                                └──►  plain-file mirror (export/)
```

| Crate / binary | What it holds | State |
|---|---|---|
| `eri-pim-core` | content-line codec, vCard 3.0/4.0 (and the 3.0 -> 4.0 rendering) and iCalendar parsing and **derived indexes**, E.164 keys, etag, the domain types that mirror schema `pim` (`model`), the plain-file mirror (`export`, `rebuild`, `apply`, zip). No network, no database, no clock | **this PR** |
| `eri-pim-store` | the Postgres access (reads and the one write path), change log and sync tokens, ACL checks through `eri-authz`. Never runs DDL: it refuses to start under `schema_migrations >= 0033_pim_schema` | P1a |
| `eri-pim-dav` | the CardDAV/CalDAV subset (discovery, PROPFIND, multiget, query, `sync-collection`, PUT/DELETE with `If-Match`), written by hand, helpers shared with the vendored WebDAV engine only for XML | P1a (cards), P2 (calendar) |
| `eri-pim-connect` | import and sync from the optional external connectors; always one-way per run, scheduling off | P1b |
| `eri-pim` (`rust/bins/eri-pim`) | the service: two listeners (below), the mirror writer, `export` / `rebuild` commands | P1a |

- **Port: 8800** for the internal API listener (checked free on the host and unused in every compose file and document of the
  repository; 8798 and 8799 are taken). The DAV listener has its own port, `ERI_PIM_DAV_PORT`, default **8801**.
- **Module boundary.** `store` knows rows, `codec` (core) knows bytes, `dav` knows XML and HTTP and calls `store`,
  `connect` calls `store` as a client would, `api` is JSON for ERI itself. The core depends on none of them; nothing below
  `dav` imports mail, scheduling or HTTP-client code.
- **What stays Python (AI only).** Note and fact extraction, the `ask` layers, the briefing and birthday-greeting text, the
  assistant tools, the sensitivity decisions (`crm_facts`, `crm_privacy`). `brain-api` keeps `/v1/crm/*` and `/v1/calendar/*`
  as thin adapters with the **same contract**, and switches backend by `CRM_BACKEND` / `CALENDAR_BACKEND` (`external`
  default, `pim`).
- **One writer.** Only `eri-pim` writes schema `pim` (role `eri_pim`). `brain-api` and the ingest read through a read-only
  role. The roles and their passwords are created by the operator, never by a migration.

## Data model

Schema `pim` ([migration](../../packages/brain_core/db/migrations/0033_pim_schema.sql), rollback next to it).

- **Raw bytes are the truth.** `card.raw` and `cal_object.raw` are exactly what a client PUT. `etag` is a hash of those
  bytes (`eri_pim_core::etag`), so it changes if and only if they change: never regenerated at start or at migration. Every
  other column of those tables is an **index derived from `raw`** and can be rebuilt. The service never re-serialises a stored
  object before serving it.
- **Cards and calendars**: collections (`addressbook`, `calendar`) with a `sync_seq`; VEVENT and VTODO live in **separate**
  collections. `change_log` is written in the same transaction as the change and carries the tombstones (kept at least 90
  days): it is what `sync-collection` and the mirror read.
- **People**: `person` is the Brain's entity (`owner_scope`, `kind` = `self` | `member` | `external`). The Brain's own data
  (`person_note`, `interaction`, `reminder`, `person_tag`, `relationship`, `special_date`) lives in its own tables and
  **never in a vCard**: the NOTE field of a card served to a phone never contains a Brain note or fact.
- **Integer ids are part of the contract.** `person`, `person_note`, `interaction` and `reminder` have a `bigint` identity;
  the importer inserts the id the external connector used, then moves the sequence above the maximum. The phone's caller
  index and the fact state of brain-assist store these integers. `legacy_ref` records where a row came from.
- **Birthdays have one source**: the card's `BDAY` (or a `special_date`). The birthday calendar is derived, read-only,
  generated per user, never stored.
- **Recurrences** are stored as data (`RRULE`, `EXDATE`, `RDATE`, `RECURRENCE-ID` exceptions) and expanded on the fly. The
  indexes say when expansion is needed (`needs_expansion`, `unbounded`); the expansion engine arrives with the calendar (P2).
- **Flag.** `brain_settings['pim.enabled']` = `false`. An empty schema does nothing; use needs the service (`PIM_ENABLED=1`)
  and the two backend switches.

## The codecs (`eri-pim-core`)

- A hand-written, bounded **content-line layer** (unfold, group, parameters, fold at 75 octets). Values stay in escaped
  file form, so writing is lossless at the line level and `parse(write(parse(x))) == parse(x)` holds exactly, with X-
  properties, groups and parameters kept. The writer is for tests and for the combined export only.
- **Total on hostile input**: bytes in, `Result` out, no panic (property tests on random and on mutated bytes). Bounds
  (`Limits`): 1 MiB per resource, 20 000 lines, nesting 6, 2 000 components. Only valid UTF-8 is accepted (a legacy charset is
  transcoded by the importer, never guessed); a NUL byte or a bare CR inside a line is refused; vCard 2.1 is refused.
- **A stored calendar object may not carry `METHOD`** (RFC 4791 5.3.2), has one UID, one component type (plus its
  exceptions) and no `VJOURNAL`. Time zones: IANA names through `chrono-tz`; a wall time inside a DST gap is read with the
  offset before the gap; an unknown `TZID` is indexed as UTC and flagged (`tz_unresolved`), the raw bytes keep the original.
- **Why not `calcard`.** Evaluated (0.3.14, Apache-2.0 OR MIT): good, and it ships its own RRULE engine, but its typed model
  and its mail-parser/mail-builder dependencies (used there only for base64 and dates, not for sending) are more surface than
  the indexes need, and the hostile-input bounds above are easier to guarantee in 600 lines of our own. It stays the
  candidate for **recurrence expansion** in P2 (its `datecalc` module), decided there with a benchmark and the `rrule` crate
  as the alternative.
- Dependencies: `chrono`, `chrono-tz` (MIT OR Apache-2.0), `serde`, `serde_json`, `sha2`, `zip`, `flate2`; all pinned
  `=x.y.z`, `cargo-deny` green. A table of them is in `THIRD_PARTY_NOTICES.md`.

## Plain-file mirror: contacts and calendar survive the server

**Requirement.** If the server is lost, the contacts and the calendar must exist as ordinary files that any phone, Mac or
Android can open **without ERI**, and the database must be rebuildable from them (the same principle as ERI Files: the tree is
primary, the index is rebuildable).

```
export/                                (a configurable path: ERI_PIM_EXPORT_DIR, under the existing backups)
  README.txt                           how to use the files without ERI
  manifest.json                        format, generation time, the collections
  addressbooks/<slug>/<name>.vcf       ONE card per file, as vCard 4.0 (what a person opens)
  addressbooks/<slug>/original/<name>.vcf   the card EXACTLY as the client sent it (only when that was not 4.0): what `rebuild` reads
  addressbooks/<slug>/_all.vcf         every card of the book in one file (4.0): open it to import the lot
  addressbooks/<slug>/manifest.json    name, owner, shares, sync_seq, and file <-> href <-> uid <-> etag
  calendars/<slug>/<name>.ics          ONE object (master + exceptions), exact bytes (events and tasks, separate collections)
  calendars/<slug>/_all.ics            the whole calendar as one VCALENDAR (time zones once)
  brain-data/<scope>.json              notes, interactions, reminders about people, per scope
```

- **Decision: write-through mirror, not the primary store (recommended, as built).** The database is the working store
  because the family book and calendar are shared between users, need a transactional change log and joins with the Brain.
  The single writer updates the collection files **from the change log** (`export_state` keeps the last `seq` written per
  collection) and rewrites `brain-data/<scope>.json` whole after every Brain write (the service is the only writer, so it knows;
  on start it rewrites them all once), so the files trail the database by seconds. *Trade-off*: files-as-primary would make recovery trivial but turns every sync-collection
  and every shared-calendar write into a file-system problem (locking, ordering, tombstones in files); a mirror keeps the
  protocol side simple and still gives a complete plain copy. The price is the lag and the need to prove the copy is good,
  which the freshness check and the round-trip test below do.
- **Consistency rule when they disagree.** While the service runs, **the database wins**: the files are overwritten from it
  (`apply` writes only what changed and removes what is gone). On `rebuild` (database lost or empty) **the files win**, by
  definition. A file whose checksum no longer matches its manifest entry (edited by hand, or damaged) is **reported and not
  imported** unless `--accept-edited` is given; a stray file the manifest does not list is reported as an orphan; a listed
  file that is missing is reported. Nothing is skipped silently.
- **Atomic writes**: every file goes to a temporary name in its folder, is fsynced, then renamed over the target; unchanged
  files are not touched; the combined files are refreshed with each change. (The service's writer in P1a also fsyncs the
  directory after the rename, as ERI Files does; `apply` in the core does not yet.)
- **Full export and rebuild.** `eri-pim export --zip` and `GET /v1/pim/export.zip` give the whole mirror as one zip
  (fixed timestamps, deterministic); `eri-pim rebuild <dir-or-zip>` reconstructs the schema from the files (the schema itself
  comes from the migrations: `rebuild` never runs DDL). Both are in `eri-pim-core::mirror` (`export`, `rebuild`, `to_zip`,
  `from_zip`, `apply`, `read_dir`); the commands arrive with the service.
- **Round-trip guarantee** (tested): `rebuild(export(tree)) == tree`, byte for byte, through memory, a zip and a real
  directory, on the invented corpus, which includes inline photos, Apple and 4.0 groups, a weekly series with `EXDATE` and
  two `RECURRENCE-ID` exceptions (one moved past the rule's end), all-day events, a time zone with a DST gap, tasks and a
  hostile file name.
- **Opens anywhere, as vCard 4.0.** Every card file is a vCard 4.0. Apple devices write 3.0, so for those the file is a
  4.0 **rendering** (`VCard::to_v4`) and the bytes the client sent sit next to it in `original/`; `rebuild` reads the original,
  so etags and the byte-identical round trip are kept, and falls back on the rendering (reported, bytes then differ) only if
  an original is gone. `_all.vcf` and `_all.ics` import in one step on iOS, macOS, Android and desktop apps. A test proves the
  rendering and the original say the same for every card of the corpus.
- **Freshness is observable.** `GET /health` of the service reports `export.lag_seconds` (now minus the oldest
  `export_state.exported_at`), `export.pending_changes` and the last error; the check goes red when the lag exceeds
  `ERI_PIM_EXPORT_MAX_LAG` (default 300 s). The path is covered by the existing backups; `brain-data/` holds personal notes and
  is as private as the rest of the backup (mode 0700).

## Privacy and the structural guarantee

- **Per person.** Every row has an `owner_scope`; a person never sees another person's book or calendar. The **family** book
  and calendar are shared collections with explicit ACL (`read` | `write` | `manage`). Reads and writes go through `eri-authz`.
- **External persons are never contacted.** `kind = external` has no outbound channel of any kind.
- **No outbound invitations, by construction.** There is **no code** in the PIM crates that sends mail, speaks SMTP, builds an
  iTIP/iMIP message or implements CalDAV scheduling (RFC 6638). The server never advertises `calendar-auto-schedule` and
  exposes no `schedule-inbox`/`schedule-outbox`. `ATTENDEE` and `ORGANIZER` are **data**: stored, indexed, shown, never acted
  on; a stored object may not carry `METHOD`. Importing events with attendees is therefore safe. Enforced in the build:
  - `rust/crates/eri-pim-core/tests/no_send_paths.rs` fails if a source line of any `eri-pim*` crate or binary mentions a mail
    transport or a scheduling mechanism, if an `eri-pim*` manifest names a sending crate, or if a sending crate is
    **reachable** from an `eri-pim*` package in `Cargo.lock`. It is a test, not a workspace-wide `deny.toml` ban, because ERI
    Mail legitimately has an SMTP client;
  - the codec test `hostile_input_is_refused_with_a_stable_code` checks the `METHOD` refusal;
  - from P1a: an OPTIONS test that the DAV class list has no `calendar-auto-schedule` and no response has `schedule-outbox-URL`.
- **Notes never reach a phone.** The vCard NOTE field is the client's; Brain notes are in `person_note`, default-deny for
  sensitive ones (`sensibile`, `da_rivedere`), read through the same guard as today.
- **Logs** carry route templates, codes and counts; never a name, number, address, summary or body.

## Authentication and authorization

- Same style as ERI Files. The **public** DAV listener accepts **device tokens only** (`erip_...`, scope `pim`, stored hashed
  with BLAKE3, shown once, revocable, one per device), sent as the Basic **password** by the native clients. It never accepts
  the full Brain token. Rate limit per source and per token, lock-out after N failures, a clean 401 with no retry loop.
- The internal API listener accepts the Brain service token and the authenticating proxy's header, **only on the internal
  network**.
- Permissions come from `eri-authz` (spaces, roles); a collection's ACL rows add shares between ERI users.

## Exposure: public by default, private as configuration

Two listeners, so the DAV edge can be public while the API never is:

| Setting | Meaning | Default |
|---|---|---|
| `ERI_PIM_API_LISTEN` | internal JSON API (`/v1/pim/*`, `/health`, export): never published, never behind the public proxy | `0.0.0.0:8800` inside the container, reachable only on the internal Docker network |
| `ERI_PIM_DAV_LISTEN` | the DAV listener: **only** `/dav/*` and `/.well-known/{carddav,caldav}` | `0.0.0.0:8801` |
| `ERI_PIM_DAV_ALLOW` | allow-list of source ranges (CIDR, comma separated), checked by the service on the connecting peer or, behind a trusted proxy, on the forwarded address | `0.0.0.0/0,::/0` (public) |
| `ERI_PIM_TRUSTED_PROXIES` | peers whose forwarded-address header is believed. **The public variant behind a reverse proxy MUST set it**: with it empty every client looks like the proxy, and one device with a wrong password would lock out the whole household | empty (direct clients only) |
| `ERI_PIM_DAV_RATE`, `ERI_PIM_DAV_LOCKOUT` | per-source rate and failure lock-out | on |

- **Public (default).** The installation publishes the DAV host through its reverse proxy; only `/dav` and `/.well-known` are
  routed; device tokens with scope `pim` and the rate limits protect it.
- **Private (per-installation option, the same binary).** Bind the DAV listener to the tailnet or LAN interface and narrow
  the allow-list; nothing else changes.

  ```yaml
  # compose example (invented hosts)
  eri-pim:
    environment:
      ERI_PIM_DAV_LISTEN: "192.0.2.10:8801"                  # the private-network address of this host
      ERI_PIM_DAV_ALLOW: "192.0.2.0/24,198.51.100.0/24"       # the private network + the home LAN
      ERI_PIM_EXPORT_DIR: /export
    volumes:
      - /srv/eri/appdata/eri-pim/export:/export
  # public variant: ERI_PIM_DAV_LISTEN "0.0.0.0:8801", ERI_PIM_DAV_ALLOW "0.0.0.0/0", dav.example.test routed to :8801
  ```

  Trade-off to tell the household: phones with an always-on tailnet reach a private server from anywhere; phones without it
  only sync at home.

## Migration and dual running (one writer)

1. **External services keep running.** The cloud suite stays the live calendar and task store until the native calendar and
   tasks are ready: **no temporary fallback server** is introduced. The external address-book connector stays until contacts
   are cut over.
2. **Shadow phase (P1a/P1b).** A nightly one-way import external -> `pim` with a report of **counts and hashes only**; test
   phones add the ERI account read-only. Imports run with scheduling off (there is none to switch off in `pim`).
3. **Cut-over per area**, behind `CRM_BACKEND=pim` / `CALENDAR_BACKEND=pim`: the old source becomes read-only first
   (app passwords revoked, sync pair stopped, reminders and e-mails of the old service off), a last import and report, then
   `pim` is the single writer. The old store stays intact and read-only for 30 days; rollback is flag back + export from the
   mirror, with the old service's own mail sending switched off first.
4. **Birthdays**: from the day the derived calendar is on, the old reminders and generated birthday calendars are switched off
   (a single source, no duplicate notifications).
5. **Photos**: placeholder avatar URLs are dropped at import; inline photos are kept (capped, 256 KiB each, blob kept apart).

## Phases

| Phase | Content | State |
|---|---|---|
| **P0** | this page, schema `pim`, contract + golden, `eri-pim-core`, the mirror's pure functions | this PR |
| P1a | `eri-pim` service, CardDAV read-only (discovery, PROPFIND, multiget, `sync-collection`), device tokens, mirror writer, `export`/`rebuild`, Apple profile | next |
| P1b | contacts read/write, `/v1/crm` on `pim`, derived birthdays, import with report | |
| P2 | calendar (read-only, then read/write), recurrence expansion, ingest source `pim`, Google mirror re-pointed | |
| P3 | tasks (VTODO, shared lists = ACL), switch-off of the external calendar | |

## Tests in this PR

```sh
cd rust && cargo test --locked -p eri-pim-core        # codec, hostile input, mirror round trip, no-send lint
cargo clippy --locked --workspace --all-targets -- -D warnings && cargo fmt --all --check
cargo deny --locked check licenses bans sources
python3 shared/pim-golden/gen.py --check              # the oracle; also eri-brain-api/tests/test_pim_golden.py
python3 scripts/migrations_gate.py && python3 scripts/migrations_roundtrip.py   # real Postgres, Docker
python3 -m pytest packages/brain_core/db/test_pim_migration.py
```

## Open decisions

1. **Migration number.** `0033` is also claimed by the draft that drops the old memory leftovers; whoever merges second
   renumbers (the PIM migration is independent and can take `0034`).
2. **Recurrence engine** for P2: `calcard::datecalc` or the `rrule` crate, by benchmark.
3. **Reserved device-token prefix** `erip_` and the scope name `pim`.
4. **Edited files on `rebuild`.** Today an edited 3.0 card falls back to its original (the edit is reported), while an edited
   4.0 card is skipped unless `--accept-edited`. For a disaster recovery it may be better to import the edit and report it.
5. **Ports** 8800 (API) and 8801 (DAV), both free on the host and in the repository.
