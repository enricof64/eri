# ERI Mail M9, «Complete client»: plan

Roadmap row: `docs/design/2026-12-eri-mail-roadmap.md` §7, M9. Goal: at the web host, mail and calendar feel like one complete client.
Tasks and notes stay in their own apps. This file says, for each item, what is in the repository today, what is missing, what it
depends on and in which order it is delivered, in small sequential PRs from `origin/main`. Checked on main at `e6308c155`
(2026-12-24). Other work is active in the mail area (M3 sync #347, M5 write journal #345, health banner #346, M6 AI, M7), so every
slice keeps its diff narrow and adds files rather than rewriting shared ones.

## Rules for every slice

- **New behaviour is behind its own flag, off by default** (`MAIL_<ITEM>_ENABLED`, read per request, 404 `mail.<item>_disabled` when off).
  The web `capabilities()` says what the server answered, so a missing piece shows the existing «not available» wording, never a dead button.
- **Nothing is sent, installed or changed at a provider without a person's approval.** Routes are person-only
  (`mail_card.require_person`, like the rest of `/v1/mail/*`); an agent, a service token or a shared conversation gets 403.
- **Invented data only** in tests, fixtures and docs (`example.com`, `example.org`). No real mailbox is read.
- Each slice carries its own tests (Python in `brain-assist/tests/`, Rust `cargo test`, node tests for the web model) and puts no mail
  text in logs. Strings go through the existing English and Italian files.
- No deploy. The operator switches a flag on later.

## State per item

| # | Item | What exists | What is missing | Depends on |
|---|---|---|---|---|
| 1 | **Calendar invitations in the reader** | The PIM side is done (#306): `eri-pim-sched` (iTIP `REQUEST`/`CANCEL`/`REPLY`; `itip::reply` builds the answer; `imip::extract` finds the calendar part), `POST /v1/pim/sched/inbound` (service credential), person-only `GET /v1/pim/sched/inbox` and `…/accept`, `…/dismiss`, and the `EngineOutbound` adapter over `Engine::send_prepared`. | (a) The reader never sees the invitation: `adapters/mime.py::body_parts` drops an inline `text/calendar` part (no filename, not an attachment), so there is nothing to render. (b) Nothing in mail calls `/v1/pim/sched/inbound` (listed as not done in `eri-pim.md`). (c) There is **no answer route**: accepting creates the event and sends nothing; the answer to the organiser is «a later step». (d) Free/busy hint: the CalDAV free-busy `POST` is not built; the event list of `/v1/calendar` can answer the hint without it. (e) Web: a card in the reading pane. | PIM scheduling flag; the send engine for the answer |
| 2 | **Sender card** | CRM contacts through `brain.contacts` (`/v1/crm/contacts`, behind `CRM_BACKEND`); sender categories and pins in the core (`/v1/mail/senders/categories`). | `GET /v1/mail/senders/card?address=`: looks the address up in the contacts (name, company, last interaction, notes count, pin or category) and a card in the reader header. Nothing is created in the CRM without a click. | contacts API |
| 3 | **CRM autocomplete** | Same contacts API. The web composer is still a placeholder (`mail.app.soon.compose`); the chat composer card (SPEC 263) has its own recipient field. | `GET /v1/mail/contacts/suggest?q=` (person-only, rate limited, addresses only from contacts, never harvested from message bodies) and the hook the composer will call. The composer of the new web client is the card UI (`js/mail-app/compose-ui.js`); the card's own recipient field does not call the suggest route yet. | contacts API; the web composer (M5) |
| 4 | **Unsubscribe assistant** | The headers are read for triage (`List-Unsubscribe`, `List-Id`, `Precedence`) and handed to the AI as flags. | Parse `List-Unsubscribe` and `List-Unsubscribe-Post` (RFC 2369; one-click RFC 8058; `https` and `mailto` only, plain `http` refused); a **proposal** in the reader; an approved action: the one-click POST from the server with no cookies, or a `mailto:` message through the send engine's card. One person approval per action, one audit row, no mass action. | send engine (#273) for `mailto:` |
| 5 | **Templates** | Signatures are a placeholder; the AI draft path exists. | A per-person store of named templates in its own SQLite file (like the outbox, no DDL on a mailbox store), CRUD routes, variable fill (`{{name}}`, `{{date}}`) by the server from a closed set, no AI. A list in settings; insertion waits for the web composer. | web composer for insertion |
| 6 | **Saved searches** | The **web UI exists** (`search.js` `savedHtml`, the demo source), but the live source answers `savedSearches: false` and **no route exists** for them. Operators and the search page are done (#254). | A per-person list (name, query text) with a cap: `GET/POST/DELETE /v1/mail/saved-searches`, wired into the live source and `capabilities`. The query text is mail-adjacent, so it is stored sealed and never put in a URL. | — |
| 7 | **Phishing signals panel** | The AI flags `phish_auth_lure`, `phish_reply_lure` and the label `phishing_suspected` (Explain); the reading pane shows SPF/DKIM; links show their real host with look-alike warnings (`links.js`). | One **deterministic** panel, no model: display name vs address, `Reply-To` differs from `From`, authentication failures, look-alike or punycode link hosts, link text vs target host, executable or double-extension attachments, first-time sender. The server returns the signals with plain reasons; the web shows them under the header. | — |
| 8 | **Remote-image proxy** | The sanitiser removes every remote `src` and counts them (`remote_blocked`); the banner and its two buttons exist but are disabled (`capabilities.remoteProxy: false`). | A server-side fetcher route: the target is taken from the message's own HTML (signed, never an arbitrary URL), SSRF guard (public addresses only, redirects re-checked, no cookies, no referrer), raster `image/*` only, size cap, no cache, rate limit. The sanitised document points at the proxy only for a message the person chose. | — |
| 9 | **Rules installed at providers** | Rules, preview and apply in ERI exist (`rules.py`, `routes_rules.py`). `rules_compile.py` produces Sieve text, the safe merge into an existing script (`merge_script`, `managed_region`) and the Gmail filter object; `GET …/rules/{rid}/compile/{dialect}` answers with `applied_at_provider: false`. | The installers: a ManageSieve client (`CHECKSCRIPT`, `PUTSCRIPT`; never `SETACTIVE` over a script that is not ours), JMAP Sieve (`SieveScript/set`), Gmail `settings.filters.create` (needs the settings scope: a new consent). Each behind a proposal showing the compiled text. | M5 consent, M8 JMAP adapter |
| 10 | **Shared mailboxes with roles** | `kind` (`personal`, `work`, `shared`) and the consent record are specified and on the mailbox row; the `audience` ceilings are built; the write journal (#345) is in review. | A membership table (person, mailbox, role `viewer`/`editor`/`manager`); the effective permission is the **minimum** of role, audience and provider grant; every action audited per person; the mailbox list includes shared mailboxes. Owner decision open: which shared mailboxes exist. | #345; the owner's decision |

## Order and slices

Value first. Every slice is one branch and one PR, rebased on `origin/main` before it starts, merged at CI green with a merge commit.

| Slice | Content | Notes |
|---|---|---|
| **S0** | this plan | docs only |
| **S1a** | **Invitation in the reader, read-only** (built: `mailclient/invite.py`, `GET …/messages/{mid}/invite`, `GET /v1/mail/features`, `js/mail-app/invite.js`; the clash hint from the calendar moves to S1b, with the buttons). `mime.py` keeps a calendar part in a new field (existing attachment ids do not move); `mailclient/invite.py` parses the `VEVENT` (title, start, end, zone, place, organiser, attendees, `METHOD`, `SEQUENCE`) with bounds; the message JSON gets `invite`; a web card shows the time in the person's zone and a clash hint from the calendar. Flag `MAIL_INVITES_ENABLED`. | pure parsing, no network |
| **S1b** | **The answer.** Web buttons Accept / Maybe / Decline; `POST …/messages/{mid}/invite/respond` (person only, nonce, flag) asks PIM to record the answer and prepares **one** `REPLY` through `Engine::send_prepared` with the undo window. The PIM side exists: person-only `POST /v1/pim/sched/rsvp {uid, partstat}` (`ACCEPTED`, `DECLINED`, `TENTATIVE`) records the answer on the person's copy and builds the single `itip::reply` to the organizer through the PIM ledger (see `eri-pim.md`, phase 6d). The mail card's own `REPLY` and this one must not both be enabled for the same invitation. | a Rust PR first, then the Python and web PR. **Built first as the card path, without PIM:** `invite.reply` builds one iTIP `REPLY`, `POST …/messages/{mid}/invite/answer` makes a draft card carrying it (person-only), the person sends it with the card's own send (undo window, switches). Flag `MAIL_INVITE_ANSWERS_ENABLED`. Still to do: PIM recording the answer in the person's calendar, and moving the send onto `Engine::send_prepared` |
| **S1c** | Hand a mail with a calendar part to `/v1/pim/sched/inbound` (the cross-process call), so it also lands in the PIM inbox. | after S1b |
| **S2** | Sender card (route and reader header) and the contact suggest route **Built:** `mailclient/contacts.py`, `GET /v1/mail/senders/card`, `GET /v1/mail/contacts/suggest`, `js/mail-app/sender-card.js`; flag `MAIL_CONTACTS_ENABLED`. The suggest input widget waits for the web composer. | uses the contacts API |
| **S3** | Unsubscribe assistant **Built:** `mailclient/unsub.py`, `GET|POST …/messages/{mid}/unsubscribe`, `js/mail-app/unsub-ui.js`; flag `MAIL_UNSUBSCRIBE_ENABLED`. One-click is a POST from the server to a public pinned https address; `mailto:` makes a draft card the person sends. | the proposal first, the action second |
| **S4** | Templates (store, routes, settings list) **Built:** `mailclient/templates.py` (own SQLite file), `/v1/mail/templates`, settings list `js/mail-app/templates-ui.js`; flag `MAIL_TEMPLATES_ENABLED`. Insertion waits for the web composer. | insertion later |
| **S5** | Saved searches backend, wired into the existing UI **Built:** `mailclient/saved_searches.py`, `/v1/mail/saved-searches` (list, save, delete), `source.saved` in the web client; flag `MAIL_SAVED_SEARCHES_ENABLED`. | smallest; may move earlier between two larger slices |
| **S6** | Phishing signals panel **Built:** `mailclient/signals.py`, `GET …/messages/{mid}/signals`, `js/mail-app/signals.js`; flag `MAIL_SIGNALS_ENABLED`. First-time-sender is not included (it needs the index). | deterministic |
| **S7** | Remote-image proxy | the fetcher gets its own security review first |
| **S8** | Rules at providers: ManageSieve, JMAP Sieve, Gmail filters (one PR each) | tested against scripted servers on loopback and fake HTTP, never a real one |
| **S9** | Shared mailboxes with roles | after the owner's decision and #345 |

## Deliberately not done here

- A composer in the web client (M5's work): S2 to S4 give it the routes and the data.
- Tasks and notes are not mirrored into mail: an invitation goes to the calendar, an action item stays a proposal to the tasks app.
- No real provider is touched and no flag is turned on.
