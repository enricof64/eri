# ERI Mail as a multi-account client: what is built, what is partial, what is missing (2026-12-27)

ERI Mail is a mail **client** (web and phone apps) over the accounts a person already has: Gmail, Outlook or Microsoft 365, and an
address on their own mail server. ERI does not become a mail provider. This page lists, row by row, how far the roadmap
(`docs/design/2026-12-eri-mail-roadmap.md`) got for that shape of product, read from `origin/main` and the open pull requests of
2026-12-27, and says in what order the rest should be built. It changes no behaviour.

Status words: **merged** (in the code, behind its documented switch), **partial** (a usable part exists, a named part does not),
**missing** (nothing in the code). «Merged» is not «verified»: no real mailbox, tenant or server was used by any test, see the last
section.

## The table

| # | Roadmap row | Status | What exists | What is missing |
|---|---|---|---|---|
| 1 | Gmail through the API (OAuth, read, organise) | merged | `adapters/gmail.py`, per-person sealed tokens, incremental consent, optional second OAuth client (`GOOGLE_MAIL_OAUTH_CLIENT_*`), history sync inside a unit budget | real-mailbox run |
| 2 | Gmail through IMAP (app password, or OAuth as an opt-in) | merged | generic IMAP adapter, `adapters/gmail_imap.py` | real-mailbox run |
| 3 | Gmail sending and drafts | merged | `send/gmail.py`, `send/gmail_drafts.py`, card with undo window, send later, idempotency | real send; the operator's switches (`docs/operate/mail-client.md`) |
| 4 | Microsoft, sign-in and reading | merged | device code and browser sign-in, sealed tokens, IMAP with XOAUTH2 (`adapters/microsoft_imap.py`), admin-consent messages in words | real Outlook.com run; tenant policy is the tenant's |
| 5 | Microsoft, sending | merged | SMTP with XOAUTH2 behind the send switches (`send/microsoft.py`) | save to Drafts on a Microsoft mailbox; Graph (deliberately later, roadmap M10) |
| 6 | Own server, IMAP and SMTP | merged | generic adapter and sender; account password | real-server run |
| 7 | Own server, JMAP | partial | read adapter, `Email/set` writer, submission sender (Rust), EventSource push, shared conformance suite and a real Stalwart in CI; behind `MAIL_JMAP_ENABLED` | Basic authentication (a Stalwart password is refused as a bearer token, an API key is needed); not wired to a mailbox by default; never run against the household's own server |
| 8 | Unified inbox | merged | `/v1/mail/inbox`, composite cursor, Rust read core (`eri-mail serve`, behind its flags), web list, Android list | Rust core is not the default path yet |
| 9 | Send-as and identities | merged | per-mailbox `aliases`, «answer as the address it was written to», From selector in the card; the web page **Settings > Signatures and sending** (PR #782) | reading a provider's own send-as list (needs a settings scope ERI does not ask for) |
| 10 | Signatures | partial | plain-text signature per mailbox, put in the text the person reads (server); the web page (PR #782) | HTML signatures; one signature per identity (today one per mailbox) |
| 11 | Labels and folders | partial | label, move, archive, spam, trash through the writer (Gmail labels, IMAP folders, JMAP mailboxes); folders sheet; label and folder filters in search; the web **Move to...** picker with «add the label only» on Gmail (PR #785) | removing a label from the web; a label management page (create, rename, colour) |
| 12 | Threads | merged | grouping by headers and provider ids (`threads.py`, ported to Rust), thread view, cut note | — |
| 13 | Search | merged | operators, FTS over bodies for `full` copies, whole-archive search with coverage, opt-in semantic index (M6) | — |
| 14 | Saved searches | merged | `/v1/mail/saved-searches` and the search page (PR #779, flag `MAIL_SAVED_SEARCHES_ENABLED`) | — |
| 15 | Attachments through the sandbox and gate | partial | list, download and preview through the gate (§844), attachment text in search, filing into Files, sending with attachments from the card | opening an attachment in the Android app (names only) |
| 16 | Write, reply, reply all, forward | partial | server card (`/compose`), chat card UI, web dialog (PR #783), Android Chat card | the Android Mail app has no composer |
| 17 | Offline | partial | Android: sealed encrypted cache with a size policy, outbox for archive/star/read, offline search | iOS; a composer that queues a message offline (the product rule is never to send without the undo window having passed on the device) |
| 18 | Push and real time | partial | `/events` SSE, `new_mail` through `notify()`, IMAP IDLE/CONDSTORE/QRESYNC, Gmail history, mail worker; Android count-only UnifiedPush and a periodic check | iOS; not measured on a real server |
| 19 | Calendar invitations, hand-off to the calendar | partial | invitation card in the reader, answer as a draft the person sends (iTIP reply) | handing the invitation to the calendar's inbound route (M9 S1c), recording the answer there |
| 20 | Contact autocomplete from the address book | partial | `GET /v1/mail/contacts/suggest`, sender card (flag `MAIL_CONTACTS_ENABLED`) | the card's recipient field does not call it |
| 21 | AI features (M6) | partial | live triage, summaries, reply from a prompt with context and the no-invented-commitment guard, extraction proposals, semantic index, daily brief line, agent view (#766); web side panel | the Android AI panel; «ask your mail» in the web (still «coming soon») |
| 22 | Smart replies | merged | `/threads/{tid}/ai/smart-replies` (#376), per-feature cloud opt-in | — |
| 23 | Secretary and triage | merged | mailbox profiles, intake, auto-reply, injection checks | out of this page's scope (not touched) |
| 24 | Settings | partial | accounts and copy modes, rules, attachments, templates, appearance, import from a file, **signatures and sending** (PR #782) | vacation reply (needs the provider's own setting or a rule); a labels page |
| 25 | Onboarding a new account | partial | provider discovery (`/discover`), Gmail consent, app password, Microsoft device code inside the new client | «Add account» in the new client links to the Brain's connector page for Gmail and IMAP; no single first-run flow inside Mail |
| 26 | One person's account, another person's account | merged | a store, a key and the tokens per person; settings and switches per person per mailbox; nobody else's mailbox changes until its owner switches it on | the second person's real accounts are connected by her |
| 27 | Snooze | missing | the phone keeps a local snooze («on this phone only»); rules can snooze inside ERI | the server operation, the wake-up, `snoozed=only` list; the web button (M5) |
| 28 | Rules installed at the provider | missing | rules in ERI; compilers to Sieve and to a Gmail filter object, shown but never installed | ManageSieve, JMAP Sieve and Gmail filter installers (M9 S8) |
| 29 | Remote-image proxy | missing | the sanitiser removes remote images and counts them; a design page | the fetcher, after its own security review (M9 S7) |
| 30 | Shared mailboxes with roles | missing | `kind` and audience ceilings on the mailbox row | membership table, role check, per-person audit; the owner has not said which shared mailboxes exist |
| 31 | Phone apps | partial | Android Mail app 0.1.x (sign-in, inbox, search, triage, push, offline, app lock) | iOS host app (nothing but compile-checked shared modules); Android composer, attachments, AI panel |
| 32 | Verified on real providers (roadmap M0) | missing | fakes and conformance suites for every adapter | one run per provider on the owner's own mailboxes (owner-supervised, `docs/operate/mail-client.md` has the checklist) |

**Counts: 32 rows. merged 14, partial 13, missing 5**, once PR #782 is merged (until then row 9 is partial and the counts read 13 / 14 / 5).

## What this batch closes (pull requests, all behind existing or new default-off switches)

1. **#779 saved searches** (server list/save/delete, web wiring), flag `MAIL_SAVED_SEARCHES_ENABLED`.
2. **#782 Settings > Signatures and sending**: signature, other addresses, undo window and the person's own send switch, one page over
   the existing `PATCH /v1/mail/mailboxes/{id}`.
3. **#783 write from the new web client**: the card in a dialog for new, reply, reply all and forward; live only when a mailbox can send.
4. **#785 Move to...** in the web client (reading toolbar, selection bar, `v` key), over the existing `move` and `label_add` operations with Undo.

## What remains, in order

Each item is one branch and one pull request, rebased on a fresh `origin/main`, tested against fakes, behind a switch that is off by
default when it changes behaviour.

| Order | Piece | Size | Why this place in the order |
|---|---|---|---|
| 1 | **Server snooze** (row 27): add `snooze` and `unsnooze` to the write operations with the durable scheduler already used for send later; hide snoozed conversations in the list; web button and the phone's local snooze move to it | medium | one operation, two clients waiting for it |
| 2 | **Contact autocomplete in the card's recipient fields** (row 20): the shared card UI calls the suggest route when the server says it is on | small | the card is shared by chat, classic Posta and the new client, so the change is made once |
| 3 | **Invitation hand-off** (row 19): post a message's calendar part to the calendar's inbound route with the service credential, record the person's answer there | medium | needs the cross-process credential; the reader and the answer draft already exist |
| 4 | **Android composer** (row 31): reuse the Chat card (`:core:chatui` `mailcard`) from the Mail app through `POST /v1/mail/mailboxes/{id}/compose`; then attachment opening through the gate; then the AI panel | large, three PRs | the card and the server routes exist; the app needs navigation and strings |
| 5 | **Provider sign-in and first run inside Mail** (row 25): one «Add account» flow in the new client (discover, consent or app password, Microsoft code), so the page no longer sends the person to the Brain | medium | removes the last reason to leave Mail |
| 6 | **JMAP for the own server** (row 7): Basic authentication in the adapter, a real run against the household server, then wire it by default for chosen mailboxes | medium, needs the owner's server | the shared suite already runs against a real Stalwart in CI |
| 7 | **Microsoft «Save to Drafts»** (row 5) | small to medium | only if Exchange does not file a sent copy itself (not verified) |
| 8 | **Rules at providers** (row 28): ManageSieve, JMAP Sieve and Gmail filters, one PR each, behind a proposal that shows the compiled text | large | needs a consent and scripted servers |
| 9 | **Remote-image proxy** (row 29): only after its security review | medium | SSRF-shaped, must not be rushed |
| 10 | **iOS Mail app** (row 31): SwiftUI host over `:core:mail` and `:core:mailui`, TestFlight | large, needs the Mac | the shared modules already compile for iOS |
| 11 | **Vacation reply, label management page, HTML signatures** (rows 10, 24) | small each | low urgency |
| 12 | **Shared mailboxes with roles** (row 30) | large | waits for the owner's decision on which mailboxes exist |
| 13 | **Real-provider verification** (row 32) | owner time | runs after the operator's switches are on; fixes follow |

## Not verified, said plainly

No pull request of this batch was exercised against a real Gmail, Microsoft or own-server mailbox; the web changes were checked with
node tests and, for the page layout, a headless-browser run on the demo data only. The production side (which accounts are
connected for whom, which switches are on) was not read for this page.
