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
| Birthdays | there is **one** birthday entry per person and year; if you see a second birthday calendar on the phone, it is an old one, not ours |
| Is "free/busy" requested by the phone and does it work | record it: it is read-only here |

## 3. What to record

For each device: the model and OS version, the app and its version, which row failed, and the server's log lines around it (one
line per request: token id, method, route kind, status; there is no personal data in them). `GET /health` of the service must stay
green during the whole session. A failure that is a request the suite does not cover becomes a new step in
`shared/pim-golden/dav/` (the request as the client sent it, with invented data).

## 4. Known limits and interoperability risks of this phase

No push; the derived birthday calendar is shown by the Brain's API only, not as a DAV collection; no free/busy publication and no scheduling while the phase 6 flag is off (it is off by default; see eri-pim.md) (devices poll); no Apple configuration profile yet (the account is added by
hand); a shared book is addressed inside the sharee's home as `<owner>~<slug>` (a client that dislikes the `~` or only lists one book per account is a risk to check); the inline photo limit is 256 KiB per card; address-book creation from a client (`MKCOL`) is refused.
