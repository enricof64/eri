# ERI PIM CardDAV: checking it on real devices

The automated suite (`rust/bins/eri-pim/tests/dav_interop.rs`) replays request patterns that were **reconstructed** from the
documented behaviour of the clients. Real clients are the final judge. This page is the procedure for a person with a test
installation and a phone or a Mac. **Use invented data only**: a separate test person, a throwaway address book, cards named
"Test One", numbers `+1 555 0100`. Never point a device at an address book you care about before this has passed.

## 0. Prepare

1. A test installation of `eri-pim` with a test database, `ERI_PIM_ENABLED=1`, and the DAV listener reachable from the device.
   For a phone on the same network: `ERI_PIM_DAV_LISTEN=<the host's LAN address>:8801`, `ERI_PIM_DAV_ALLOW=<your LAN range>`
   (the private variant, [eri-pim.md](eri-pim.md) "Exposure"). TLS: every native client insists on HTTPS for a password; put the
   listener behind your usual reverse proxy with a certificate the device trusts, and list the proxy in
   `ERI_PIM_TRUSTED_PROXIES`.
2. `eri-pim provision tester` then `eri-pim token-add tester --name "test phone"`. Keep the token: it is the password.
3. Fill the book with a few invented cards: `sh scripts/pim-dav-smoke.sh` creates and removes one; a handful of `.vcf` files can be
   `PUT` with curl, or imported from the mirror folder (`_all.vcf`).
4. Run `sh scripts/pim-dav-smoke.sh` from a computer first. If it fails, fix that before touching a device.

## 1. Apple (iPhone, iPad, Mac)

Settings -> Contacts -> Accounts -> Add account -> Other -> **CardDAV account**: server = the DAV host name, user = `tester`,
password = the token, description = "ERI test". (On a Mac: Contacts -> Settings -> Accounts -> `+` -> Other Contacts Account ->
CardDAV, "Manual".)

| Check | Expected |
|---|---|
| The account verifies | no certificate or "cannot verify" error; the address book appears |
| The invented cards appear | all of them, names and numbers right, a card with a photo shows it |
| A group | a `KIND:group` card shows as a group (Apple uses its own group properties: the server converts for a 3.0 client) |
| Edit a number on the phone | within a minute the new number is in `pim.card` (`eri-pim export` shows it) and **the card's UID did not change** |
| Add a contact on the phone | a card appears in the book; `/v1/crm/contacts?query=...` finds the person |
| Delete a contact on the phone | the card is gone on the server; the person's notes are still there |
| Edit the same contact on the server and the phone | no duplicate; the later edit wins; no "conflict" card |
| Turn the account off and on | the contacts come back without duplicates |
| A read-only share (family book, read access) | the phone cannot add or edit in it |
| **Is the shared (family) book visible at all on iOS and macOS?** | it is commonly reported that Apple Contacts uses a single address book per CardDAV account: if the shared book does not appear, sharing on Apple needs a second account for the shared home, a design decision for the next phase. **Record what you see** |

## 2. Android (a DAV sync app)

Install a DAV sync app, add an account **with URL and user name**: base URL = `https://<dav host>/dav/`, user = `tester`,
password = the token. Select the address book(s) to sync and allow contacts permission.

| Check | Expected |
|---|---|
| Account setup finds the address books (also the shared one, with the right read-only state) | yes, without asking for a path |
| First sync | every card, names, numbers, e-mail addresses, photos, groups |
| Edit on the phone / edit on the server | synchronised both ways; no duplicates |
| Delete on the phone | gone on the server |
| Airplane mode, edit, reconnect | the edit arrives; a change made meanwhile on the server is not lost |
| Revoke the token (`eri-pim token-revoke <id>`) | the next sync fails with an authentication error, no retry storm |

## 2b. Calendar and tasks (CalDAV)

Same accounts: on Apple add a **CalDAV account** (Settings -> Calendar -> Accounts -> Other -> CalDAV; the same host, user and token);
on Android the same DAV sync app now also lists calendars and task lists. Make an invented event and an invented reminder first.

| Check | Expected |
|---|---|
| The account verifies; calendars and reminder lists appear | "Calendar" and "Tasks" (and the shared household calendar), with their colours |
| Add an event on the phone / on the server (`/v1/calendar` or a `PUT`) | appears on the other side within a minute, one copy |
| A weekly event with an exception ("this one only") and a deleted occurrence | shows right on the phone, and after "Turn the account off and on" still right |
| An all-day event across the clock change; an event in another zone | the right day and hour |
| A reminder with a due date, then complete it | completes on both sides |
| An event with an attendee you add on the phone | **no e-mail goes out, from anything of ours** (check the mailbox of the invented attendee); the phone itself may offer to send one: that is the phone's own mail account, not this server |
| Create a new calendar or reminder list on the phone | appears on the server (`MKCALENDAR`); rename and recolour persist |
| A read-only shared calendar | the phone cannot add or change events in it |
| Birthdays | there is **one** birthday entry per person and year; if you see a second birthday calendar on the phone, it is an old one, not ours. With `ERI_PIM_SPECIAL_DATES` on, a read-only calendar "Birthdays and special dates" appears: events are all-day and yearly, the phone cannot edit them, and no one is ever invited |
| Is "free/busy" requested by the phone and does it work | record it: it is read-only here |

## 3. What to record

For each device: the model and OS version, the app and its version, which row failed, and the server's log lines around it (one
line per request: token id, method, route kind, status; there is no personal data in them). `GET /health` of the service must stay
green during the whole session. A failure that is a request the suite does not cover becomes a new step in
`shared/pim-golden/dav/` (the request as the client sent it, with invented data).

## 4. Known limits and interoperability risks of this phase

No push; the birthday calendar is a DAV collection (`special-dates`, read-only) only when `ERI_PIM_SPECIAL_DATES` is on, see [eri-pim-special-dates.md](eri-pim-special-dates.md), and the Brain's API otherwise; no free/busy publication and no scheduling while the phase 6 flag is off (it is off by default; see eri-pim.md) (devices poll); no Apple configuration profile yet (the account is added by
hand); a shared book is addressed inside the sharee's home as `<owner>~<slug>` (a client that dislikes the `~` or only lists one book per account is a risk to check); the inline photo limit is 256 KiB per card; address-book creation from a client (`MKCOL`) is refused.

## 5. Client quirks that became fixtures (phase 7)

All reconstructed from documented behaviour and reports of users of those clients, not recorded from devices; each is a fixture in
`shared/pim-golden/dav/` that runs in `tests/dav_interop.rs`.

| Client | Quirk | What the server does | Fixture |
|---|---|---|---|
| Thunderbird | writes `@` as `%40` in the hrefs of a multiget, and the UID may hold an `@` | the encoded href finds the object (the unencoded spelling is not a fixture: an `@` followed by a file name reads as an e-mail address to the repository's privacy guard) | `caldav-thunderbird.json` |
| Thunderbird | a time zone whose rule ends with a local `UNTIL` (not UTC) | stored as written, read back as written | `caldav-thunderbird.json` |
| Several | an event with a `TZID` and no `VTIMEZONE` (RFC 7809) | accepted; the bytes are kept; the index flags the zone as unresolved | `caldav-thunderbird.json` |
| Several | an object that holds two events with different UIDs | refused with `valid-calendar-object-resource`, so the client is told why | `caldav-thunderbird.json` |
| Apple (all) | the first request has no credentials | a 401 with a challenge (never a 403, which is read as a wrong password) | `caldav-thunderbird.json`, `caldav-apple.json` |
| Android sync app + Apple Contacts | the Android app writes 4.0 cards when the server offers them; Apple Contacts takes only 3.0 and, as reported, fails the whole sync when it meets a 4.0 card | a REPORT that asks for 3.0 is served 3.0 (converted); **a plain GET by Apple is the stored bytes (4.0): a known limit, pinned by the fixture** | `cross-contacts-4-0-then-apple.json` |

**Decision still open (Apple Contacts and 4.0).** Serving 3.0 to Apple by default needs a rule that the ETag is the hash of the
representation served (RFC 4791 5.3.4 for calendars, the same reasoning for cards), and then every place that prints a card's ETag
(PROPFIND, REPORT, GET, sync) must agree on which representation it is describing. The simplest consistent design is a per-account
choice ("this account's cards are served as 3.0"), set when the Apple profile is generated, with the conversion applied everywhere for
that account and the ETag computed from the converted bytes. Until then, an account that syncs with Apple Contacts should not also be
synced by an app that writes 4.0.

## 6. The Apple configuration profile

`eri-pim profile --person P --base-url https://dav.example.test [--name N]` prints a `.mobileconfig` with one CardDAV and one
CalDAV account for the person. The device token is read from standard input (make one per device with `eri-pim token-add`), so it is
in no argument list and no log; the host comes from the configured base URL, never from a request; identifiers are derived from host
and person, so installing it again replaces the accounts; shared collections are inside the person's own home, so there is one
account per service, not one per group. It is not signed (iOS says so); signing is a later decision. Code: `src/profile.rs`,
tests: `tests/profile.rs`.

## 7. Transcripts against a live instance (golden contract tests)

`scripts/pim-dav-transcripts.py` drives a **running** `eri-pim` (the real binary, a real Postgres, real TCP) with scripted clients that
reproduce the request patterns of macOS/iOS Calendar and Reminders, Apple Contacts, an Android DAV sync app and Thunderbird:
`OPTIONS`, `/.well-known/caldav` and `/.well-known/carddav`, the 401 challenge, `PROPFIND` discovery (principal, home sets, collections
with the Apple properties), a first `sync-collection`, `If-None-Match: *` creates, `If-Match` updates, a stale `ETag` (412), a plain
`GET` and a 304, `calendar-query` with a time range, `calendar-multiget` and `addressbook-multiget` (also with the percent-encoded
`@` of a UID), an incremental sync with tombstones, a token the server never gave (403 `valid-sync-token`), events with attendees,
an all-day event, a zoned weekly series with `COUNT` and `EXDATE`, a reminder completed on the phone, a vCard 4.0 upload.

The transcripts are in `shared/pim-golden/dav/live/*.transcript.json`: every request, and the answer with its status, the headers
that matter and the body, **normalised** (ETags, sync tokens, ctags and dates become numbered placeholders, so "the second ETag"
and not a value; the token is never recorded). They are the contract: a change of what the server answers to these clients shows up
as a diff.

```sh
# a throwaway database with migrations 0033-0036 applied, a person and a device token (invented data only)
eri-pim provision tester && eri-pim token-add tester --name transcripts      # the token goes in a file
PIM_DAV_URL=http://127.0.0.1:8801 PIM_USER=tester PIM_TOKEN_FILE=token python3 scripts/pim-dav-transcripts.py --check shared/pim-golden/dav/live
#                                                                                                         --record  rewrites them
```

`--check` exits 1 on the first difference per scenario and prints the recorded and the current answer. The scenarios clean up after
themselves (`dev-transcript-*` objects), so they can run twice. They are **not in CI** (they need a live service and a database);
the in-process counterpart that runs in CI is `tests/dav_interop.rs` (section 5).

**What the transcripts do not prove** (these are reconstructed patterns, not captures from a device). This is the short list for a
person with real devices; tick each and write down model, OS and app version:

- [ ] A Mac and an iPhone accept the account (CalDAV and CardDAV, token as password, **HTTPS** through the proxy) and show "Calendar", "Tasks" and "Contacts" without a certificate or "cannot verify" error.
- [ ] Apple Calendar shows the calendar **without a colour or a description** (the server answers 404 for `calendar-color` and `calendar-description`: Apple picks a default colour); recolouring on the device persists (`PROPPATCH`).
- [ ] Apple Reminders: a list appears, a reminder with a due date and its completion reach the server; no "unsupported" banner about the missing `schedule-inbox`/`schedule-outbox` (the server answers 404 for them on purpose).
- [ ] An event with an attendee created on the Apple device: the device may offer to send an invitation by **its own** mail account; nothing comes from the server (check the mailbox of the invented attendee).
- [ ] A weekly event edited "this one only" and an occurrence deleted on the device: the right occurrences on both sides (the transcript only covers `EXDATE` created by a client).
- [ ] Apple Contacts: with the account switched off and on again there are no duplicates; **does a 4.0 card written by the Android app break the Apple sync** (known limit, section 5)?
- [ ] The Android DAV sync app finds calendars, task lists and address books from the base URL `/dav/` without asking for a path, and an edit made on the phone with the phone offline arrives after reconnecting.
- [ ] Thunderbird: the calendar is added by URL, an event whose UID holds an `@` can be edited and deleted.
- [ ] Clock change: an all-day event and a zoned event across the end of October / end of March keep the right day and hour on the device.
- [ ] A read-only shared calendar cannot be changed from the device; the shared (family) address book is visible on iOS and macOS or needs a second account (record what you see).
- [ ] Real clients' request spacing: the 600 requests per token per minute and the 10 failed logins per 5 minutes do not lock a normal sync out.

*Run on 2026-12-23, server side only:* the Mac was not reachable (no route to the host), so no client of Apple's was involved; the
five scenarios ran against the real binary and a throwaway Postgres on the server, on the loopback address.
