# ERI Contacts: from an address book to the people side of a CRM (roadmap)

Status: **direction and data model. Phases C0 (this document and migration 0036), C1 (relations), C2 (interactions and commitments), C3 (proposals about people) and C4 (photos together) are built**, each behind its own setting that is off by default. Names in the examples are invented.

## What the contacts page becomes

One page per person that answers: who is this to me, how are we related to each other people I know, what have we done together, what
is open between us, and what should I do next. It stays a normal address book underneath (the cards are standard vCards, readable by
any phone); the extra knowledge lives in the Brain's data beside the cards and is exported with them as plain files.

## The model (migration 0036, flag `pim.relations` off)

- **Relationships.** `pim.relationship` keeps its row and its free `kind` text (the external CRM's word, still printed as
  `relationship.name`). New: `type_code` (a row of `pim.relation_type`), `side` (`maternal` | `paternal`, only for the types that have
  one), `term_gender` (see below) and `source` (`manual` | `import` | `proposed`).
  - A row `(A, B, T)` reads "A is T of B". The inverse (B is the `child` of A) is **derived**, never stored twice; kinship that can be
    computed (a parent's parent) is never stored at all. The view `pim.relation_edge` shows every edge once, canonical (a stored `child`
    row appears as the `parent` row it implies; a symmetric pair with the smaller id first), so an import that wrote both directions of
    every pair collapses to one; `pim.relation_edge_both` gives both readings for walking the tree.
  - Types: partner, spouse, parent/child, sibling, grandparent/grandchild, uncle-aunt/nibling, cousin, parent-in-law/child-in-law,
    sibling-in-law, friend, colleague, neighbour, acquaintance, other. Every type has an inverse (a symmetric one is its own); `side`
    is meaningful for grandparent, uncle-aunt and cousin and refused elsewhere (the service enforces it: a CHECK cannot look across tables).
  - **Kinship is relative to the person asking.** In a shared scope one member's grandmother is another's nobody. A request is resolved
    only along edges that end at the caller's own `self` person.
- **Aliases.** `pim.person_alias`: nicknames, former names and labels ("grandma Dora"). A label belongs to the person who uses it
  (`seen_by_person_id`); a nickname anyone would use has none.
- **Kinship words are locale data**, not a table: `data/kinship/<locale>.json` in `eri-pim-core` (Italian and English ship; Italian is
  the first-class one), each with the words (nonna, nonno, zio, zia, cugino, grandma, aunt...), their relation, their side
  (nonna materna) and their grammatical gender. ERI keeps no gender for a person, and kinship words in several languages carry one, so
  an edge may carry `term_gender` (`f`/`m`) for the *word for the elder party* of an asymmetric type; no word on the edge means "either".
- **"Who do you mean?"** `eri_pim_core::relations::resolve` returns `Unique`, `Ask(candidates)` or `NotFound`. "Call grandma" with two
  grandmothers asks; so does "grandpa" when one candidate's edge has no gendered word (it could be either); "grandma Dora" or "Dora"
  answers the question (`follow_up`); a side ("maternal grandma") narrows only when the edge has one.
- **Interactions.** `pim.interaction` gains `source` (`manual`, `call_note`, `call_transcript`, `messaging`, `mail`, `photo`, `import`),
  `occurred_at` (the exact instant when the source knows it; `happened_at`, a date, stays what `/v1/crm` reads), `external_ref` (a pointer
  into the source, never its text; unique per person and source, so a re-run of an ingest never doubles) and `recording_consent`.
- **Commitments.** `pim.commitment`: what somebody asked or what was promised, `owed_by_me` / `owed_to_me`, a due date, a status born
  `proposed`. An agent may only insert `proposed`; only a person moves one to `open`, `done` or `dismissed`. (The service's rule; the
  table cannot know who is asking.)
- **Photo link.** `pim.photo_link`: the id of a person in a photo service, inside that service's account (two family members have two
  id spaces). The link and nothing else: no photo, thumbnail or face data is stored here, and photos are shown from the service.
- **Heatmap.** `pim.interaction_day (person, day, kind, n)`: a derived aggregate of things that happened together, by kind (call,
  message, mail, meeting, event, note, photo), rebuildable from the interactions, the linked events and the photo days. Pure functions in
  `eri_pim_core::heatmap` give a year of days with a weight and a level (0..4), a kind filter, the last contact, and the current and
  longest streak (a day that is not over yet does not break a streak; a future event is not contact yet).
- **Linked people (no invitation).** An event can name a person in two ways: `ATTENDEE`, an invitation (phase 6: iTIP, iMIP, the gate),
  or a **link** ("lunch with Dora"), which can never produce a message. The link is the private property
  `X-ERI-LINKED-PERSON:urn:eri:person:<card uid>`: not an address, not an `ATTENDEE`, and `SCHEDULE-AGENT=CLIENT` is not what keeps it
  quiet (the scheduling code never reads it, never copies it into a message, and a test sends an event that carries both). The bytes
  of the event are the truth and the mirror files carry them; `pim.event_person_link` is a derived index (kept by every write,
  remade by `rebuild` and by a re-index) that feeds the contact's **micro calendar** (the events linked to the person, at the bottom of
  the card) and the heatmap. A value that is an address, not a person reference, is ignored: it is not a link and not an attendee.
  What a foreign client does with an unknown `X-` property is not guaranteed: most keep it, some drop it when they edit an event. If one
  drops it, the next bytes no longer carry the link and the index follows (the link is gone); nothing is sent either way. One that
  rewrites the link into an `ATTENDEE` has made an invitation of its own, which the gate treats like any other write.
  Limits: a link resolves only against the cards of the calendar owner's own address books (an event of a shared calendar that names
  a personal card links nobody until the card is in that scope); the heatmap counts an event on the UTC date of its start (an event
  just after local midnight counts on the previous day; the service zone is a later refinement).

## The plain files and the card

- `brain-data/<scope>.json` is the **authority** for relations, aliases, commitments, photo links and the source of an interaction (the
  typed fields travel as small sidecar lists keyed by the existing ids, empty and omitted when there is nothing, so a mirror written before
  this phase is byte-identical and still loads). `rebuild(export(t)) == t` holds with them (tested with a sided, termed, aliased tree).
- A mirror written by this version is refused by an older binary (unknown fields), and this version refuses to restore it into a database
  without migration 0036 rather than drop the tree silently. Rolling back the migration therefore means exporting first and rebuilding
  with the same version.
- **vCard `RELATED`.** `related_lines` can write `RELATED;TYPE=<standard type or kin>;X-ERI-RELATION=<code>[;X-ERI-SIDE=..][;X-ERI-TERM=f]:urn:eri:person:<card uid>`
  for a combined export or a client that wants them (the standard has no grandparent: it travels as `kin` plus the exact relation).
  The stored bytes and ETags of a card are never rewritten, and `rebuild` **does not read `RELATED` back as relations**: otherwise
  an export would double the tree. `from_related` exists for an import, and returns **proposals** for a person to confirm.

## Phases

| Phase | Content |
|---|---|
| C0 (done here) | The model above, the pure functions, the golden fixtures, the mirror format, this roadmap. Nothing is read or written by a route. |
| **C1 Relationships and the family tree** (routes done here, behind `pim.relations`; the import of the external CRM's relations is NOT part of it) | Routes to add, change and remove typed relations (the service writes the canonical orientation and enforces `side`); the family tree on the card; aliases; "who do you mean?" in the assistant ("call grandma" asks which, accepts "grandma Dora"); import of the external CRM's relations (see Migration). |
| **C2 Interactions timeline and commitments** (routes done here, behind `pim.interactions`; the ingest from the messaging bridge, mail and the photo service is described in "C2 ingest" below) | The timeline per person from manual notes, call notes added after a call, messages (the messaging bridge already reaches the Brain: read access exists), mail and photos; each with a source, a date, a summary and a pointer. Commitments extracted as **proposals** ("asked you to do X, not done yet"). The heatmap and the micro calendar with their read API (year, kind filter, last contact, streak). Recorded-call transcripts only if the person records, see Privacy. |
| **C3 Proactive signals** (Python / AI side; built, behind a per-person setting, off by default, see below) | Proposals only, within quiet hours, always approved by the person: "you have not heard from Dora in a while", a birthday coming with a draft greeting using what they told you they like, an open commitment with a suggested message. Nothing is sent; a draft is shown. |
| **C4 Photo link** (built, behind `pim.photos`, off by default, see below) | Link a person recognised by the photo service to a contact card; show the photos together with that person and with the person's other contacts. Only the link and references are stored. |
| **C5 Approved outbound messaging** | Sending a drafted message from the person's own accounts after an explicit approval of that message. A separate, reviewed step with its own flag; it reuses the scheduling gate's habits (a ledger, idempotency keys, limits, a kill switch, dry-run). Never autonomous. **The contract and the plumbing are in [eri-contacts-c5-outbound.md](eri-contacts-c5-outbound.md) (crate `eri-wa-outbound`): unreachable and off until a person flips it in a later reviewed PR.** |

## C3: proposals about people (brain-assist, `people-proactive` job)

Off for everybody until a person turns it on (`PUT /v1/people-proactive/prefs`, `enabled: true`), and a contact produces nothing until
the person has opted **that contact** in. **ERI proposes, a person decides, nothing is ever sent**: there is no route, tool or code path
in this feature that writes to a contact, to a messaging account or to a mailbox. A proposal is a notification (the existing `notify()`
path, category `reminder`, source `people:proactive`) whose body is the reason and a **draft** the person may copy, edit and send
themselves.

| Kind | When | Draft |
|---|---|---|
| `silence` | the last contact the heatmap knows is at least the contact's `cadence_days` old (7 to 365, default 60); never heard from at all is not silence | a light check-in |
| `birthday` | the birthday is 1 to `birthday_lead_days` days away (default 3, at most 14). **The day itself is the birthday job's** (`compleanni`), so the two never both speak on the day | wishes, using what the card says the person likes |
| `commitment` | an **open** commitment owed by the person (`owed_by_me`, status `open`: a `proposed` one has not been accepted yet, so it is never nagged about) that is overdue, due within two days, or has no date | a message that updates the contact, without promising a date that is not in the data |

- **Rules** (`assist.people_proactive.rules`, pure: no I/O, no clock, no model). Quiet hours **21:00 to 08:00** in the person's zone
  (`NOTIFY_TZ`; own setting, not the digest's), at most **two a day for everything together** (counted on the local date; a setting can
  lower it, nothing raises it), at most one proposal per person per run, fixed priority birthday, commitment, silence, then the earliest
  due date, the most overdue silence. During quiet hours a run reads nothing and sends nothing: the signals are still there at 08:00,
  so a proposal is held, not dropped. Held to `shared/people-proactive-golden/cases.json`.
- **Cost.** The model is asked only for the proposals that survived the ceiling (two calls a day at most, no tools), on the existing
  `birthdays` background-job model setting. The contact is read **without sensitive notes** and wrapped as untrusted data. If the model
  is down the draft is a fixed sentence: a proposal is never lost because of it.
- **It remembers a dismissal.** `proposals` and `suppress` in `PEOPLE_PROACTIVE_STORE` (sqlite, `/data/people-proactive.sqlite`) hold ids,
  kinds, keys and dates, **never a name or a text**. A sent proposal quiets its key (silence: one cadence; commitment: 7 days; birthday:
  the year). `POST /v1/people-proactive/proposals/{id}/dismiss` quiets it much longer (silence: two cadences; commitment: 30 days;
  birthday: the year); `.../snooze {days}` for the days asked (1 to 90). Both are a person's: a service token, an agent token or a work
  space gets `403`, and another person's proposal is `404`.
- **Where the signals come from.** `POST /v1/people/signals` on eri-brain-api (read only: the heatmap summary, the open commitments owed
  by the person, the card's birthday; for the named contacts only, at most 100) because brain-assist does not hold the signed identity
  eri-pim wants. It answers `503 people.pim_required` unless `CRM_BACKEND=pim` (the job then reports `inert`, not an alarm), treats
  `pim.interactions_disabled` as "no heatmap" and leaves out a contact that is not there. The contact is keyed on the pim person id, the
  same id `/v1/crm/contacts/{id}` uses once the pim backend serves the CRM.
- **Known limit.** The birthday comes from the card's birthdate; a birthday with no year is not exposed by the card route today, so
  those cards give no birthday signal until it is.
- **Wiring, not deployed.** `POST /v1/internal/jobs/people-proactive` (optional body `{users, dry_run}`) through `run-job.sh`; a cron
  line such as `30 9,13,18 * * *` is enough (quiet hours and the ceiling make extra runs harmless). Status in the job outcome:
  `ok`, `held` (quiet, ceiling), `inert`, `error`, `undelivered`.
- **Web screens.** On a contact's page, «Reaching out» (`js/people/proactive-ui.js`): turn the feature on, opt this contact in with its
  cadence and kinds (or stop), see the proposals made for this contact, answer one with «Not now» (dismiss) or «In a week» (snooze 7
  days), and the settings of all proposals (quiet hours, daily ceiling, birthday lead, off for everyone). On Today, «People to get in
  touch with» lists the proposals still waiting from the last two weeks, with the same two answers; it is absent while there are none.
  The service keeps no text, so the screens show the kind, the day and the state; the draft is in the notification the person got.
  nginx lets through only `people-proactive/prefs`, `.../proposals` and `.../proposals/<16 hex>/(dismiss|snooze)`.
- **Logs.** Counts and codes only. Canaries (a name, a commitment's text, a draft) are checked in the logs, in the state file and on the
  error path.

### C6 summary and ingest switches on the contacts page (web)

- **Summary** (`js/people/summary-ui.js`, above the timeline of an open contact): the short text from `GET /v1/people/{id}/summary`, with who
  wrote it (a model text says so and asks to be checked; the owner's own text is marked as theirs). Actions: write it again
  (`POST .../summary/regenerate`, forced, in the page language; the answer says generated, unchanged, kept because it is the owner's, or
  skipped for the owner's own card or a card with too little on it), edit (`PUT` with a text: pinned, never rewritten), let the assistant rewrite
  it (`PUT {pinned: false}`), delete (asks first, `DELETE`). The block is not drawn when the server has `PEOPLE_SUMMARY_ENABLED` off
  (`404 people.summary_off`). Writes are a signed-in person's (`403 people.person_required` is said in words).
- **Day summaries** are the short text of a messages or mail line on the timeline; editing and clearing them was already there
  (`PATCH /v1/pim/interactions/{id}`). There is no route to regenerate one: the ingest rewrites it when the day's messages change.
- **Ingest switches** (`js/people/ingest-prefs.js`, a closed section at the top of the contacts list): on or off, which source
  (messages, personal mail), how many days back, and the separate opt-in for day summaries, with what is and is not kept said beside it.
  The only write is `PUT /v1/people-ingest/prefs`. These are the person's own, not per contact.

### C2 timeline box on the contact page (web)

The contact page shows the interactions of the person as one box of fixed height that scrolls on its own (the page does not grow with it), newest
first, grouped by month. Each entry has a kind icon and label, the date, the source and: for a day of messages or mails the counts line read as
"12 messages (8 received, 4 sent)" and the short summary the ingest stored (`description`); for a note or a call its own text. A transcript or an
imported row never shows a body. Filter: all, mail, calls, messages (and the other kinds), plus the source. The filter is asked of the server
(`kind`, `source`), «load more» pages through `GET /v1/pim/people/{id}/interactions?to=<oldest day shown>&limit=100` and merges by id. The person
may edit or clear the summary of a messaging or mail entry (`PATCH /v1/pim/interactions/{id}` with `description`, at most 300 characters): the ingest
then treats the text as theirs and leaves it alone.

## C2 ingest (`POST /v1/people/ingest`, `POST /v1/people/photos/sync-all` on eri-brain-api; off until `PEOPLE_INGEST=on`)

A collector hands eri-brain-api **day counts, never text** (`{person_id | email | phone, day, n_in, n_out, tag?}`, at most 500 items, source
`messaging` or `mail`). The route needs `CRM_BACKEND=pim` (`503 people.pim_required`) and the service's `pim.interactions` switch (off:
`{"inert": true}`). It matches an address to a contact **exactly** (an e-mail address; a phone written in full international form) and writes
one interaction per contact, source and day through eri-pim's own route: summary `×3 (↓2 ↑1)`, `external_ref` `ing:<source>:<day>:<hash>`,
no body, subject, address or name. A second run writes nothing; a day that grew gets its summary updated.

| Verdict | What happens |
|---|---|
| one contact | written (`written`, `existing`, `updated`); `dry_run` answers `would_write` |
| several contacts, or a phone only by its national number | `candidate` with the contact ids: **nothing is written, nothing is guessed**; only a person's choice turns it into a row (a later call names the `person_id`) |
| nobody | `unmatched`: dropped, counted |

`photos/sync-all` repeats the C4 counts-only photo-day sync for every linked contact (the periodic sync C4 lists as not done); photos are
never copied or pointed at. Logs carry counts only; canaries are in `test_people_ingest.py`. Nothing in the module can send (a test reads
the source). The collectors (messaging bridge, mail) and the list of candidates to confirm are brain-assist's `people-ingest` job.

### C2 ingest, the collecting job (brain-assist `people-ingest`, off until a person turns it on)

`POST /v1/internal/jobs/people-ingest` (optional body `{users, dry_run}`) through `run-job.sh`; a daily cron line is enough, the run is
idempotent. For each person who set `people_ingest.enabled` (`PUT /v1/people-ingest/prefs`; sources `messaging` and `mail`, a window of
1-60 days, default 14):

- **Turning it on (each step is a separate opt-in, all off in code):** (1) brain-api: `PEOPLE_INGEST=on`, `CRM_BACKEND=pim` and the service's
  `pim.interactions` switch; (2) the person: `PUT /v1/people-ingest/prefs` with `{"enabled": true, "sources": {"messaging": true, "mail": true}}`
  (both sources default to `false`, so each channel is switched on by itself); (3) a cron line for the job. `{"dry_run": true}` runs the
  whole job and returns counts only: nothing is written, no candidate is stored, the cursor stays where it is.
- **Incremental.** A cursor per person and source (`PEOPLE_INGEST_STORE`, table `cursors`) moves only after a source was read to the end
  and handed over; the next run reads back to the cursor plus 2 days of overlap (never more than `window_days`). The server writes one
  interaction per contact, source and day with a hash key, so re-reading is harmless. No model is involved anywhere.
- **Work mailboxes are never read.** Only a mailbox of kind `personal` feeds the CRM (the mailbox `kind` of spec 941 is the work flag:
  `personal` by default, `work`, `shared`). A `work` or `shared` one, a row with `work: true`, the agent's own mailbox and an imported
  file archive are skipped. A mailbox added later is `personal` unless it is flagged: give its mailbox row `kind: work` (see
  `docs/operate/mail-client.md`: the row is where the kind is read from today) before, or right after, connecting a work address, and the
  next run leaves it out.
- **One row per person, channel and day** (not per message): date, channel (`message` or `mail`), a counts-only line `×N (↓in ↑out)` and a hash pointer.
  A message from an unknown sender never creates a person: it is matched against existing contacts only (exact e-mail, full international phone).
- **messaging (WhatsApp, through the bridge rooms):** the 1:1 rooms of the bridge that the Matrix sync already maps to a contact exactly; groups, newsletters, excluded contacts
  and rooms without a match are skipped (groups are left out: no safe rule for who a group message is with). Only the number of messages per day and direction is counted (at most 6 pages of 100 events per room).
- **mail (personal mailboxes only):** the stored mail items the triage labelled `people`; counterparty = the sender of a received mail, the recipients of a sent one
  (at most 3: more is a list, not a conversation). Headers only, at most 20000 messages per mailbox and run.
- Items go to `POST /v1/people/ingest` in batches of 500. An address that comes back as `candidate` is kept in `PEOPLE_INGEST_STORE` as a
  masked label (`d***@example.org`), a hash, the contact ids it could be, and counts and days: **no address, name or text**.
- The person decides: `GET /v1/people-ingest/candidates`, `POST .../{id}/confirm` with `{person_id}` (a link, nothing more; the next run
  writes the days), `POST .../{id}/dismiss` (never asked again). Personal space only: a service token, an agent token and a work space are refused.
- Status in the job outcome: `ok`, `off`, `inert` (the backend is not `pim`, the ingest flag or `pim.interactions` is off), `error`.
- **Short summaries of a day (`summaries`, its own opt-in, off).** Counts say that something happened; a summary says what it was about.
  Three switches, all off: the person's `summaries: true` (`PUT /v1/people-ingest/prefs`, separate from `enabled` and from the sources,
  so counts-only stays available), `PEOPLE_SUMMARIES=on` on brain-assist (and `PEOPLE_SUMMARIES_MAX`, default 40 a run) and
  `PEOPLE_INGEST_SUMMARIES=on` on eri-brain-api. After the counts pass, for each entry the server matched to ONE contact (a candidate or an
  unmatched address never gets one) the job makes one summary of the day: messaging reads the day's message texts of the 1:1 room, mail the
  subject and preview of the day's messages with that address (one entry per address and day, not per thread), both IN MEMORY, cut to
  280 characters a message, 80 messages and 6000 characters a day. The model is the background-job model of the person's settings, no tools,
  the messages wrapped as untrusted data; a cloud model is refused for private text unless the install allows it. The answer (at most 300
  characters, third person, facts, decisions, dates, open questions; no quotes, no addresses, links, account-like numbers or phone numbers,
  and only a neutral label for health, money and legal matters) is cleaned by code, then cleaned again by the server, and written into the
  `description` of the same interaction row (the counts stay in `summary`). **Messages are never stored**: the job's store keeps, per entry,
  the hash of the day's inputs, the hash of the text it wrote and a state. A summary is regenerated only when the day's inputs change; a
  day older than 2 days is written once and then frozen. A person who edits or clears the text of an entry owns it from then on: the job
  says which text it wrote last (`prev_note_hash`), a row that no longer holds it answers `pinned` and is never touched again. A model that
  is down leaves the counts and the entry is tried again next run; `{"dry_run": true}` returns how many entries are due and calls no model.
  Limits: the model can still get a neutral label wrong, so the owner can edit or clear any entry; two addresses of one card on one day
  share one row and the fuller summary wins; a mail thread that runs over several days is one entry per day.
- **Calls in the same timeline (`PEOPLE_INGEST_CALLS`, off).** A recorded call or an after-call note becomes ONE `call_note` entry (kind `call`) through `POST /v1/people/call-entry`, idempotent by a hash of the call id; the call's short summary is its text, commitments, dates and follow-ups its description (cleaned, 300 characters, no amounts, never the transcript); the undo of the call removes it (`/v1/people/call-entry/remove`). See `docs/dev/call-recording-pipeline.md`.
- **Not part of it:** call logs (the call pipeline adds its entries, see above), commitments (proposals stay in C3),
  anything that sends.

## C4 routes (photos together; `/v1/pim/...` off until `pim.photos` is on, `/v1/people/...` on eri-brain-api)

Its own switch, next to the others: a row `pim.photos` in `brain_settings` with `{"enabled": true}` (no migration seeds it; read on every
request). Off answers `404 pim.photos_disabled`. No new table or column: it uses `pim.photo_link` and the heatmap's `photo` rows from
migration 0036.

**Who talks to the photo service.** Not eri-pim: it has no HTTP client and never sees a photo service. eri-brain-api does, **read-only**,
with the connector's own address and key (the connection the ingest uses, behind the same SSRF guard as every connector address; the
address is configuration, never a request value). The calls are `GET /api/people`, `GET /api/people/{id}` and `POST /api/search/metadata`
(a search, not a write). An asset is kept in a result only if the service itself says the wanted people are in it (`withPeople`), so a
service that ignored the filter could never hand us anybody's photos.

| Route | What it does |
|---|---|
| `GET /v1/people/photos/candidates?name=` (brain-api) | the named people of the person's photo service, `{id, name}` and nothing else, to pick from |
| `POST /v1/people/{id}/photo-link` (brain-api) | `{provider_person_id}`: the service must know that person, then eri-pim stores the link; the account is the person's own |
| `GET/POST /v1/pim/people/{id}/photo-links`, `GET /v1/pim/photo-links?provider_person_id=`, `DELETE /v1/pim/photo-links/{id}` | the link, in the person's scope. `POST` and `DELETE` are **a person's** (`403 pim.person_required` for an agent, a service or an impersonation). The same photo-service person under another contact is `409 pim.photo_person_taken`; the same link again returns the row (`created: false`) and writes nothing. An id that is not 1 to 64 of letters, digits, `-`, `_`, `.` is `422 pim.bad_photo_id` (it ends up in a URL on the other side) |
| `GET /v1/people/{id}/photos?limit=&with_person=` (brain-api) | the most recent photos with the contact, and with `with_person` also with that other contact: **asset ids and dates only**, no bytes, no thumbnail, no caption, no path; `linked: false` when there is no link |
| `POST /v1/people/{id}/photos/sync` (brain-api) | counts the photos a day with the contact and hands the counts to eri-pim; more than 50 000 photos of one person is `413 people.photos_too_many`, never a silent cut |
| `PUT /v1/pim/people/{id}/photo-days` | `{days: [{day, n}]}` replaces the person's `photo` days (at most 4000 days; `409 pim.no_photo_link` without a link). Counts only |

- **Through the pass-through.** `/v1/pim/people/{id}/photo-links` (list, link, with the same person-only rule) is reachable through the Brain's `/v1/pim` pass-through like the other phases; `photo-days` (a `PUT`) and `/v1/pim/photo-links` are not: the counts are written only by the sync above.
- **Only the link is stored.** `photo_link` holds the service's person id inside the account of the person whose library it is (two family
  members have two id spaces), who linked it, and when. The heatmap holds a count per day. **No asset id, photo, thumbnail, face data or
  caption is ever written**; a test reads the table's columns. The link travels in the plain-file mirror (`rebuild(export(t)) == t`
  holds with links made through these routes), and every link or unlink wakes it.
- **Photo days and the interaction contract, reconciled.** C2 says a `source=photo` interaction is a timeline pointer (summary plus the
  asset id in `external_ref`) and **does not count** in the heatmap: otherwise the same photo would be counted by the pointer and by the
  service. The days from photos therefore enter the heatmap only through `photo-days` (counts from the service, replaced as a whole at
  every sync, so a photo that left the service stops counting); a pointer written with the C2 route stays a pointer. Unlinking the last
  link of a contact removes its photo days.
- **A contact linked to several people of the service** (the same human, split in two) is searched through the oldest link for the
  recent photos; the sync counts the union, an asset once.
- **Scope and visibility.** Everything goes through the contact's `owner_scope`: another scope is `404`/`403 pim.scope_not_allowed`; a
  caller in a **work space** is refused on every route (`403 pim.space_not_allowed`). Only the contact's owner's own library is read: a
  link whose account is somebody else's is not searched with this person's key.
- **No face data, no new recognition.** Recognising people is the photo service's job; this only remembers which contact a recognised
  person is.
- **Logs.** Codes and counts, never an id, a name, an address or a key; a failure of the photo service is a code
  (`people.photos_unreachable`, `people.photos_error`, `people.photos_not_connected`), never the service's own words. The HTTP client's own
  request log (which carries the path) is kept off in the module. Canaries (a service person id, an account, a refused id, the key, a
  path and a caption of a photo) are in `log_redaction.rs` and `test_people_photos.py`, on the good and the refused paths.
- **Not done here:** a client that shows any of it, the same link for other photo services (`provider` is checked against a list of one),
  a periodic sync (`photos/sync-all` above is the call a cron line makes nightly).

## Merging two people (`POST /v1/pim/people/merge`, off until `pim.relations` is on)

Two cards of one human become one. `{winner_id, loser_id, confirm?, user_id?}`: **without `confirm: true` it is a preview** (`dry_run: true`):
the whole merge is run in one transaction and rolled back, so what it counts is exactly what a real one does. With `confirm: true` it is
done, once, in one transaction. A person's act (`403 pim.person_required` for an agent, a service or an impersonation; a work space is
`403 pim.space_not_allowed`). Both people must be live people of the scope (`404 pim.person_not_found`), different (`422 pim.merge_same_person`);
the account's own person and the members of a shared scope can be the survivor, never the merged one (`409 pim.merge_protected`).
Through the Brain it is the pass-through `POST /v1/pim/people/merge`.

- **Re-pointed to the survivor:** notes, interactions, commitments, reminders, tags, special dates, aliases (the merged person's name
  becomes a `former_name` alias, unless it is a kinship word), relations (both ends), the photo-service link, the events linked to the
  person. The merged person is **soft-deleted** (`deleted_at`), never dropped, so nothing that was missed can cascade away.
- **Collisions are counted in `dropped`, never hidden:** a relation between the two people (it would be a loop), an edge, tag, alias, photo
  link, event link or special date the survivor already has, and an interaction with the same source pointer (`source`, `external_ref`).
- **The card.** A card of the merged person in a book where the survivor has one is deleted through the DAV path (a `delete` row in the change
  log: a phone sees the tombstone); one in a book where the survivor has none moves over. The survivor's card gets
  `X-ERI-MERGED-UID:<old card uid>` (the **redirect**) and the e-mail addresses and numbers it lacked. An event that names the old card in
  `X-ERI-LINKED-PERSON` keeps resolving to the survivor, also after a rebuild or a re-index: the bytes of an event are never rewritten.
- **The heatmap** of the survivor is made again from its interactions and linked events (an event linked to both people is one meeting);
  photo days take the larger count per day and the next photo sync makes them exact.
- **No undo.** The store keeps no copy of the deleted card and no record of the moved rows, and this phase adds no table for it: the
  answer says `undo: {supported: false}`. A re-import of the external CRM may bring the old card back; remove it at the source first.
- **Plain files.** `rebuild(export(t)) == t` holds after a merge (tested).

## C1 routes (`/v1/pim/...`, off until `pim.relations` is on)

| Route | What it does |
|---|---|
| `GET /v1/pim/relations` | every fact once, canonical, with the id of the oldest row that says it; each row says `scope` (`mine` or `others`); `?scope=mine\|others` filters |
| `POST /v1/pim/relations` | `{person_id, other_id, type, side?, term_gender?}` reads "person is `type` of other"; written in the canonical orientation; `409 pim.relation_exists` for the same fact written either way round, `409 pim.relation_side_conflict` for the same pair and type with another side |
| `PATCH /v1/pim/relations/{id}` | change type, side or word; an empty body by a person confirms a proposal |
| `DELETE /v1/pim/relations/{id}` | deletes every row that says the same fact (an import may have written both directions) |
| `GET /v1/pim/people/{id}/tree` | who is what to this person, both readings, for **any** person of the scope; each entry has `scope` and a `link` to the other person's card; `among_others` lists how the people around them relate to each other |
| `GET /v1/pim/relations/suggestions` | what the accepted relations imply and nobody has said (read only; `?person_id=` keeps the ones that name that person) |
| `POST /v1/pim/relations/suggestions` | writes those suggestions as `proposed` rows, for any caller; returns `{proposed, relations}` |
| `GET/POST /v1/pim/people/{id}/aliases`, `DELETE /v1/pim/aliases/{id}` | nicknames and labels; a label is the caller's own; an alias equal to a kinship word is refused (`pim.alias_reserved`) |
| `GET /v1/pim/relations/resolve?q=chiama%20nonna&lang=it,en` | `unique`, `ask` (with candidates: name, relation, side, the caller's aliases) or `not_found` |
| `POST /v1/pim/relations/resolve/choose` | `{answer, choices}`: "nonna Dora", "Dora", "nonna paterna" narrows the question |

- Both people must be in the scope; the caller's own person (`self`, or the `member` that is them in a shared scope) is the "I" of kinship, and
  no `self` is `409 pim.no_self`.
- A person at a keyboard or on a device writes `manual`; an agent, a service or an impersonation writes `proposed`: shown in the tree, never an
  answer to "who do you mean?" until a person confirms it.
- Leading verbs of a request ("chiama", "call") are locale data (`verbs` in `data/kinship/<locale>.json`), like the filler words.
- Every write wakes the plain-file mirror; no request value is logged (a canary for alias, question and refused type is in `log_redaction.rs`).

## C2 routes (`/v1/pim/...`, off until `pim.interactions` is on)

Its own switch, next to `pim.relations`: a row `pim.interactions` in `brain_settings` with `{"enabled": true}` (no migration seeds it: a
missing row is off, and turning it on is an upsert, read on every request so it needs no restart). Off answers `404 pim.interactions_disabled`.
No new table or column: it uses what migration 0036 made.

| Route | What it does |
|---|---|
| `GET /v1/pim/people/{id}/interactions` | the timeline of a person, newest first; `?source=&kind=&from=&to=&limit=` |
| `POST /v1/pim/people/{id}/interactions` | `{summary, description?, kind?, source?, date?, occurred_at?, external_ref?, recording_consent?}`; a second write of the same `(person, source, external_ref)` returns the row that is there (`created: false`) and writes nothing |
| `GET/PATCH/DELETE /v1/pim/interactions/{id}` | `PATCH` changes summary, description, kind, date, instant, or moves it to another person of the scope; `source`, `external_ref` and `recording_consent` are never edited (`422 pim.immutable_field`) |
| `GET /v1/pim/people/{id}/heatmap?year=&kind=` | days with their counts per kind, weight and level (0..4), and the summary (last contact, days since, current and longest streak). **Counts only: no summary, description or pointer** |
| `GET/POST /v1/pim/people/{id}/commitments`, `GET /v1/pim/commitments` | what is owed: `{text, direction: owed_by_me\|owed_to_me, due?, interaction_id?, status?, source?}`; `?status=&direction=&person_id=` |
| `GET/PATCH/DELETE /v1/pim/commitments/{id}` | |

- **Sources.** An interaction's `source` is its channel: `manual`, `call_note`, `call_transcript`, `messaging`, `mail`, `photo`, `import`
  (the CHECK of the table). Who wrote a **commitment** is its `source`: `manual`, `import` or `agent` (stored in `proposed_by`; the `person` of
  an older row reads as `manual`). Nothing stores who wrote an interaction: it is a fact the person can see and edit, not a proposal.
- **A pointer, not a payload.** `messaging` and `photo` need an `external_ref` (a message id, an asset id); it is at most 200 characters, so
  a message does not fit in it. Summary at most 500 characters, description 20 000.
- **Commitments from agents are proposals.** Whatever an agent, a service or an impersonation writes is `proposed` with source `agent`; asking
  for `open` is `403 pim.person_required`. An agent may refine its own proposal (text, due date) and delete it, never confirm, close or dismiss
  one, and never touch a commitment a person already accepted (`403 pim.proposals_only`). **Only a person** (a keyboard or their own device)
  moves a commitment to `open`, `done` or `dismissed`; nobody moves one back to `proposed` (`409 pim.bad_transition`). A person writes `open`
  directly. The rules are `eri_pim_core::interactions_ops`, held to `shared/pim-golden/interactions/rules.json` without a database.
- **Calls.** A transcript (`source: call_transcript`) needs `recording_consent: person_declares` and only a person can declare it
  (`422 pim.recording_consent_required`, `403 pim.recording_consent_person_only`); a declaration on anything else is refused. Nothing is
  recorded by default, and the declaration records that the person said they may, not that anybody checked. A transcript is deleted only by a person.
- **Scope and visibility.** Everything goes through the person's `owner_scope`: a person of another scope is `404`, another scope is
  `403 pim.scope_not_allowed`. A caller in a **work space** is refused on every route (`403 pim.space_not_allowed`): this is data about other
  people, for the personal space. A commitment can name only an interaction of the same person; moving an interaction to another person
  drops that link.
- **The heatmap is computed at read time.** `pim.interaction_day` is remade from the interactions on every read, so rows written by an
  import, a restore or this API are counted the same way. A photo-source interaction is a timeline reference and **does not count**: photo days
  come only from the photo service (C4). Linked events count as `event` days. The summary spans all years; the year only limits `days`.
- **The plain files.** `brain-data/<scope>.json` is the authority and already carries the interaction's source, instant, pointer and consent,
  and every commitment with its status and source; every write wakes the mirror, a duplicate ingest does not (nothing changed). There is
  no per-person file: a derived file would be a second thing to keep equal, and `rebuild(export(t)) == t` is tested with these routes.
- **Logs.** Route templates and codes only. Canaries for a note, its description, a pointer (also a duplicate one), a refused date and a
  commitment, on good and refused paths, are in `log_redaction.rs`; `/health` is checked too.

## Relations between other people

Kinship is not only "me and somebody". The model links **any two people** of a scope (`pim.relationship.person_id` / `other_id`): "Gino
is the partner of Dora", "Bea is the child of Gino". What differs is whose relation it is, and that is a mark on the answer, not another table.

- **`scope`: `mine` or `others`.** An edge is `mine` when the caller's own person (`self`, or the `member` that is them in a shared scope) is
  one of its two ends, whichever direction it is written; otherwise it is `others`. A caller with no own person has nothing that is `mine`.
  The field is on every relation the routes return (list, add, change, the tree and its `among_others`); `GET /v1/pim/relations?scope=` filters.
- **A card for any person.** `GET /v1/pim/people/{id}/tree` starts from whoever `{id}` is (`is_me` says whether it is the caller). Its
  `relations` are who is what to that person, each with `scope` and a `link` to the card of the other person; `among_others` are the
  relations between the people around them (both ends related to the person, neither being them), each with the two ids, the two names and
  `links` for both, so a client can walk from Gino's card to Dora's and see that she is his partner and Bea's other parent.
- **The resolver only reads what is mine.** "Call grandma" is resolved along edges that end at the caller's own person; an edge between two
  other people is dropped before the resolver (`relations_ops::mine_only`), so Dora being Gino's mother-in-law, or Rosa being Gino's
  grandmother, never answers "call grandma" or "call mum" for the caller. Names still resolve (that is not kinship).
- **Suggestions are proposals, never facts.** From two relations a person has accepted, "A is the partner (or spouse) of B" and "B is a parent
  of C", the service suggests "A is a parent of C" (`relations_ops::suggest_parentage`). Premises are `manual` or `import` rows only, so a
  proposal never breeds a proposal; what already exists in either orientation, proposals included, is not suggested twice; nobody is
  suggested as their own parent. A step-parent, a new partner and an adoption look the same in the data, which is why it is only ever a question.
  - `GET .../suggestions` computes and writes nothing. `POST .../suggestions` writes the missing ones as `source = proposed`, for **any**
    caller, a person included: nothing on this path can write `manual`.
  - A proposal shows in the tree (marked `proposed`) and answers nothing. **Only a person confirms it**, with `PATCH /v1/pim/relations/{id}`
    and an empty body from a person at a keyboard or on their own device; the same call from an agent, a service or an impersonation leaves it
    `proposed`. Saying no is `DELETE`. Limit, stated: nothing remembers a dismissal, so asking for suggestions again proposes it again.
- Not done here: other inferences (siblings from shared parents, in-laws), a card read from the shared-scope point of view of another member,
  and a client that shows any of this.

## Migration from the external CRM

Its people, relationships, notes and activities map into this model: a relationship with a known word becomes a typed edge
(`source = import`; the original word stays in `kind`), one it cannot place stays untyped (`type_code` empty) for a person to confirm;
both directions of a pair collapse to one canonical edge; notes and activities become interactions with `source = import` and the
source's id in `external_ref`. Rows that exist before this migration, and anything written without setting a source, read as `manual`: an importer must write `source = 'import'` and, for interactions, an `external_ref`. Reports give **counts only** (how many edges typed, left untyped, collapsed), never contents.

## Privacy

- Relationships, aliases, commitments and the timeline are data about **other people**. They stay in the person's own scope, are
  exported with it, and are never shown to a work space or to an agent that is not allowed the person's contacts.
- A timeline entry holds a **summary and a pointer**, not a copy of a message, a mail or a photo. Photos are never copied; a link is
  an id in the photo service.
- **Call recording.** Nothing is recorded by default. A transcript exists only if the person decides to record, and the person is
  responsible for the consent of the other party where the law asks for it: the field `recording_consent` records that they declared it,
  not that anybody checked. A call note typed after a call needs none.
- **Proactivity is a proposal.** Quiet hours, a ceiling per day, and every draft needs the person's approval; nothing leaves from an
  account by itself.
- Agents may propose a commitment or an invitation; a person approves.
- Logs carry route templates, codes and counts, never a name, a nickname, a relation or a text.

## Tests and fixtures (phase C0)

`shared/pim-golden/relations/`: the types and their inverses (kept equal to the migration seed by a test), a reciprocal import
collapsing to one edge each (and the refusals), a tree with the cases that must ask (two grandmothers, a grandfather, an edge with no
gendered word), kinship relative to the caller, aliases seen by one person only, follow-ups, and an event with linked people. Round
trip of the whole model through the export and a rebuild, a linked event indexed, listed, counted in the heatmap and kept through the
mirror, a card's `RELATED` line not read back, and the no-mass-invite coverage for the link property (`tests/sched_safety.rs`).

## Web client (contacts tab)

The contacts tab of the dashboard (`js/tabs/crm.js`, panels in `js/people/`) shows the PIM side when `/v1/pim` answers (`PIM_API=on`): on a person's page the relations
(family and others, the proposals to confirm, what is between other people, suggestions that are only written when asked), the timeline, the open commitments (a proposal
counts only after a person confirms it), the photo references and the coming dates; in the list the filters (company, open commitments, things to confirm, recent) and the
possible duplicates. A part the server has not switched on, or a person the store does not hold, simply does not appear. People and card still come from `/v1/crm/...`.

Gaps in the API that the screens already allow for: **merging two cards** has no route (the dialog explains it and is disabled outside the demo) and `/v1/calendar` events carry no attendee or linked-person field yet.
A demo with invented people runs on localhost with `?people-demo=1`.

## C6: the person card, "this is me" and the nickname (built, the summary behind `PEOPLE_SUMMARY_ENABLED`, off by default)

What the call screen of the phone and the contacts page show about one person, all from the CRM: a **short summary**, the **last time**
the owner talked with them, and the **important information**. Names in the examples are invented.

- **"This is me" (self).** The owner is also a contact. `pim.person.kind = 'self'` (migration 0033) already was "the person I am" for
  the relations (`Store::ego`: "my father" is resolved from it); C6 adds the way to set it. `POST /v1/pim/people/{id}/self` marks a
  contact, `DELETE` unmarks it; at most one person per personal scope is `self` (the previous one goes back to `external` in the same
  transaction, and the answer names it). A person's act (`403 pim.person_required` for an agent, a service or an impersonation), only
  in the caller's own scope (`422 pim.self_personal_only` in a shared book: there "I" is a `member`, which this route never touches),
  behind `pim.relations` like the other relation routes. `/v1/crm/contacts`, `/v1/crm/contacts/{id}` and `/v1/crm/phone-index` carry
  `is_self` (additive: a client that does not read it works as before). The phone and the web page hide the self contact from the
  lists of people to call; its card says "You".
- **Nickname.** One concept, one place: the vCard `NICKNAME` property of the card (what DAVx5 syncs to the phone's Nickname field and
  what `PATCH /v1/crm/contacts/{id}` with `nickname` writes). Both the real name and the nickname are searchable (`?query=` matches the
  complete name, which prints `First Last (Nickname)`; "who do you mean" matches the card nickname too). `pim.person_alias` stays for
  what a card cannot say: former names and **labels that belong to one person** ("grandma Dora" is how *I* call her). The nickname is
  not copied into the alias table (two sources of one fact). A kinship word as a nickname ("dad") is allowed on the card; as an
  *alias* it is refused (`pim.alias_reserved`), because it would answer "call dad" for everybody. `/v1/crm/phone-index` and the list
  now carry `nickname`, `first_name` and `last_name` next to `name` (which keeps its "First Last (Nickname)" form, a contract older
  clients read). Which one is the main label is the client's own setting (default: the nickname, with the real name below).
- **The card, one route.** `GET /v1/people/{id}/card` (eri-brain-api, read only, needs `CRM_BACKEND=pim`) composes the contact, the
  accepted relations (`/tree`), the interactions and the open commitments of eri-pim: `{is_self, name, first_name, last_name, nickname,
  summary, last, important}`. `last` is the newest interaction (`date`, `kind`, `source`, `text`, `counts`): its one-line summary is
  what the card shows as "what we said"; a row of the messaging or mail ingest only says how many messages (`counts: true`). `important`
  has the birthday, how the person is related to the owner, the open commitments (never a proposed one) and the notes the owner marked
  with the fact tag `#importante`. A sensitive or `to_review` note is never in the answer. Every field is nullable or empty when its
  phase is off, so an old client keeps working. brain-assist's `GET /v1/app/caller?number=` merges it into the caller card.
- **The summary** (`people_summary`, migration 0045; `PEOPLE_SUMMARY_ENABLED`, off). Written by the local model from structured CRM
  data only: names, job, relation lines, one-line interaction summaries, open commitments, the notes the CRM releases. Never a message
  body or a transcript, never a `to_review` or sensitive note until the owner confirmed it, and what a third party wrote is wrapped as
  data. The model comes from the batch role (`PEOPLE_SUMMARY_MODEL`) and the privacy policy for private data applies, so there is no
  cloud path unless the instance allows cloud for private data. Stored with `generated_at` and `inputs_hash`; the job skips a person
  whose inputs did not change; the owner can edit (`PUT .../summary`, pinned: never overwritten), unpin (`pinned: false`) or erase
  (`DELETE`). `POST /v1/people/summary/run` takes the next 40 people (no summary yet, then the oldest) and logs counts only.
- **On the phone.** The summary and the last-time line are shown only on an unlocked phone (the rule of
  [lock-screen-assist.md](lock-screen-assist.md): nothing private on a locked screen); the card is fetched on demand and cached
  encrypted, with its age shown when the phone is offline.
