# Migrating contacts and calendars into ERI PIM (operator runbook)

Design: [eri-pim.md](../dev/eri-pim.md), "Phase 4". Hosts, names and paths below are invented (`dav.example.test`, `crm.example.test`).

External services stay **supported as optional connectors**: an *external address-book connector* (any CardDAV/CalDAV server) and an
*external CRM connector* (a personal-CRM REST API). The native store is the default; a connector is only a way to bring data in
(or to keep a shadow copy until you cut over).

## What it can and cannot do

- **Read-only toward the source** (an import never writes to a source; keeping a calendar in step both ways is a different, opt-in feature: [pim-calendar-sync.md](pim-calendar-sync.md)). Two programs, on purpose:
  - `eri-import-fetch` has the only socket. Its verbs are `GET`, `PROPFIND`, `REPORT` (a closed type: a write cannot be expressed).
    It writes a **bundle** file (mode 0600, personal data: delete it after the run).
  - `eri-pim import` reads bundles and writes schema `pim`. It has **no network and no mail code**.
- **No invitation can leave.** Attendees and organisers are stored as plain bytes; nothing in the importer schedules, replies or
  sends. Tests: `eri-pim-import/tests/no_invitations.rs` (recording transport double: read verbs only, one origin, expected request
  count, bytes untouched), the build-time lint `eri-pim-core/tests/no_send_paths.rs` (scans this crate too) and
  `tests/boundaries.rs` (no HTTP client, TLS or mail crate reachable from any crate that writes the database).
- **Never import into the mail server's own DAV, and never "import back" into the old service.** The mail server's DAV can do
  scheduling and send messages on a write. The only targets are ERI's native store and, for rollback, a service whose mail sending
  you have switched off first.
- Plain `http://` only in this release (the sources are on the internal network). An `https://` URL is refused with
  `tls_not_supported`: put the source behind a trusted-network address, or add a TLS transport in a follow-up.

## Steps

0. **Start the service** (once, before the steps below; it stays switched off): create the role `eri_pim` and the two secret files
   (`database-url`, `actor-secret`) in `ERI_PIM_SECRETS_HOST_DIR` (default `./pim/secrets`, readable by uid 10006), apply migration
   `0033_pim_schema` with the Brain's tooling, then `docker compose --profile pim up -d eri-pim`. With `ERI_PIM_ENABLED=0` (the default)
   it serves only `/health`. The commands below run in the same image, for example
   `docker compose --profile pim run --rm --no-deps eri-pim export --out /data/before-import.zip`. For step 6 stop the service first
   (`docker compose stop eri-pim`), run the import with `run --rm`, then start it again. The external-calendar sync runner is a
   separate profile (`pim-sync`) and is not needed for the migration.
1. **Backup**: `eri-pim export --out before-import.zip` and a database dump. Keep both until the 30 days are over.
2. **Migration**: apply `0034_pim_import` with the Brain's tooling (adds the journal tables only).
3. **Mapping file** (`map.json`): which source collection goes where.

   ```json
   {
     "source_id": "suite-1",
     "scope": "alice",
     "owners": {"alice": "alice"},
     "books": {"/dav/addressbooks/alice/main/": {"slug": "contacts", "priority": 0},
               "/dav/addressbooks/alice/extra/": {"slug": "contacts", "priority": 1}},
     "calendars": {},
     "skip_collections": ["birthday"],
     "google": "skip",
     "avatar_markers": ["/avatar"]
   }
   ```

   A collection that is in neither `books`/`calendars` nor owned by a principal in `owners` is **not imported** (it goes to the review
   list). Collections whose key or name contains a `skip_collections` word are derived data (generated birthday calendars) and are not
   imported. A calendar that holds events and tasks is split: events to `<slug>`, tasks to `<slug>-tasks` (`tasks_slug`); `VJOURNAL` is skipped and counted.
4. **Fetch** (read-only; secrets in environment variables or `_FILE`, never arguments). The fetcher ships in the `eri-pim` image as a
   second program: run it once with `docker run --rm --name tmp-pim-fetch --entrypoint /eri-import-fetch -v <secrets dir>:/run/secrets:ro
   -v <bundle dir>:/out --network <network that reaches the source> <eri-pim image> dav ... --out /out/dav.json` (the image has no shell,
   so pass the arguments directly):

   ```sh
   ERI_IMPORT_PASSWORD_FILE=/run/secrets/dav eri-import-fetch dav --source-id suite-1 --base http://dav.example.test:8080 --start /dav/ --user alice --out dav.json
   ERI_IMPORT_TOKEN_FILE=/run/secrets/crm   eri-import-fetch crm --source-id suite-1 --base http://crm.example.test --out crm.json
   ```
5. **Dry run** (the default; one READ ONLY transaction, nothing is written):

   ```sh
   eri-pim import run --mapping map.json --bundle dav.json --bundle crm.json --report dry.json
   ```

   **No calendar is created by accident.** When the plan would create a calendar collection that does not exist yet (a mistyped
   `slug`, a source calendar slugified through `owners`), `run` refuses, dry run included (exit 5, the line starts with `REFUSED`):
   fix the mapping so every calendar lands in an existing collection, or pass `--create-missing` when a new one is wanted. A second
   run creates nothing and needs no flag. Address books are not affected. When you map into collections that already exist, leave
   `owners` out: it slugifies every unmapped source calendar into a new collection, while an unmapped one without it only goes to the review list.

   The report holds counts, aggregate hashes (per collection: UID set, content), reason codes and run-salted opaque ids. **Never** a name,
   UID, href, slug, number, address or text. The real keys of what needs a person are in `pim.import_review` (and `status`).
6. **Apply** (stop `eri-pim serve` first: the single-writer lock refuses a second writer; start it again after):

   ```sh
   eri-pim import run --mapping map.json --bundle dav.json --bundle crm.json --apply [--mode shadow|final] [--prune]
   ```

   One transaction: all or nothing. The run ends with a verification (fresh plan has nothing left to do, and per collection the
   hash of the expected `(UID, ETag)` pairs equals the target's); exit 4 if it fails. `eri-pim import verify ...` repeats it any time.
7. **Review** `pim.import_review`: unmapped collections, CRM contacts without a card, ambiguous matches, UIDs taken by native
   records, photos over the 256 KiB cap, attachments stripped, `to_review` notes. Nothing is merged or published automatically.
   A person settles the notes and the «contact had no card» items from the contacts page (a card's «Notes to review», or the
   «Review imported notes» banner above the list): confirm a note to let it into search and the assistant, or keep it private;
   the other items stay in the table for the operator. Each action leaves an audit row (`pim.review_audit`, ids only). No SQL needed.

## Rules the importer applies

| Topic | Rule |
|---|---|
| Identity | UID inside the target collection; then phone (E.164) and e-mail keys, hashed in memory. A CRM contact is linked to a card by the CRM's UUID, else by one shared key **and** the same name. Ambiguous = review, never merged. |
| Precedence | Card fields come from the address book; notes, interactions, reminders, tags from the CRM. The CRM's integer ids are kept for people, notes, interactions and reminders (sequences are moved above the maximum). |
| Idempotent | The match key is UID + hash of the transformed bytes. A second run writes nothing and moves no sync token. A record edited in pim since the import is **never overwritten** (`changed_in_target`); one deleted there is not resurrected. After a `rebuild` (journal lost) existing equal records are **adopted**, not duplicated. |
| Provenance | `pim.import_record`: source id, record key, source and target hash, `imported_at`, run id, per record. |
| Fake avatars | URI photos containing an `avatar_markers` word are dropped (the CRM's 622 placeholders); inline photos are kept; an inline photo over 256 KiB is dropped and reviewed (a phone could not `PUT` it back). |
| Notes | Every note **without** the fact marker is `to_review` (sensitive: out of the RAG and answers) until a person reviews it; a mention of a messaging app is counted in the report. With the marker the header decides. |
| Birthdays | One source: the card's `BDAY`. The CRM's birthdate fills it only when the card has none; a differing one goes to review (card wins). CRM yearly reminders that repeat a birthday are not imported. Generated birthday calendars are skipped. |
| Tasks | `VTODO` objects go to their own task list (a calendar whose only component is `VTODO`). Shared lists: the sharing is **not** imported (principals are not guessed); re-create it as ACL between ERI users after the import. |
| Calendars with invitees | Stored byte for byte. A `METHOD` line (a stored scheduling message) is stripped and counted; inline binary `ATTACH` is stripped, counted and reviewed. |
| Event window | Only events from **30 days back** plus all future ones enter the live calendar (`--window-days N`, `none` = no window; measured from the run's clock). An older event is **never** imported: it is exported as a read-only `.ics` file (name = hash of the UID, mode 0400, never rewritten) into `--archive-dir DIR/<source id>/`, outside the database and the live calendar. `--apply` refuses to run when events fall outside the window and no archive folder is given. Tasks are not windowed. A **recurring series is kept whole** (and counted as `objects.series_kept_started_before_window`) when it has no known end (open `RRULE`, `COUNT` or `RDATE`: the end needs expansion) or its last occurrence is inside the window, even if it began long ago; a series that ended before the window is archived. |
| No scheduling | Every imported object is flagged by the view `pim.import_no_scheduling` (and `objects.no_scheduling` in the report). When scheduling (iTIP/iMIP) exists, it must refuse every object in that view, whatever its `ATTENDEE` lines say. Re-running the import, a rollback and a rebuild write the same bytes and send nothing (tested). |
| Google calendars | A calendar read from a Google-hosted source (the origin the bundle recorded ends in `google.com`, `googleusercontent.com` or `googleapis.com`) **stays on Google**: it keeps sending its own invitations there and the native store never duplicates them. By default it is not imported (`google.skipped` in the report, `google_stays_on_google` in the review list). `"google": "mirror"` in the mapping asks for a **read-only copy** (`google.mirrored`): same window, same no-scheduling mark, and **never cut it over** (cut-over would make the copy writable, and nothing is ever written back to Google). Books are not affected. |
| Imported calendars | Created as read-only feeds (`source = import`) so phones added during the shadow phase cannot edit them; they become normal calendars at the cut-over. |

## Dual run with ONE writer

- **Shadow (1-2 weeks)**: the importer is the only writer of the imported collections; repeat `run --apply` (nightly if you like). Test
  phones read the ERI account. Nobody edits imported collections in pim; if someone does, the edit is kept and reported.
- **Cut-over per area** (the switch):
  1. make the old source read-only (revoke app passwords, stop sync pairs, switch off its reminders and mail);
  2. last `run --apply --mode final --prune`, then `verify`;
  3. `eri-pim import cutover --source suite-1 --area contacts|calendar` (the importer now refuses that area; calendars become writable);
  4. set `CRM_BACKEND=pim` / `CALENDAR_BACKEND=pim` for brain-api and start the service with `ERI_PIM_ENABLED=1` and `pim.enabled` true.
- **Rollback**:
  - undo an import run: `eri-pim import rollback --source suite-1 --run N` (only the **last** applied run; changes are written
    through the normal path so clients see coherent sync tokens; a record that moved after the import is left alone and counted, exit 3);
  - undo a cut-over: flags back, `eri-pim import cutover ... --reopen`, then export from the mirror and, **only after switching off the old
    service's own mail sending**, load it there. Keep the pre-import zip as the last resort (`eri-pim rebuild` into an empty database).

## Things to check

- Before `--apply`: `people.linked` against `people.crm_only` must match what you expect (a CRM contact is linked to a card by UUID,
  else by a shared phone or e-mail; several candidate cards = `ambiguous_match`, review only, no card is made). Tune `avatar_markers`
  until `photos.uri_kept` is about 0: a kept URI points at a host that will be switched off.
- `map.json` holds source paths and principals: treat it as private, like the bundles. Imported **address books** are not read-only
  during the shadow phase (calendars are): a device write shows up as `changed_in_target` and is kept.
- Rollback goes newest-first; empty nightly runs are recorded as runs, so step back through them.
- After restarting the service, check `GET /health` (export lag).
- After a cut-over of an area the plan lists `area.cut_over.<area>` and writes nothing for it.

## Reading the output

Exit codes: 0 ok, 3 something was left alone, 4 verification failed. Output lines are counts and codes. Keep `dry.json`; delete the bundles.

## Tests

`eri-pim-import/tests/calendar_migration.rs` runs the rules on invented ICS fixtures: all-day events (the exclusive end day), zoned events around the cutoff, `COUNT`, `UNTIL`, `EXDATE` and `RDATE` series, attendees that are never invited, a second run that changes nothing, a report that holds counts only, per-calendar mapping and the Google rule. `cd rust && cargo test --locked -p eri-pim-import`.
