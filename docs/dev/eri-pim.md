# ERI PIM: native contacts and calendar (P0 design, P1 service, P2 CardDAV, P3 calendar and tasks)

ERI keeps its people and its calendar in its own store and speaks the standard sync protocols (CardDAV, CalDAV) to the
phones and computers of the household. The AI stays in Python; the store, the protocols and the files are Rust.

**State: phase 3 (calendar and task lists: CalDAV and `/v1/calendar` on the native store, on top of CardDAV and the contacts API).** Phase 0 holds the design, the Postgres schema (migration `0033_pim_schema`, behind a flag
that is **off**), the contract of the Brain routes that must not change ([eri-pim-contract.md](eri-pim-contract.md)) and
the codec crate `rust/crates/eri-pim-core`. Phase 1 adds the service, phase 2 CardDAV, phase 3 the calendar (below). The service is **packaged** (image `eri-pim`, compose profile `pim`, flags off); nothing starts it by default.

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
| `eri-pim-store` | the Postgres access (reads and the one write path), change log and sync tokens, the mirror's reads and the restore. Never runs DDL: it refuses to start without `0033_pim_schema` in `schema_migrations`. ACL checks through `eri-authz` arrive with the signed actor | **P1** |
| `eri-pim-dav` | the CardDAV/CalDAV subset (discovery, PROPFIND, multiget, query, `sync-collection`, PUT/DELETE with `If-Match`), written by hand, helpers shared with the vendored WebDAV engine only for XML | P1a (cards), P2 (calendar) |
| `eri-pim-import` | the connector framework (DAV pull, CRM REST), transforms, reconciliation, report, verification. **No network, no mail**; reads through a `Transport` trait of three read verbs | **P4** |
| `eri-connect-http` | the ONE socket: a plain-HTTP transport (std only) for the importers' read-only `Transport` and for the sync engine's grant-gated `SyncTransport`. Not a dependency of any crate that writes the database | **P4** |
| `eri-pim-sync` | two-way calendar sync with external calendars (the engine, the CalDAV adapter, the write grant). **Pure: no socket, no database, no mail code.** See [eri-pim-twoway-sync.md](eri-pim-twoway-sync.md) | **P9** |
| `eri-import-fetch` | the fetch binary (`dav`, `crm`): writes a private bundle file | **P4** |
| `eri-pim` (`rust/bins/eri-pim`, package `eri-pim-server`) | the service: two listeners (below), the `/v1/crm` routes, the mirror writer, `provision` / `export` / `rebuild` commands | **P1** |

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
  addressbooks/<owner>/<slug>/<name>.vcf       ONE card per file, as vCard 4.0 (what a person opens)
  addressbooks/<owner>/<slug>/original/<name>.vcf   the card EXACTLY as the client sent it (only when that was not 4.0): what `rebuild` reads
  addressbooks/<owner>/<slug>/_all.vcf         every card of the book in one file (4.0): open it to import the lot
  addressbooks/<owner>/<slug>/manifest.json    name, owner, shares, sync_seq, and file <-> href <-> uid <-> etag
  calendars/<owner>/<slug>/<name>.ics          ONE object (master + exceptions), exact bytes (events and tasks, separate collections)
  calendars/<owner>/<slug>/_all.ics            the whole calendar as one VCALENDAR (time zones once)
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
- **Invitations are real, and never a side effect of data movement** (decided after phase 5; replaces the earlier "nothing is sent, by
  construction"). Why the change: a native calendar that cannot invite is not a calendar. Why the safeguards: the worst failure of a
  calendar migration is to e-mail every attendee of every old event again. So the rule is **who may cause a message to leave**, not "no
  code can send". The detail is under "Scheduling and invitations (phase 6)"; in short:
  - Google-hosted calendars keep sending their invitations through Google; the native store never duplicates them and never sends as a
    Google address. Only events that live in the native store, organised by an address the installation hosts, can be invited from here.
  - **Only a person's own create or edit, after go-live, can send.** Import, migration, `rebuild`, restore, replay of the change log and
    sync go through a code path that has no outbound sender wired in (they do not depend on the scheduling crate at all), and imported
    events carry a stored "no scheduling" mark.
  - Everything that can send passes one gate: kill switch (env and setting), dry-run mode, a per-send idempotency key and a ledger, a
    per-person daily limit, a confirmation of the first invitation to a new external address, and agents may only **propose**.
  - Enforced in the build and in tests: `no_send_paths.rs` (below) and the no-mass-invite tests of phase 6.
- **External persons are not contacted by data movement.** A `kind = external` person has no outbound channel except an invitation a
  person sent on purpose through the gate above.
- **Notes never reach a phone.** The vCard NOTE field is the client's; Brain notes are in `person_note`, default-deny for
  sensitive ones (`sensibile`, `da_rivedere`), read through the same guard as today.
- **Logs** carry route templates, codes and counts; never a name, number, address, summary or body.

## Authentication and authorization

- Same style as ERI Files. The **public** DAV listener accepts **device tokens only** (`erip_...`, scope `pim`, stored hashed
  with BLAKE3, shown once, revocable, one per device), sent as the Basic **password** by the native clients. It never accepts
  the full Brain token. Rate limit per source and per token, lock-out after N failures, a clean 401 with no retry loop.
- The internal API listener (8800) accepts **only a signed actor** (`eri-actorsig`, phase 5): `brain-api` resolves the caller as it
  always did and signs the result with a secret it shares with this service (`ERI_PIM_ACTOR_SECRET`, at least 32 bytes). There is
  no unsigned path and no secret means no service: with the flag on and no valid secret the service refuses to start. It stays on
  the internal network all the same (the query and the body are not signed).
- Permissions come from `eri-authz` (spaces, roles); a collection's ACL rows add shares between ERI users.

## Exposure: public by default, private as configuration

Two listeners, so the DAV edge can be public while the API never is:

| Setting | Meaning | Default |
|---|---|---|
| `ERI_PIM_API_LISTEN` | internal JSON API (`/v1/crm/*`, `/health`, export): never published, never behind the public proxy | `127.0.0.1:8800` (a container sets `0.0.0.0:8800` and keeps it on the internal Docker network) |
| `ERI_PIM_DAV_LISTEN` | the DAV listener: **only** `/dav/*` and `/.well-known/{carddav,caldav}` | `127.0.0.1:8801` (a placeholder until P1a; the public variant sets `0.0.0.0:8801`) |
| `ERI_PIM_DAV_ALLOW` | allow-list of source ranges (CIDR, comma separated), checked by the service on the connecting peer or, behind a trusted proxy, on the forwarded address | `0.0.0.0/0,::/0` (public) |
| `ERI_PIM_TRUSTED_PROXIES` | peers whose forwarded-address header is believed. **The public variant behind a reverse proxy MUST set it**: with it empty every client looks like the proxy, and one device with a wrong password would lock out the whole household | empty (direct clients only) |
| `ERI_PIM_DAV_ACTOR_ALLOW` | ranges, matched on the connecting peer itself, from which the Brain's signed actor may use the DAV listener for task lists (`TASKS_BACKEND=pim`, [eri-pim-tasks.md](eri-pim-tasks.md)) | empty (off) |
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
      ERI_PIM_TZ: "Europe/Berlin"                              # the household's zone (an IANA name): floating times are read in it
      ERI_PIM_ACTOR_SECRET_FILE: /run/secrets/pim_actor        # the secret brain-api signs the actor with (>= 32 bytes)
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
   phones add the ERI account read-only. Imports never schedule: they use the data path, which has no sender wired in, and every imported event is marked "no scheduling" (phase 6).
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
| **P1** | `eri-pim` service skeleton, store, `/v1/crm` on `pim` (golden steps over HTTP), mirror writer + freshness health, `export`/`rebuild` (API + CLI), single-writer lock, flag off | this PR (stacked on P0) |
| **P2** | CardDAV (read and write): discovery, PROPFIND, `addressbook-query` / `multiget` / `sync-collection`, GET / PUT / DELETE with ETags, vCard 3.0 and 4.0, groups, photos, device tokens, rate limits, the interoperability suite, a CI database job | this PR (stacked on P1) |
| **P3** | calendar and task lists: CalDAV (`calendar-query` / `multiget` / `sync-collection` / read-only `free-busy-query`), recurrence engine, alarms, reference attachments, shared calendars, `/v1/calendar` on the store, derived birthdays, scheduling-free by test | this PR (stacked on P2) |
| **P5** | `/v1/crm` and `/v1/calendar` of `brain-api` as thin adapters to `eri-pim` (flags off), the signed actor on the internal API, `VTIMEZONE` rules for zones no database names | this PR (stacked on P3) |
| **P6** | scheduling and invitations behind a flag that is OFF: `eri-pim-sched` (iTIP, iMIP, the gate), the ledger, the no-mass-invite tests, an outbound-mail trait with a test double | this PR (stacked on P5) |
| **P7** | hardening from a comparison with how other servers get sync, ETags, logs and push wrong: contract tests, no-op re-PUT, one-snapshot sync view, the log canary, client fixtures, `eri-pim profile`, the push design | this PR (stacked on P6) |
| **P8** | the data model of the CRM side of Contacts (relations with a derived inverse, aliases, interaction sources, commitments, photo link, heatmap, events linked to a person without an invitation), behind a setting that is off; roadmap in [eri-pim-roadmap.md](eri-pim-roadmap.md) | this PR (stacked on P7) |
| P2b | push (the Apple profile exists as a command) | next |
| P1b | contacts read/write, `/v1/crm` on `pim`, derived birthdays, import with report | |
| P2 | calendar (read-only, then read/write), recurrence expansion, ingest source `pim`, Google mirror re-pointed | |
| P3 | tasks (VTODO, shared lists = ACL), switch-off of the external calendar | |

## Phase 1: the service

**Packaging.** `rust/bins/eri-pim/Dockerfile` builds a `scratch` image with two static binaries: `/eri-pim` (the service, the default
entrypoint) and `/eri-pim-sync-run` (the external-calendar sync runner, [pim-calendar-sync.md](../operate/pim-calendar-sync.md)). It runs as
uid 10006, read-only root, no capability; `/data` (volume `eri-pim-data`) holds the mirror. `.github/images.json` rebuilds it when
`rust/` or `third-party/` changes. The health check is the binary's own `eri-pim health` (GET `/health` on the API listener).
`docker-compose.yml` has two services, both **off unless their profile is asked for**:

| Service | Profile | What it runs | Published port |
|---|---|---|---|
| `eri-pim` | `pim` | the service: API on 8800, DAV on 8801 (inside the compose network) | none (a commented DAV line is the place to add one behind a reverse proxy) |
| `eri-pim-sync` | `pim-sync` | `/eri-pim-sync-run` from the same image | none |

Secrets are files under `ERI_PIM_SECRETS_HOST_DIR` (default `./pim/secrets`), mounted read-only at `/run/secrets/pim`:
`database-url` (read through `ERI_PIM_DATABASE_URL_FILE`), `actor-secret` (`ERI_PIM_ACTOR_SECRET_FILE`, the same value brain-api holds)
and, for the sync runner only, `brain-service-token` (`ERI_BRAIN_SERVICE_TOKEN_FILE`). There is no other secret: device tokens are
generated by `eri-pim token-add` and only their hash is stored. All flags default to off: `ERI_PIM_ENABLED=0`, `ERI_PIM_SPECIAL_DATES=0`, `ERI_PIM_DUE_CALENDAR=0`,
`ERI_PIM_SCHED_MODE=off`, `ERI_PIM_SYNC_WRITE=0`. Start steps: [pim-migration.md](../operate/pim-migration.md).

**Run it** (by hand, outside compose):

```sh
ERI_PIM_DATABASE_URL=postgres://...  eri-pim serve             # needs migration 0033 applied by the Brain's tooling
eri-pim provision alice                                         # a person gets a default address book (idempotent)
eri-pim export --out pim.zip                                    # the whole mirror as one zip
eri-pim rebuild pim.zip [--accept-edited] [--dry-run]           # rebuild an EMPTY database from a folder or a zip
```

| Setting | Meaning | Default |
|---|---|---|
| `ERI_PIM_DATABASE_URL` (or `_FILE`) | the Brain's Postgres | required |
| `ERI_PIM_ENABLED` | the service flag; **also** `brain_settings['pim.enabled']` must be true | off |
| `ERI_PIM_API_LISTEN` / `ERI_PIM_DAV_LISTEN` | the API (8800) and the DAV placeholder (8801) | `127.0.0.1` |
| `ERI_PIM_EXPORT_DIR` | where the mirror is written; unset = no mirror | unset |
| `ERI_PIM_TOMBSTONE_DAYS` / `ERI_PIM_PRUNE_INTERVAL` | change-log rows older than this many days (never below 90) are pruned every this many seconds (never below 60), after the mirror and every sync link have handled them | 90 / 3600 |
| `ERI_PIM_EXPORT_MAX_LAG` / `ERI_PIM_EXPORT_INTERVAL` | health turns red above this lag (s); how often the writer looks | 300 / 5 |
| `ERI_PIM_DEFAULT_CC` | digits added to a national number in the card indexes | none |
| `ERI_PIM_SHARED_SCOPES` | comma list of the shared scopes an admin (or an unrestricted token) may reach besides their own | `family` |
| `ERI_PIM_ADMIN_SECRET` (or `_FILE`) | a separate secret for `/v1/pim/admin/*` and `export.zip` (at least 32 bytes, different from `ERI_PIM_ACTOR_SECRET`); see `docs/operate/configuration.md` | unset: the ordinary secret, with a startup warning |
| `ERI_PIM_ADMIN_BREAK_GLASS` | the audited exception: while on, an admin may reach ANOTHER person's personal scope (every such access logs a warning). Off = the owner only | off |
| `ERI_PIM_NEVER_RECORD_TAGS` | tags that mean «never record»: a call-derived interaction (`call_note`, `call_transcript`) about a person with one of them is refused, `403 pim.never_record` | `chiamate-escluse,privato` |
| `ERI_PIM_SCHED_MODE` / `ERI_PIM_SCHED_KILL` / `ERI_PIM_SCHED_DOMAINS` / `ERI_PIM_SCHED_DAILY_LIMIT` / `ERI_PIM_SCHED_BURST_LIMIT` | scheduling (phase 6): mode `off` (default), `dry_run` or `live`; the kill switch; the domains hosted here; the limits | off / unset / none / 50 / 30 |
| `ERI_PIM_SCHED_ADDRESSES` | `person=address` pairs, comma separated: the addresses a person's calendar answers for (`calendar-user-address-set`, the organizer check of a free/busy request, the attendee line an answer is sent for) | none |
| `ERI_PIM_ACTOR_SECRET` (or `_FILE`) | the secret the signed actor of the internal API is verified with (at least 32 bytes). Required when the service is enabled; `brain-api` holds the same value | none |
| `ERI_PIM_TZ` | the zone in which floating times, all-day dates and bare local times of a request are read (an IANA name). **Set it to the household's zone**: the routes it replaces read the container's zone | `UTC` |

- **Single writer.** `serve`, `rebuild` and `provision` take a session advisory lock on the database (`pg_try_advisory_lock`).
  A second one exits with an error instead of writing; `rebuild` therefore never runs next to a service. `export` only reads (one
  `REPEATABLE READ` snapshot, so a write in the middle cannot tear it) and runs beside the service: a backup job can use it. The service watches its lock connection and **exits** if it is lost. Test: `only_one_writer_at_a_time`.
- **`/v1/crm/*`** is the contract of [eri-pim-contract.md](eri-pim-contract.md) served from the store: contacts (a person row
  plus a vCard 4.0 card), notes with the fact header (`eri_pim_core::facts`, a port of `crm_facts.py`), interactions, reminders
  (next date computed on read), tags, birthdays, the caller index. Phase 2 turns the Python routes into thin proxies to these
  (the adapters). Accepted differences: `rust/bins/eri-pim/DEVIATIONS.md`, pinned by the test.
- **Sensitive notes** are withheld when the fact header says `#sensibile` **or** the stored `sensitivity` is not `ordinary` (a
  note imported without a marker is `to_review`: sensitive until a person reviews it); editing a `to_review` note does not review
  it. Test: `a_note_to_review_is_withheld_like_a_sensitive_one`.
- **Reviewing imported notes and import review items** (`rust/bins/eri-pim/src/review.rs`, store `note_review.rs`, migration
  `0046_pim_review_audit`; no flag: they are a person's own act). Through the Brain's pass-through (`note-review`, `import-review`).
  * `GET /v1/pim/note-review` (counts: notes to review, per person with the name, open import review items by code),
    `GET /v1/pim/note-review/notes?person_id=&limit=&offset=` (the note texts, to read before deciding; for one person it also lists
    that person's dismissable import items).
  * `POST /v1/pim/note-review` `{action: confirm | keep_private, note_ids | person_id | all, dry_run?, expect_count?}`. `confirm` sets
    the stored sensitivity to `ordinary`, `keep_private` to `sensitive` (the fact header can still withhold a note: it wins). Only a
    note that is still `to_review` is touched; asked-for ids that are not eligible are `skipped`. `dry_run` answers the count and
    writes nothing; `expect_count` makes a real action refuse (`409 pim.review_count_changed`) when the count is not the one the
    person was shown. Exactly one selector (`422 pim.review_one_selector`), at most 500 ids.
  * `POST /v1/pim/import-review/dismiss` `{code: "crm_only_contact", person_id?, dry_run?, expect_count?}`. `crm_only_contact` means
    a contact of the old CRM had no card, so one was made from its fields; a person looking the card over settles it, and the item
    is marked resolved (`resolved_at`), never deleted. Other codes (`ambiguous_match`, ...) need a decision about data and are not
    dismissable here (`422 pim.review_bad_code`).
  * **Person only, own data only.** An agent, a service, an impersonation (`403 pim.person_required`), a work space (`403
    pim.space_not_allowed`) or another scope (`403 pim.scope_not_allowed`) is refused, reads included: the texts are exactly what the
    assistant must not see until confirmed.
  * **Audit.** One row in `pim.review_audit` per applied action, in the same transaction: scope, actor tag, action, selector, person
    id, the ids and their count. Never a note text or a name. Tests: `rust/bins/eri-pim/tests/note_review.rs`.
  * Web: the contacts page shows «Notes to review» on a contact's card, and a banner «imported notes are waiting» with a list
    (`eri-brain-dashboard/js/people/note-review.js`). A bulk button (confirm all, keep all private, dismiss all) first runs the
    preview, shows the count, and needs a second click.
- **The RAG source `pim`** (`eri-brain-ingest/ingest_core/sources/pim.py`; off unless `INGEST_PIM=on`, see
  [operate/env/ingest.md](../operate/env/ingest.md)). One document per person and scope, read through the Brain's `/v1/crm`
  (never the database): the card (names, nickname, job, birthday when the year is known, relationships, description), the
  **confirmed** notes only (eri-pim withholds `to_review` and sensitive ones from that route, and a fact-marked sensitive text is
  dropped again), reminders and the one-line summaries of the newest 30 timeline entries. No phone number, e-mail address,
  interaction description or message text. The cursor is the content hash: a note or an interaction does not touch `person.updated_at`.
  Deletes the documents of people who left the book, only after a complete pass. Tests: `eri-brain-ingest/test_ingest_pim.py`.
- **The golden steps over HTTP.** `tests/golden_http.rs` loads the invented golden dataset through the restore path, starts the
  service on a loopback port, replays the 38 `/v1/crm` steps of `shared/pim-golden/cases.json` with a real HTTP client, and
  checks each answer contains what `expected.json` says (the file holds the fields the consumers read; the service may carry
  more). The calendar steps wait for the calendar.
- **Mirror writer.** One task in the service: when a collection's `sync_seq` is ahead of `export_state` or a Brain write happened,
  it loads the tree and writes only the files that changed (atomic). `GET /health` reports `export.{pending, lag_seconds,
  last_success_seconds_ago, last_error}` and answers **503** when the lag passes the limit or the last write failed.
  Tests: `the_mirror_follows_the_database_and_says_when_it_does_not` (red when behind, green after, files equal the database).
- **`export` and `rebuild`.** `GET /v1/pim/export.zip` (service callers only) and `eri-pim export` give the same zip.
  `rebuild` restores people, books, calendars, cards, objects, notes, interactions, reminders, tags and relationships with their
  ids (the sequences move above the maximum), keeps each collection's `sync_seq` (its change log starts empty, so a client with
  an older token does a full re-sync), refuses a non-empty schema, prints **one line per skipped or substituted file** and exits
  3 when there is any. Hand-edited files are skipped and reported unless `--accept-edited`. Test: a zip restored into an empty
  database equals the source (`export_zip_then_rebuild_in_an_empty_database_gives_back_everything`).
- **Caller identity is the signed actor** (phase 5, below). The person, the scopes (a group such as `family` included), the
  service flag and the work space come from the actor `brain-api` signed; the placeholder headers of phase 1 are gone and are
  never read. The DAV listener is separate and uses device tokens (phase 2).
- **Run the database tests**: `ERI_PIM_TEST_DSN=postgres://postgres:pw@127.0.0.1:55432/postgres cargo test -p eri-pim-server`
  against any Postgres 16 (for example `docker run -d -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=pw postgres:16-alpine`);
  each test creates and drops its own database and applies migration 0033 itself. Without the variable they are skipped, so
  the Rust CI job (no database) stays green. **Consequence: CI does not run the HTTP golden or the service tests yet; they are
  verified locally** (results in the PR). A database job (a pinned Postgres service container) is a follow-up.

## Phase 2: CardDAV

The DAV listener (`ERI_PIM_DAV_LISTEN`, default `127.0.0.1:8801`) serves **contacts** to the native account types of iOS and macOS
and to the Android DAV sync apps. Calendars and tasks (CalDAV) are the next phase. Code: `rust/bins/eri-pim/src/dav/`.

| Area | What it does |
|---|---|
| Discovery | `/.well-known/carddav` -> 301 `/dav/`; `current-user-principal`, `principal-URL`, `addressbook-home-set`; the home lists the person's own address books **and the ones shared with them** (family), each with its `current-user-privilege-set` (a read-only share shows no write privilege, so a phone makes it read-only). A shared book is listed **inside the sharee's home** as `/dav/addressbooks/<me>/<owner>~<slug>/`, so every member of a home is under it |
| PROPFIND | Depth 0 and 1 (`infinity` is refused with `propfind-finite-depth`); `resourcetype`, `displayname`, `getetag`, `getcontenttype`, `getctag`, `sync-token`, `supported-report-set`, `supported-address-data` (3.0 and 4.0), `max-resource-size`, `owner`; no body = `allprop`; `propname`; an unknown property is a 404 `propstat`, never an error |
| REPORT | `addressbook-multiget`, `addressbook-query` (`prop-filter`, `text-match` with `contains` / `equals` / `starts-with` / `ends-with`, `negate-condition`, `is-not-defined`, `anyof` / `allof`), `sync-collection` |
| Sync tokens | `urn:eri-pim:<book>:<seq>` from the change log. A token below the oldest retained change (tombstones are kept at least 90 days; after a `rebuild` the log starts empty) gets `403` with `<D:valid-sync-token/>` and the client starts over. A first synchronisation or a long list is **paged**: at most `page` (1000) entries per answer, or the client's `nresults`; a truncated answer ends with a `507` response on the collection and a token that resumes (`urn:eri-pim:<book>:<seq>:<last href>` while paging the initial listing, then the plain token) |
| Resources | GET / HEAD (`ETag`, `If-None-Match` -> 304), PUT, DELETE. The bytes a client sends are stored **as sent** and the `ETag` is their hash, so a client never loses an edit to a re-serialisation. `If-None-Match: *` creates (412 if it exists, **exactly one of ten concurrent creators wins**), `If-Match` updates or deletes (412 on a stale etag). A UID already used by another card is `409 no-uid-conflict`; text that is not a vCard (or a calendar with a `METHOD`) is `403 valid-address-data`; a card over 1 MiB or an inline photo over 256 KiB is `413 max-resource-size` |
| Versions | Cards are stored in the version the client wrote. A client may ask for the other one (`address-data version="4.0"`, or `Accept: text/vcard; version=3.0` on GET): `VCard::to_v4` / `to_v3` render it (photos, `KIND:group` <-> the Apple group properties, TYPE/PREF, year-less birthdays), and a test proves the rendering says the same as the original |
| Groups and photos | kept as data: `KIND:group` + `MEMBER`, the Apple group properties, inline `PHOTO` (never fetched, never rewritten) |
| People | a card a device creates becomes a person (`kind external`) in the book's owner scope and is visible to `/v1/crm` at once; deleting a person's last card retires the person (`deleted_at`) and **keeps their notes**; every write marks the plain-file mirror dirty |

**Authentication: device tokens only.** HTTP Basic, user name = the person, password = an `erip_` token made by
`eri-pim token-add <person> --name "Anna's phone"` (shown once; the database keeps only its BLAKE3 hash; scope `pim`;
`token-list`, `token-revoke <id>`; revoking is immediate). A token opens only its own person (another person's name with it is
a 401), the Brain's own tokens are refused, and the internal placeholder headers are **never read** on this listener. Limits:
`ERI_PIM_DAV_RATE` requests per token per minute (600, then 429 with `Retry-After`); `ERI_PIM_DAV_LOCKOUT` failed logins per
**source address** per 5 minutes (10, then 429, whatever the password; deliberately not per user name: tokens are 256 random bits, so counting
per name would protect nothing and would let anyone lock a person's own devices out). **Audit without personal data**: one
structured log line per request with the token id, the method, the route kind and the status, and one per refused request with a
reason code (`not_allowed`, `no_credentials`, `bad_token`, `not_a_device_token`, `locked_out`, `rate_limited`) and the status; no
name, address book, card content or token. `ERI_PIM_DAV_ALLOW` and `ERI_PIM_TRUSTED_PROXIES` are the private-or-public switch described under
"Exposure": a source outside the allow-list gets 403 before anything else, behind a proxy the real address is read from
`X-Forwarded-For` only when the proxy is listed.

**The structural guarantee holds here too.** No `calendar-*` class, no `schedule-inbox` / `schedule-outbox`, no scheduling
property is ever sent; the interoperability suite checks **every** answer for them, and the no-send lint scans this code.

**Interoperability suite.** `shared/pim-golden/dav/` holds the request patterns of three client families (Apple Contacts on
macOS and iOS, an Android DAV sync app, a generic command-line DAV client: 52 steps) and `rust/bins/eri-pim/tests/dav_interop.rs`
replays them over HTTP on the invented golden world (alice with six people, bob, a shared household book bob may only read).
`dav_sync.rs` covers what a pattern cannot: a 120-card book paged and resumed, tokens that are too old, lock-out and rate limit,
the allow-list and the flag, concurrent writers, a device write that reaches the Brain and the mirror byte for byte, a token
revoked while in use. **The patterns are reconstructed from the documented behaviour of those clients, not recorded from
devices**: [eri-pim-dav-devices.md](eri-pim-dav-devices.md) is the manual procedure to check them on real phones and Macs, and
`scripts/pim-dav-smoke.sh` is a curl script for a test installation.

**CI.** The Rust job now starts a pinned, throwaway `postgres:16.15-alpine` with `docker run` (as `migrations.yml` does, so the
self-hosted runner works too, on a random port) and sets `ERI_PIM_TEST_DSN`, so the database tests of phases 1 and 2 run instead of
skipping; with no Docker on the runner the step warns and they skip. **This step has not run yet**: `pr.yml` only triggers for
PRs whose base is `main`, so a stacked PR gets no CI until it is retargeted.

**Not built before phase 3**: pruning of old tombstones (built in phase 7, "Operations"), push, the
Apple configuration profile, the signed actor for the internal API, and `/v1/crm` for shared (family) scopes.

## Phase 3: calendar and task lists

Events (`VEVENT`) and tasks (`VTODO`) live in the same tables as everything else (`pim.calendar`, `pim.cal_object`): a **task list is a
calendar whose component set is `VTODO`**, as Apple Reminders and the Android task apps expect. A person gets a `calendar` and a
`tasks` list when they are provisioned; a client may make more (`MKCALENDAR`) and recolour or rename them (`PROPPATCH`); a calendar
shared with someone appears inside their home as `/dav/calendars/<me>/<owner>~<slug>/` with the right privileges.

| Area | What it does |
|---|---|
| CalDAV | `/dav/calendars/<person>/<slug>/<name>.ics`; discovery through `calendar-home-set` (and `/.well-known/caldav`); PROPFIND with `supported-calendar-component-set`, `calendar-color`, `calendar-order`, `getctag`, `sync-token`, privileges; REPORT `calendar-query` (component, `time-range`, `prop-filter` / `text-match`), `calendar-multiget`, `sync-collection` (the same tokens, 403 `valid-sync-token`, 507 paging as for contacts), `free-busy-query` (READ only); GET / PUT / DELETE with ETags and preconditions; `no-uid-conflict`, `valid-calendar-data`, `supported-calendar-component`, `max-resource-size` |
| `/v1/calendar` | the same contract as before (`docs/dev/eri-pim-contract.md` 3.2) on the store: `GET /calendars`, `GET` / `POST` `/events`, `GET` / `PATCH` / `DELETE` `/events/{uid}`; a UTC or newly written event is shown in the service zone (`ERI_PIM_TZ`), a floating one without offset; recurrences are expanded in the answers; errors keep their `X-Error-Code`. The golden steps pass over HTTP (`tests/golden_calendar.rs`); differences in `rust/bins/eri-pim/DEVIATIONS.md` |
| Alarms | `VALARM` is stored with the object and indexed (`alarms`); `POST /v1/calendar/events` with `alarm_minutes` writes a display alarm. Notifications are the job of the clients and of ERI's push, never of this server |
| Attachments | references only: an `ATTACH` with a URI is kept as data; inline binary (`ENCODING=BASE64`, `VALUE=BINARY`) is refused with `valid-calendar-object-resource` |
| Task lists | ordinary calendars with `VTODO`, one collection per list (`MKCALENDAR` with `supported-calendar-component-set` `VTODO`; a `VEVENT` in a list and a `VTODO` in a calendar are refused with `supported-calendar-component`). Full life cycle over `PUT` / `If-Match` / `DELETE` with the `sync-collection` tombstones of every other collection. Everything below is in [eri-pim-tasks.md](eri-pim-tasks.md) |
| Mirror | one `.ics` per object (the bytes the client sent, recurrence exceptions included) plus `_all.ics` per calendar and per task list, under `calendars/<owner>/<slug>/`; `rebuild` restores them and the same occurrences come back (tested) |
| Birthdays | **one source: the birthday on the card.** `/v1/calendar` shows a derived, read-only, never-stored calendar ("Birthdays (from contacts)", listed only when someone has a birthday) generated from the cards, and `/v1/crm/birthdays-today` reads the same rows. A `special_date`, a yearly reminder, or an imported birthday feed never becomes an event: a birthday is never listed twice (test: `birthdays_come_from_one_source_and_never_triple`). The derived calendar is **not yet a DAV collection** (only the Brain's API shows it) |

### Recurrence

`eri_pim_core::recur` expands an object inside a window: `RRULE` (`COUNT`, `UNTIL`, `BYDAY` with ordinals such as the last Friday,
`BYMONTHDAY`, `INTERVAL`, ...), `RDATE`, `EXDATE`, `RECURRENCE-ID` overrides (moved and `CANCELLED` occurrences), zones (`TZID`, UTC, a
floating time read in the service zone, an all-day date), and free/busy. **Engine: the `rrule` crate 0.14.0** (MIT OR Apache-2.0; its
tree is `chrono`, `chrono-tz` at the versions already pinned here, `regex`, `log`, `thiserror`).

**Free/busy rule (behaviour change, 2026-12-24).** `recur::busy`, and so the `free-busy-query` answer, counts an occurrence as busy
only if it is timed and not `TRANSP:TRANSPARENT`, or all-day with an explicit `TRANSP:OPAQUE`. An all-day event without `TRANSP`
(a holiday, an "away" banner, a trip marker) is free; before this change it blocked the whole day. Derived events (birthdays and
special dates: `X-ERI-DERIVED`, or `X-ERI-NO-SCHEDULING:TRUE`) are always free, whatever `TRANSP` says. The explicit marker for "this
all-day event does block me" is `TRANSP:OPAQUE`; no other property is read. Note this departs from RFC 5545, whose default for a
missing `TRANSP` is `OPAQUE`, on purpose: the Brain's own scheduling check (`proactive/schedule.py`) already treats all-day events as
information only, and the two now agree. Scheduling free/busy (the iTIP/POST path) is not served yet (phase 6 flag), so this is the
only answer affected.

What the spike really was, so nobody reads more into it: **only `rrule` was run** against hand-computed answers on the invented corpus
(`rust/crates/eri-pim-core/tests/recurrence.rs`: a weekly series with two `EXDATE`s and two overrides across the end of summer time, a
last-Friday rule, `COUNT`, `RDATE`, a leap day, a multi-day all-day series, wall time held across a DST change, a 02:30 occurrence inside
the spring gap read with the offset before the gap, floating and UTC times, cancelled occurrences, hostile rules that must not panic).
It passed all of them, which is why it was kept. The alternatives were judged **without running them**: `calcard` (`datecalc`) would
bring its whole vCard / JSCalendar model with `mail-parser`, `mail-builder`, `hashify` and `ahash` into a crate that must have no send
path, which is more tree than a rule engine needs; an engine of our own would be a few hundred lines to keep right for ordinals, set
positions and DST, with nothing to gain over a maintained one whose tree we already carry. If a real calendar ever shows a rule `rrule`
expands wrongly, the test is where the comparison with another engine starts.

**Time zones.** A `TZID` is an IANA name (`Europe/Rome`), an IANA name behind a path prefix (`/mozilla.org/20070129_1/Europe/Rome`) or a
Windows name from Outlook and Exchange (`W. Europe Standard Time`, mapped by the Unicode CLDR `windowsZones` table, commit and licence
noted in `winzones.rs`); recurrences keep their wall time across a DST change. **A zone that is none of these is read from the `VTIMEZONE` the
object carries** (phase 5, `vtz.rs`): a `STANDARD` and a `DAYLIGHT` observance that repeat every year (`FREQ=YEARLY;BYMONTH=m;BYDAY=nXX`
or `BYMONTHDAY=d`, northern or southern), or one fixed offset. The latest observance of each kind is applied to every year: the history of a
zone whose rules changed is not replayed. A wall time inside the hour that is skipped is read with the offset before the gap, one inside
the hour that is repeated is the first of the two (RFC 5545 3.3.5), a series keeps its wall time across the change, and a `UNTIL` in UTC
is moved onto the zone's clock. A name the databases know always wins over the object's own rules. **Rules this module does not understand**
(a rule that is not yearly, an onset by `RDATE`, two observances of different shapes) leave the zone unresolved: read as UTC, flagged
`tz_unresolved`, the bytes untouched, so such an event can still be an hour or two off in `time-range` matching and in the Brain's lists.
Tests: `crates/eri-pim-core/tests/vtimezone.rs` (summer and winter, the gap, the repeated hour, a southern zone, a weekly series across
the change, `UNTIL`, `EXDATE`, a fixed offset, an unreadable rule, a database name that wins).

Limits on a runaway rule: at most 5000 occurrences per object per window (the answer is cut, never an error); a rule that would make the
engine walk more than 50 000 steps before the window (`FREQ=SECONDLY` from 1970 and the like) is not expanded, the object answers with its
first occurrence only (a device cannot stall a query this way: tested); a rule the engine refuses
expands to nothing for that object (the object is stored and served untouched); `COUNT` and `RDATE` series now have a real
`last_occurrence` in the index (an unbounded rule stays unbounded).

### Scheduling: what is guaranteed in phase 3 and what replaces it

Phase 3 shipped without any scheduling and the tests below still hold **until phase 6 is turned on** (its flag is off by default, and with it
off the server behaves exactly as described here): no `schedule-inbox` / `schedule-outbox`, no `calendar-auto-schedule`, no iTIP or
iMIP, `ATTENDEE` and `ORGANIZER` stored as written, a stored `METHOD` object refused, `DAV: 1, 3, addressbook, calendar-access`.
Phase 6 does not delete these tests: it changes what they pin. With the flag on, the capability and the endpoints exist, and the tests
that matter become the **no-mass-invite** tests (data movement sends nothing, whatever the flag). Phase 3's lint (`no_send_paths.rs`)
is reshaped in phase 6: scheduling and sending names are allowed in exactly one crate (`eri-pim-sched`) and one server module, and the
test fails if the data-path crates (`eri-pim-core`, `eri-pim-store`, the import crates, the mirror and `rebuild`) can reach either.
- **Not proven by a test**: that no packet leaves the process in the data path. That follows from the lint (no client, no process
  spawning, no sending crate or scheduling crate in its tree), not from observing the network.

## Phase 4: import connectors and migration tooling

Runbook: [operate/pim-migration.md](../operate/pim-migration.md). Migration `0034_pim_import` (journal, undo log, review list, per-area writer switch).

- **Split by capability.** `eri-import-fetch` (socket, read verbs) writes a bundle; `eri-pim import` (database, no network) plans and applies.
  The no-send lint forbids sockets in every `eri-pim*` crate, so the transport lives in `eri-connect-http`; `tests/boundaries.rs` keeps
  HTTP, TLS and mail crates unreachable from the crates that write, and the importers' request type free of write verbs. (Two-way calendar sync, a separate crate, changes the guarantee for calendars only: *write verbs exist only behind a grant issued for a calendar explicitly enabled for write, with the global flag on*; the importers never receive one. See [eri-pim-twoway-sync.md](eri-pim-twoway-sync.md).)
- **Plan = dry run.** `build_plan` is pure and deterministic (bundles + mapping + snapshot -> writes + report). `apply` runs it in one
  transaction under the single-writer lock, journaling every record and keeping an undo log; `verify` compares expected and stored `(UID, ETag)` per collection.
- **Privacy.** Attendees are data; a `METHOD` line is stripped; the report has counts and hashes only (a test searches it for every
  invented value); the privacy test imports 60 invited events with a recording transport double and checks read verbs, one origin, request count and untouched bytes.
- **Limits, stated:** plain `http://` only (no TLS stack added); CRM special dates are not read (birthdays come from the card or the CRM birthdate);
  shares/ACLs of the source are not imported; the DB tests need `ERI_PIM_TEST_DSN` and are not in CI of a stacked PR.

## Phase 5: adapters, the signed actor, `VTIMEZONE`

**Adapters (flags off).** `/v1/crm` and `/v1/calendar` in `eri-brain-api` ask `eri-pim` instead of the external service when
`CRM_BACKEND=pim` / `CALENDAR_BACKEND=pim` (default `external`; `brain_api/pim_client.py`). The flags are read at every call, one per
domain, so **rollback is the flag** (`brain-api` also reads `ERI_PIM_URL`, default `http://eri-pim:8800`, and the same `ERI_PIM_ACTOR_SECRET` as the service): set it back and the next request goes to the old service. A route does what it always did first
(authentication and the services guard, so a refused scope keeps its 403 text and `X-Error-Code`), then hands the call over with the
`user_id` it resolved and passes the answer through: JSON, status and `X-Error-Code`. Nothing is written twice (a request goes to
exactly one backend) and nothing falls back silently: if `eri-pim` is down the call answers 502, because a fallback would read, or write,
a store that is no longer the one of record. The in-process callers that used to read the external services follow the same flags:
`/v1/ask` (the CRM layer and the calendar layer), `/v1/today` and the timeline (`_calendar_events_scoped`), the proposals (they call the
CRM routes), and the cache warm-up (skipped for a CRM that is native). Differences a reader can see are in
`rust/bins/eri-pim/DEVIATIONS.md`.
**Pass-through `/v1/pim/{...}`.** The routes of the later phases (relations and the family tree, aliases, interactions, the heatmap, commitments, the
scheduling ledger) have no Python twin, so `brain_api/pim_routes.py` hands them over as they are (GET, POST, PATCH, DELETE), behind its own flag
`PIM_API` (default `off`, read at every call; off answers 404 `pim.api_off`). Auth is the one of `/v1/crm`: `require_actor` after the REST middleware
(`REST_AUTH_MODE`), then `_guard_service` on the `user_id` of the query (or of the body), and the resolved `user_id` is what the service gets, with
the signed actor of `pim_client`. The answer (JSON, status, `X-Error-Code`) comes back untouched; a service with its flag off is a 503, a service
down a 502. Only the first segments `people`, `relations`, `aliases`, `interactions`, `commitments`, `sched` are forwarded (`export.zip` is not).
Tests: `eri-brain-api/tests/test_pim_passthrough.py`.

Tests: `eri-brain-api/tests/test_pim_adapter.py` replays all 59 golden steps through the real route functions with both flags on, against
a stand-in that verifies the signed actor and answers with `expected.json` (the answer the consumer reads must equal it, body, status and
error code, and the external services must not be touched); the Rust half is `tests/golden_*.rs`. A run of the Python adapters against the real
binary (signed requests, an encoded UID, the family scope, an outsider refused) was made by hand for this PR.

**`/v1/crm` for the family scope.** A shared group is an address book and a calendar like any other (`provision family`). Who may use
them is read from the signed actor with the rule of the Brain's services guard: the caller's own scope, a scope in `scopes` that is also
writable (`write_scopes`, so a read-only grant does not open it), nothing in `deny`, and service credentials without limit. An administrator (or an unrestricted token) reaches their own scope and the shared ones (`ERI_PIM_SHARED_SCOPES`), NOT another person's personal scope: that needs the explicit, logged break-glass setting `ERI_PIM_ADMIN_BREAK_GLASS`. Unit tests: `actorauth::tests`.
Tests: `the_family_address_book_and_calendar_follow_the_actors_scopes`.

**The signed actor.** `eri-actorsig` (the proposed contract of #197, carried unchanged in this branch's first commit: merge #197 first and
the rebase drops it) gives `X-ERI-Actor`, `X-ERI-Actor-Ts`, `X-ERI-Actor-Sig` (HMAC-SHA256 over the method, the raw path as sent, the
time, the request id and the actor) and `X-Request-Id`. The service checks the signature in front of every route but `/health`, the
window (+-30 s), and **remembers the signatures it has seen in the window and refuses a repeat** (the crate leaves replay to the caller). No
signature, a bad one, a stale one or a repeated one is the same 403 `pim.actor_required` (the reason goes to the log). The path is signed
as the request line carries it, so a UID with a space, an `@` or a slash must be sent percent-encoded and signed the same way
(`pim_client.seg`). Tests: `tests/actor_auth.rs` (the old headers alone are refused, a signature is bound to its path, method, time and
actor, replay, an encoded UID, the family scope).

**Not done in phase 5.** Birthdays as a DAV collection: the derived calendar has no `sync_seq` and no change log, so a client could only
re-read it whole and every `sync-collection` token would be refused; that is not a cheap addition, and a device that wants birthdays
reads them from the contact cards (phones that show birthdays from contact cards keep doing so). It stays in `/v1/calendar` only. Also not done: the Apple
profile, push, the import connectors (their own branch; tombstone pruning is phase 7).

## Scheduling and invitations (phase 6)

**Decision (after phase 5).** The native calendar is a complete calendar, invitations included. The earlier "nothing is ever sent, by
construction" rule is replaced by safeguards, because the failure to prevent is not "the server can send" but "a migration, a restore or
a device that syncs again mails every attendee of every old event". Everything is **off by default**.

**Who invites what.**
1. A Google-hosted calendar keeps sending its invitations through Google; the native store never duplicates them. The gate refuses any
   event whose organizer is not an address on a domain this installation hosts (`ERI_PIM_SCHED_DOMAINS`).
2. For events that live in the native store, ERI sends and processes invitations: iTIP `REQUEST` / `CANCEL` (and `REPLY` as the answer
   to one), `COUNTER` read and handed to a person, carried by e-mail (iMIP, RFC 6047). Invitations that arrive by mail become inbox items
   (`pim.sched_inbox`); an answer from the verified sender is recorded on the organizer's event.
   **Time zones in a message.** A client without a zone database (iCloud-style) wants a `VTIMEZONE` for every `TZID` in an invitation.
   `eri_pim_core::vtzgen::ensure_vtimezones` adds one, generated from the zone database, for each zone the event uses and does not
   define (a Windows name keeps its own name as `TZID`); `itip::build` and `itip::reply` call it. A zone with one yearly rule gets a
   `STANDARD` and a `DAYLIGHT` observance with an `RRULE`; a zone without summer time gets one fixed observance; irregular zones get one
   observance per change in the year before, of and after the event. The stored object is never rewritten (its bytes stay the truth),
   and the import connectors have no write verb at all, so there is no server-side update there to protect with `If-Match` (the sync engine's writes are always conditional, see [eri-pim-twoway-sync.md](eri-pim-twoway-sync.md)); the
   store's own CalDAV endpoint already honours `If-Match` / `If-None-Match: *`.

**What may cause a message (the rules, in the order the gate checks them).** One person-initiated write, after go-live, to an event
that carries the mark; each message passes `eri_pim_sched::gate::decide`:
1. **Switches.** `ERI_PIM_SCHED_MODE` (`off` default, `dry_run`, `live`), the setting `brain_settings['pim.scheduling'].enabled`, and the
   kill switch `ERI_PIM_SCHED_KILL`; all three are read again at send time and the kill switch always wins. `live` does not start
   until a real sender is wired in (see "The sender"). Dry-run renders the iMIP and records its hash in the ledger; nothing leaves.
2. **Who.** Only a person: `via` of `oidc` (a signed-in session) or `device` (a CalDAV device token), no impersonation, not a service
   credential. An agent, an MCP token, an impersonated session or anything else only **proposes** (`pim.sched_proposal`); a person
   approves with `POST /v1/pim/sched/proposals/{id}/approve`, which is the person's own send.
3. **The mark.** `pim.cal_object.sched_mode` is `'none'` for every row the schema ever had and for every row import, restore or
   rebuild writes (it is the column default and no data-path code names it). Only the service sets `'person'`: on an event a person
   creates after go-live, or when a person explicitly enables invitations on an existing one (`POST /v1/pim/sched/enable`, which sends
   nothing by itself). A new event gets the mark only if it is **new** (no row, no ledger entry for its UID), **not wholly in the
   past**, and its `CREATED` (or `DTSTAMP`) is **not before `live_since`**, the time scheduling was first turned on: this is what stops
   a phone that re-adds the account, or DAVx5 after a reset, from re-inviting everything it uploads.
4. **What changed.** Only what an attendee plans around (time, recurrence, place, status, title), an added or removed attendee, or a
   cancellation implies a message; the same bytes again, a description, an alarm or a re-ordered file imply none. Attendees marked
   `SCHEDULE-AGENT=CLIENT` or `NONE`, and the organizer, are never messaged.
5. **Idempotency and the ledger.** The key is a hash of person, calendar, event, attendee, method, sequence and the state of the event;
   `pim.sched_ledger.idem_key` is unique, so the same intention is never carried out twice, whatever happens to the process. The row
   is written **before** the send and updated after; a crash leaves it `planned`, which is surfaced and never retried by itself.
6. **Limits.** Per person per day, counted in **messages** (default 50, `ERI_PIM_SCHED_DAILY_LIMIT`); and a burst breaker on the writer
   (default 30 writes in 10 minutes from one device token, `ERI_PIM_SCHED_BURST_LIMIT`) which sends the rest to confirmation.
7. **Confirmation.** The first invitation to an address that is not hosted here waits (`pending_confirmation`) until the person
   confirms it (`POST /v1/pim/sched/confirm`); then saving the event again sends it.

**Data movement never schedules** (what the tests pin). Import, migration, restore, `rebuild`, the mirror writer and sync use code that
does not depend on the scheduling crate: `eri-pim-core`, `eri-pim-store` and the importers cannot reach `eri-pim-sched` (a `Cargo.lock`
reachability test), and the binary's own data-path files (`admin.rs`, `mirror_writer.rs`, `contact.rs`, `crm.rs`) do not name it (a
token test). The binary does contain both `serve` and `rebuild`, so the separation inside it is **behavioural, and proven by a test**
rather than by the dependency graph: `tests/sched_safety.rs` runs import-like writes (events with attendees, future and past), a
restore, an export and a `rebuild`, and the mirror writer, with both listeners up and a recording sender in a service whose scheduling is
fully `live`, and asserts zero messages, zero ledger rows and no event with a mark; a second test has a device upload 25 events
twice, and an event dated in the past, with the same result. Synchronous rule: nothing decides "needs sending" from the change log, the
mirror writer or a scan at start-up; the decision is made in the handler of a person's write, after the write succeeded, and a failure
there never fails the write.

**Migration policy** (the importers are the other branch's; this is the rule they must follow): do **not** bring old events into the
live calendar. Import only events that end within the last 30 days and everything in the future (a recurring series with no end counts as
future); older ones stay as a **read-only archive** in the plain-file export (`.ics` under `archive/`, which `rebuild` ignores), never
in the live calendar, so nothing old can ever invite. Imported events are stored with `sched_mode = 'none'` by construction.

**The sender.** `eri_pim_sched::outbound::Outbound` stays minimal (person, mailbox, the whole message, an envelope, an idempotency key). The
real one is `eri-imip-bridge::EngineOutbound`, a crate of its own that no `eri-pim*` package depends on (so the data path still cannot
reach a sender, and `no_send_paths.rs` is untouched): it hands the message to ERI Mail's `Engine::send_prepared` (the internal interface of
`docs/dev/eri-mail-send-contract.md`). The process that hosts the mail layer owns the `Engine`; it builds the adapter and calls
`Sched::from_env_with(store, Some(outbound))`. Without one, `ERI_PIM_SCHED_MODE=live` still refuses to start. What the mail layer adds on its
own: the person's per-mailbox `send_enabled`, its kill switch, its limits, the audit and its own idempotency claim (a replay is one send).
What the adapter adds: only an iMIP message leaves (a `text/calendar` part with `method` REQUEST, CANCEL or REPLY), recipients are the
attendees the scheduling code planned (a smuggled Bcc is refused by the mail layer), and the outcomes map as follows:

| mail layer | adapter | ledger |
|---|---|---|
| sent (or a replay) | `Ok` | `sent` |
| its dry run, its kill switch, the person's send switch off | `Held` | `suppressed` (a dry run is never a delivery) |
| rate limited, unreachable | `Transient` | `failed`, reason `transient: ...` (nothing retries by itself) |
| rejected, unknown mailbox, not an iMIP message | `Refused` | `failed`, reason `refused: ...` |
| outcome unknown (may have left) | `Unknown` | `failed`, reason `outcome unknown, do not resend` |

In this repository the adapter is tested against the real `Engine` with a scripted provider; `eri-mail` (the host) does not call it yet,
and the PIM service and the mail service are separate processes, so the cross-process path (an HTTP call into the mail layer) is the open
step before `live` can be used.

**Mail that arrives (phase 6b).** The mail layer hands over `{user_id, sender, mime}` (the whole mail, RFC 5322) or `{user_id, sender, ics}`
to `POST /v1/pim/sched/inbound` (service credential only). `imip::extract` finds the first calendar part (a `text/calendar` part or an
`.ics` attachment, nested multipart, base64 or quoted-printable; bounded: 4 MiB, 6 levels, 64 parts); the `method` the part announces must
equal the calendar's own `METHOD`. An answer (REPLY) whose `ATTENDEE` is the verified sender is recorded on the organizer's event
(`PARTSTAT`), sends nothing; everything else becomes an inbox item. A mail delivered twice is one item. The person reads
`GET /v1/pim/sched/inbox` (sender, title, start, and whether the sender is the organizer the calendar names) and
`POST /v1/pim/sched/inbox/{id}/accept` or `/dismiss` (a person only: an agent or a service gets 403). Accepting a REQUEST creates the event
in the person's own calendar, or replaces it if the sequence is higher and the organizer is the same; a CANCEL marks the event
`CANCELLED`; an invitation whose organizer is not the verified sender, a stale update and a counter-proposal are refused. The accepted
event is written through the data path: `METHOD` and any `X-ERI-*` property the outsider wrote are dropped, `sched_mode` stays `none`,
**nothing is sent, not even an answer to the organizer** (the answer is a message of its own and a later step). Tests:
`tests/sched_imip.rs`, `crates/eri-pim-sched/tests/imip_extract.rs`.

**Interoperability (reconstructed from documented behaviour, not tested on devices).**
- *Apple (Calendar on iOS and macOS):* a client that sees `calendar-auto-schedule` stops sending iMIP itself and relies on the server.
  This phase does **not** advertise it, so Apple Calendar keeps treating invitations as the organizer's own job and sends nothing
  through this server; the invitations ERI sends are those of events saved with attendees, as above. The collections (`schedule-inbox` / `schedule-outbox`) now exist while scheduling is on; advertising
  `calendar-auto-schedule` (with `schedule-tag` and `SCHEDULE-STATUS`) is the next step and must land together with the
  statuses, or a refused invitation would look sent.
- *DAVx5 / Android:* DAVx5 does no scheduling of its own; an event with attendees saved on the phone reaches the server as a plain PUT
  and is handled by the gate (a new one by a person can invite, an upload of older events cannot).
- Both families re-upload their calendars when an account is added again: that is the case the `live_since` and "new" rules exist for.

**CalDAV scheduling collections, the read side (phase 6c).** Code `dav/sched.rs`; tests `tests/dav_sched_boxes.rs`. Present **only while
scheduling is effectively on** (mode `dry_run` or `live`, the setting on, the kill switch off, read at every request): off, every URL
below is a plain 404, the principal points nowhere, the calendar home does not list them, as in phase 3.
- `/dav/calendars/<me>/inbox/` (`schedule-inbox`): one `.ics` resource per item of the scheduling inbox that is still new (what arrived by
  mail), `GET` returns the message as it came (with `method=` in the content type), `DELETE` dismisses it (the same as
  `POST /v1/pim/sched/inbox/{id}/dismiss`, `If-Match` honoured) and sends nothing. Nothing can be `PUT` there. A client that wants to
  accept an invitation writes the event into its calendar like any event (data movement: no mark, no message).
- `/dav/calendars/<me>/outbox/` (`schedule-outbox`): `POST` of an iTIP `REQUEST` with a `VFREEBUSY` is answered with a
  `CAL:schedule-response`: one `<response>` per attendee, `2.0;Success` with a `VFREEBUSY` (busy periods only, no title and no guest)
  for an address that belongs to a person (`ERI_PIM_SCHED_ADDRESSES`) **whose calendar the caller can already read** (their own, or one
  shared with them), `3.8;No authority` for another person's, `5.3;No scheduling support for user` for an address not hosted here,
  `3.7;Invalid calendar user` for anything that is not a mail address. The organizer must be the caller; the window is at most two
  years; at most 50 attendees. Any other message (an invitation, a cancellation, garbage) is `403 valid-scheduling-message`: a client
  that posts an invitation to the outbox gets a refusal, not a silent success.
- The principal answers `schedule-inbox-URL`, `schedule-outbox-URL` and `calendar-user-address-set` (its principal URL and the configured
  `mailto:` addresses of that person, never anybody else's) when they are asked for by name; the calendar home lists both collections at
  `Depth: 1`. `inbox` and `outbox` can no longer be the slug of a calendar (`MKCALENDAR` refuses them).
- The structural guarantee: `dav/sched.rs` is a reader. `no_send_paths.rs` names it as the third place where scheduling words may appear
  and fails if it names the sender, the gate's execution, the ledger or a write of an event. The tests install a recording sender in a
  `live` service and assert, after every call, no message, no ledger row and no event with a mark.
- Still **not advertised**: `calendar-auto-schedule` (see below).

**The answer an attendee sends from ERI (phase 6d).** `POST /v1/pim/sched/rsvp` with `{uid, partstat}` (`ACCEPTED`, `DECLINED` or
`TENTATIVE`; a person only, an agent or a service gets 403). Code `sched/routes.rs` and `Sched::rsvp`; tests `tests/sched_rsvp.rs`.
1. The person's own copy records it: the `PARTSTAT` of their own `ATTENDEE` line (an address from `ERI_PIM_SCHED_ADDRESSES` that the
   event lists), written through the data path with `If-Match`. That write invites nobody and marks nothing. `409` if the person is
   not an attendee (`pim.not_an_attendee`), is the organizer (`pim.you_organize`) or the event has no organizer.
2. Then, scheduling being on, **one iTIP `REPLY` goes to the organizer, and to nobody else**, as iMIP, through the same ledger and
   switches as an invitation: `off`, the kill switch and a non-person never send; the key (person, calendar, event, organizer, `REPLY`,
   sequence and a hash of the answer) makes the same answer to the same request one message whatever happens to the process, while a
   changed answer is a new message; the daily limit counts it; `dry_run` renders and records its hash and sends nothing; a `live` answer
   rechecks every switch immediately before handing over. The sender's outcomes map to the ledger exactly as for an invitation.
3. The organizer must be an address the person already deals with: hosted here, confirmed (`POST /v1/pim/sched/confirm`), or the sender of
   an invitation to this event that they accepted from the inbox. A stranger organizer leaves a `pending_confirmation` row and nothing
   is sent; answering again after confirming sends it.
The answer to the call is `{"answer": sent | dry_run | pending_confirmation | suppressed | duplicate, "reason"}`; the person's copy has
recorded the answer in every case. Nothing else can produce a `REPLY`: import, restore, rebuild, the mirror writer, sync and a device that
uploads the same event again do not call this code (`tests/sched_rsvp.rs` re-uploads the answered event and counts the sender's calls).

**The hand-off contract for the mail layer (`/v1/pim/sched/inbound`).** One call per mail that carries a calendar part, made by the mail
service with its own service credential (a person's session, an agent token or an impersonation gets `403 pim.service_only`; through the
Brain's `/v1/pim/{...}` pass-through the route does not exist: a `404` that never leaves the process, like `sync/runner`, so the mail service signs its own
service actor straight to eri-pim). Body: `{"user_id": <the mailbox's owner>, "sender": <the address the mail layer has *verified* as the author>, "mime": <the whole
RFC 5322 mail>}` or `{"user_id", "sender", "ics"}` when it already holds the calendar text. `sender` is the only identity eri-pim trusts: the
organizer or attendee a calendar *names* is compared with it and never the other way round, and everything in the mail (title, notes,
attendee lines) is untrusted text. Answers: `200 {"applied": true}` (a REPLY from the verified attendee, recorded on the organizer's event;
nothing is sent); `200 {"applied": false, "inbox": <id>[, "duplicate": true]}` (an item for the person to read; the same mail twice is one
item); `404 pim.disabled`; `403 pim.service_only`; `422` for a missing field, no calendar part, a part whose announced method differs from
the calendar's own, or text that is not a scheduling message; `500 pim.database`. The call never sends anything and never accepts for the
person: an invitation becomes an event only when the person accepts it (`POST /v1/pim/sched/inbox/{id}/accept`), and the answer to the
organizer is the person's separate act (`POST /v1/pim/sched/rsvp`, above). A mail layer that retries a failed call is safe (idempotent).
Tests: `tests/sched_imip.rs` (Rust side) and `tests/test_pim_passthrough.py` (the Brain forwards `rsvp` as the person and does not carry
`inbound` at all).

(Attendees on `/v1/calendar` writes are done: guests and linked people, invitations only with `send_invitations`, `tests/calendar_guests.rs`.)

**Not done in this phase (and said so).** `calendar-auto-schedule`, `schedule-tag` and `SCHEDULE-STATUS` on the attendees (the next
step: they must land together, and `calendar-auto-schedule` only in `live`, because a client that sees it stops sending invitations
itself); the mail layer's call to `/v1/pim/sched/inbound` (a contract: the endpoint exists and is held by tests); the cross-process call
from the PIM service to the mail host; releasing pending messages by themselves after a confirmation (a person saves again).

## Phase 7: hardening

Contract tests and small fixes drawn from a comparison with how other servers get these things wrong (their behaviour observed and
the RFCs read; no code was taken from any of them, and none of them is named here):
- **Sync (RFC 6578).** `tests/hardening.rs`, for address books and calendars alike: a first synchronisation carries no tombstones; a
  token this server never gave (from the future, another collection, another server, malformed) is `403 valid-sync-token`; a truncated
  answer is a `507` with a token that resumes, nothing lost and nothing twice; on an incremental answer, floor, head and the changes are read in
  **one `REPEATABLE READ` snapshot** (`Store::sync_view`; the first sync and the pages of a truncated one still list the collection
  outside it, which can at worst repeat an item on the next incremental answer, never lose one). The test of the snapshot watches
  for a change newer than its token while writes happen, and calls the store function: that the handlers use it is covered by the
  sync tests above; `sync-level: infinite` is a plain 400.
- **Bytes and ETags (RFC 4791 5.3.4).** A PUT's answer carries the ETag of the stored bytes, which are the bytes sent (a corpus of
  what re-serialisers lose: an ordinal `BYDAY=1MO`, a title folded at an awkward place, an `X-` property, a stale `DTSTAMP`, lower-case
  parameters); a GET gives the same ETag and a 304 to `If-None-Match`; an existing resource answers a PUT with 204. **The same bytes
  again are a no-op**: no change-log entry, no token move, nobody told to download again (a device that re-uploads its whole calendar
  no longer makes every other device re-read it). The derived birthday calendar has the same identity on every read and loses an event
  when its card loses the date.
- **Logs.** `tests/log_redaction.rs` puts a canary into the Authorization header, a good and a wrong token, the body, the query, a path
  segment and an e-mail address, through accepted, refused and malformed requests on both listeners, with the subscriber at the lowest
  level, and fails if any of it reaches a log line. An error text from the database is no longer written by the scheduling code.
- **Clients.** Quirks of Thunderbird, of an Android sync app writing 4.0 cards and of Apple Contacts are fixtures
  (`eri-pim-dav-devices.md`, section 5). One is a pinned **known limit** (a plain GET by Apple Contacts of a 4.0 card).
- **Apple profile.** `eri-pim profile` (structure only).
- **Push.** Requirements only: [eri-pim-push.md](eri-pim-push.md). Nothing is announced or implemented.

**Operations.** Code: `rust/bins/eri-pim/src/ops.rs`, `rust/crates/eri-pim-store/src/ops.rs`; tests `tests/ops.rs`.
- **Tombstone pruning.** A background job (`ERI_PIM_TOMBSTONE_DAYS`, default and minimum 90; `ERI_PIM_PRUNE_INTERVAL`, default 3600 s)
  removes change-log rows older than that, **from the start of each collection's log only**, so the floor (`min(seq) - 1`) moves
  up and what stays is one unbroken tail. A row is never removed before the plain-file mirror has written it (`seq <= exported_seq`,
  when a mirror is configured) or before every enabled two-way sync link has handled it (`local_seq` of its state; a link with no
  state yet protects the whole log). A device whose token fell under the new floor gets `403 valid-sync-token` and starts over: that is
  the contract of RFC 6578 and what the floor was built for. `pim.change_log` is not read by anything else.
- **Health.** `GET /health` now makes a bounded (2 s) round trip to the database and reports `database: {ok, latency_ms}`; a failed
  round trip is `503 degraded`, with the mirror lag rule unchanged.
- **Metrics.** `GET /metrics` on the API listener (internal, unsigned like `/health`, never published): Prometheus text, counts only:
  database up and latency, requests by listener and status class, rows of the change log and tombstones, the oldest change's age,
  scheduling ledger rows by status, export lag, pruning runs, rows removed and errors. No label carries a person, a UID, a path or an
  address (tested).
- **Request ids.** Both listeners answer with `X-Request-Id`: the client's own when it is 1-64 of `[A-Za-z0-9._:-]`, otherwise a
  generated one. The request is not rewritten (the actor signature covers the id the caller sent).

Not done: per-account 3.0 serving.

## Tests in this PR (phase 0)

```sh
cd rust && cargo test --locked -p eri-pim-core        # codec, hostile input, mirror round trip, no-send lint
cargo clippy --locked --workspace --all-targets -- -D warnings && cargo fmt --all --check
cargo deny --locked check licenses bans sources
python3 shared/pim-golden/gen.py --check              # the oracle; also eri-brain-api/tests/test_pim_golden.py
python3 scripts/migrations_gate.py && python3 scripts/migrations_roundtrip.py   # real Postgres, Docker
python3 -m pytest packages/brain_core/db/test_pim_migration.py
```

## Open decisions

1. **Migration number.** `0033` is also claimed by draft #165; whoever merges second renumbers (decided: PIM keeps 0033).
2. Decided in P3: recurrence engine = the `rrule` crate (see "Recurrence" for what was compared).
3. Decided: device-token prefix `erip_` (scope `pim`); ports 8800/8801 (re-check they are free at deploy); `rebuild` skips hand-edited
   files and lists every one, `--accept-edited` takes them.
