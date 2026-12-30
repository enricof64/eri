[Index](README.md)

# ERI Mail: the mail client

> **Status: beta, read-only first. Everything below is implemented and tested against fake providers and in-process servers; nothing has been verified against a real mailbox,
> and the owner's checklist ([Sending for real](#sending-for-real-m5-the-switches-and-the-owners-checklist)) has not been run.** Every part is off by default. The contract is SPEC §941
> (`docs/brain-assist/spec/0941-eri-mail-native-web-mail-client-over-any-provider.md`, «Slices 2-5, as built» says what is built, verified and not verified, slice by slice).
> What exists in the code and in the tests: the «Posta» tab (mailboxes, folders, smart views, list, conversations, search, cleaned text, a sandboxed formatted view, attachments through the gate),
> Gmail through the API (and, opt-in, over IMAP) and any IMAP server, JMAP, Microsoft mailboxes (OAuth, IMAP/SMTP; see [Microsoft](microsoft-mail.md)), the `live`, `index` and `full` modes,
> the backfill job with export and delete, import from a file, archive / star / read / trash / spam with Undo, replies and new mail through the e-mail card (sending from a Gmail-API mailbox is
> behind `ERI_MAIL_SEND`), IMAP IDLE and polling (`MAIL_WATCH_ENABLED`), ERI-side rules with a preview, the Sieve and Gmail-filter compilers (display only), the writing assistant, the per-mailbox
> audience, and an Android app ([ERI Mail app](../dev/eri-mail-app.md), tested against a fake backend).
> What does **not** exist: installing rules at a provider (ManageSieve, Gmail filters), the `host` depth, organising actions over JMAP, an iOS app. **Not verified:** all of it against a real Gmail,
> IMAP, JMAP, Microsoft or Stalwart server, a real device and a real Keystore.

ERI Mail is a mail client inside ERI Brain (a «Posta» tab) that works with **any** mailbox: Gmail through the API, any IMAP server, or a JMAP server such as
Stalwart. No particular mail server is required. Reading comes first; replies go through the e-mail card (the person presses Send), attachments through the
attachment gate, and the assistant itself can never change or send anything in a mailbox.

## What each person chooses, per mailbox

| Mode | Copy kept on your server | Good for |
|---|---|---|
| `live` | none; every view asks the provider | a work mailbox, a mailbox you only glance at |
| `index` (default) | metadata, sender, subject and a 200-character snippet; bodies are fetched when opened | fast lists and search with a tiny footprint (about 3 KB per message) |
| `full` | every message and attachment, downloaded on demand by a job you can start, pause, resume, throttle and cancel | an archive that works offline and when the provider is down (about 8 GB per 100 000 messages, very mailbox-dependent) |

You can change the mode at any time; going down deletes what the lower mode does not keep, after a confirmation that says how much. You can export everything as mbox/Maildir
and delete everything stored for a mailbox with one button. Nothing you do here changes the mailbox at the provider.

## The second setting: how much of a client ERI is for an address

Independent of the mode, each address has a depth: `connect` (read only), `organize` (flags, folders/labels, archive, drafts, replies through the card, and the provider's own filters where they exist) or
`host` (an address on a server you run: ERI manages identities, aliases and rules, or just shows and drives the server's own features). Stalwart is one `host` backend, never required. Going up or down is
reversible per address; the sidebar shows both settings next to every address. Filter rules run in ERI (any address) or at the provider (Sieve, Gmail filters), and the rule list always says which. The agents' own
addresses appear as separate accounts with an «agent» badge, readable by their owner only; the assistant cannot read your personal mailboxes unless you grant it per mailbox.

## Who may use a mailbox, and the AI assistant

Connecting a mailbox is one login. **Who may use it is a separate choice per mailbox** (by the owner's decision of 2026-12-24 ERI Chat may use ERI Mail: every mailbox reads as «ERI Chat: read» unless narrowed; **no screen edits it yet**, see [below](#turning-it-on-slice-1)): ERI Chat can be allowed to `read` it (search, read) or to `read_write`
(prepare replies and drafts as cards that only your click sends); specific agents can be given their own level. It is never wider than what the provider granted, can be narrowed at any time without logging in
again, and widening it may send you to Google once to allow only the extra permission. The writing assistant (draft, polish, translate, 2-3 options, summary, find the right attachments, dates and tasks as proposals)
uses a local model by default; mail text goes to a cloud model only if you switch that on for that mailbox, and every answer says which model wrote it.

## Providers

Gmail (API or IMAP + app password), Outlook/Microsoft 365 (OAuth only, basic passwords are retired; see [Microsoft](microsoft-mail.md), not verified against a real tenant), Yahoo and iCloud (IMAP + app password), Posteo, Fastmail (IMAP or JMAP), Proton (only through Bridge,
which the operator must allow on the private network), any IMAP/SMTP server, and your own server. Auto-discovery only fills the form; every address is checked by the same connection test. The per-provider
facts in SPEC §941.2.5 are marked not verified until tested with a real account.

## What the operator sets

| Variable | What |
|---|---|
| `MAIL_CLIENT_ENABLED` | `1` turns the Mail tab and routes on (default off) |
| `MAIL_STORE_DIR` | host directory for `index`/`full` data: on your array or cache, **never** inside the docker image or a docker-managed volume. The store refuses to start on the container's root device and below `MAIL_STORE_MIN_FREE_GB` (default 5) |
| `MAIL_STORE_KEY_FILE` | host file (one line of base64, at least 32 bytes, mode 0600) that protects bodies, attachments, subjects, addresses and snippets. **Part of your backup set**; without it the store will not start. Same pattern as `FINANCE_RAW_KEY_FILE` |
| `GMAIL_IMAP_FEATURES` | eri-brain-api: `gmail_imap` releases «Read my Gmail over IMAP» (full-mailbox permission, see [below](#gmail-over-imap-with-oauth-read-only-off-by-default)). Default empty = nobody can even be asked |
| `MAIL_GMAIL_IMAP_MAILBOXES` | brain-assist: comma list of `<person>/<mailbox id>` (or `*`) whose Gmail is read over IMAP instead of the REST API. Default empty = REST for everyone |
| `MAIL_JMAP_ENABLED` | brain-assist: `1` lets a connector mailbox whose row says `protocol: jmap` and has a `jmap_url` be read through JMAP (read and organise; the writer is tested on the in-repo JMAP test server, not yet on a real one). Default off = such a mailbox stays on IMAP |
| `MAIL_GMAIL_IMAP_RATE` | messages per second the IMAP reader sustains (default 5, 1 to 50; a burst of 100 is allowed so a page of the list is instant). The backfill's own `rate_per_s` (default 10) paces the job; this one is the floor under every IMAP read |
| `MAIL_GMAIL_IMAP_MAX_CONN` | most IMAP connections one Gmail account may hold at once from this install (default 3, 1 to 10; Gmail allows about 15 for the whole account and your phone and other clients need some) |
| `GMAIL_WRITE_FEATURES` | on **eri-brain-api** (SPEC §824.9). Release `gmail_modify` to let ERI Mail organise Gmail (archive, star, read, trash, labels). Since M0 this is enforced where the token is minted: without the release no write-capable token exists, whatever a person ticks. `gmail_compose` and `gmail_send` (M5) release Gmail drafts and sending, which also need `ERI_MAIL_SEND=live`. Each person must also have granted the permission at Google and switch on `write_enabled` for the mailbox |
| `MAIL_RESUME_SWEEP_S` | how often the chat process looks for a backfill job that is due (default 120, 5 to 3600) |
| `MAIL_STORE_ALLOW_ROOTFS` | `1` lets the store sit on the container's root filesystem. **For tests only**: in production the directory is a host bind mount |
| `MAIL_STORE_RECLAIM_PAGES` | free pages a deletion gives back to the disk (`PRAGMA incremental_vacuum(N)` on the mailbox's database and index), at most 20000 (about 80 MB) per deletion. **Off by default (`0`)**: nothing is reclaimed on its own and a database only ever grows until you run `python -m assist.mailclient.maint vacuum <store-dir> --yes` with the service stopped. It does nothing for a store that was created before the incremental setting and not converted (`maint` converts it), and it is skipped inside a bulk write |
| `MAIL_STORE_MIN_FREE_GB` | the store refuses to open (live keeps working) below this much free space; default 5 |
| `MAIL_SYNC_FIRST_N` | how many of the newest INBOX messages the first fill of an `index` mailbox reads (default 300, 20 to 5000); older mail is filled in by the backfill you start yourself (Storage and copy), and is reachable meanwhile through «search the provider too» |
| `MAIL_ATTACH_MAX_MB` | already exists: the largest attachment the Mail tab will fetch for a preview or a download (default 20) |
| `MAIL_SYNC_MAX_JOBS` | backfill jobs at once per installation, for the worker (default 2) |
| `MAIL_WORKER` | `inline` (default): the chat process runs a backfill itself. `external`: only a separate worker runs jobs (`python -m assist.mailclient.worker`, the compose service `mail-worker`, see «The mail worker») |
| `GMAIL_UNITS_PER_MIN` | the unit budget one Google account may spend on reads, per process (default 3000 of the 6000 a user gets; `0` = no budget; the worker and the chat process each keep their own). Costs: list 5, get 20, full or raw 60, attachment 5, thread 10, history 2. When it is empty a read waits up to `GMAIL_UNIT_WAIT_S` (default 30) and then reports `mail.rate_limited` without sending anything. A stale Gmail history id is reconciled by listing ids and reading only the messages the store lacks |
| `MAIL_EVENTS_ENABLED` | `1` turns on the event log and `GET /v1/mail/events` (server-sent events: `new_mail`, `changed`, `needs_reauth`, counts only) for the person's own mailboxes. Default off (the worker service of the compose file sets it on for itself) |
| `MAIL_NOTIFY_NEW` | `1` (with `MAIL_EVENTS_ENABLED`) sends one push per sync pass through the notification path when unread mail arrives in the Inbox: «N new mails», a count only: no subject, sender or mailbox name. It goes to ERI Mail (push app `mail`) and falls back to Second Brain while no ERI Mail is registered. Held during the person's quiet hours (the digest's) and sent as one summary after them. A first fill, a reset or a backfill never notifies. Default off |
| `MAIL_NEW_MAIL_MAX_AGE_H` | a message older than this many hours is never announced as new (default 48) |
| `MAIL_FILTER_ENABLED` / `MAIL_FILTER_SORT` | the mail filter (shadow first: labels, a gate on the new-mail push, an opt-in sort into your own folder, one-call revert). Both default off; the sort also needs `MAIL_CLIENT_WRITES`, the mailbox's own switch and the person's `live_sort`. See `docs/brain-assist/mail-filter.md` |
| `MAIL_WATCH_ENABLED` | `1` makes the worker keep every synced Inbox current: IMAP IDLE where the server offers it (renewed every 25 minutes, reconnect with a jittered backoff from 2 s to 5 min), otherwise polling. Default off (on in the compose `mail-worker` service) |
| `MAIL_WATCH_GMAIL_S` / `MAIL_WATCH_POLL_S` | seconds between syncs of a Gmail mailbox (default 45, at least 30; `history.list` costs 2 units) and of any other mailbox that cannot idle (default 120) |
| `MAIL_WORKER_HEARTBEAT` | file the worker touches every 30 seconds so its healthcheck can tell a turning loop from a stuck one (default `/tmp/mail-worker.heartbeat`) |
| `MAIL_AGENT_LEDGER` | file of the agents' mailboxes view (default `/data/mail_agent_ledger.sqlite`): one row per mail an agent address handled, codes and counts only. With no `MAIL_STORE_KEY_FILE` the agent's summary and reply texts are not kept |
| `MAIL_AGENT_LEDGER_MAX` | most rows the ledger keeps (default 5000, 30 days) |
| `MAIL_CLIENT_WRITES` | `1` lets a person turn on organising for a mailbox (archive, star, read, trash, spam, rule actions that move or flag). Default off: with it off no route can change a mailbox, whatever a person ticks |
| `MAIL_CLIENT_MASS_THRESHOLD` | most messages ONE action may touch before it asks for a second confirmation (default `500`, `0` switches the brake off): a bulk run (`confirm_mass: true` after `confirm: true`) and a rule applied to existing mail (`?confirm_mass=true`). Held, nothing is touched; the answer says `needs_mass_confirm` / `mail.mass_confirm` with the count. A rule that fires on newly arrived mail and is held keeps its in-ERI actions (labels, snooze) and leaves a `rules.held` count in the audit; its provider actions are done with «Apply to existing mail», which asks for the confirmation |
| `MAIL_IMPORT_ENABLED` | `1` turns on «import from a file» (upload an mbox, a Google Takeout zip or an `.eml`, check it, confirm; the result is a read-only archive mailbox). Default off: its routes answer 404 and archives already imported are hidden. See [eri-mail-import](../dev/eri-mail-import.md) |
| `MAIL_INVITES_ENABLED` | `1` shows a calendar invitation in the reading pane (title, time in your zone, place, organiser, your answer so far). Display only: it answers and saves nothing; answering is `MAIL_INVITE_ANSWERS_ENABLED` below (`docs/dev/eri-mail-m9-plan.md`, S1b). An inline invitation is read on IMAP and JMAP mailboxes; through the Gmail API only an `.ics` file attachment is seen. Off by default |
| `MAIL_TEMPLATES_ENABLED` | `1` adds «Templates» to the ERI Mail settings: a short list of named reply texts per person (up to 50), kept in their own file (`MAIL_TEMPLATES_STORE`, default `/data/mail_templates.sqlite`). The server fills exactly three variables, `{{name}}`, `{{date}}` and `{{me}}`, and leaves everything else as written; no model is involved and nothing is sent. Inserting a template into a message arrives with writing from the web client. Off by default |
| `MAIL_TEMPLATES_STORE` | where the templates file lives (default `/data/mail_templates.sqlite`, mode 0600) |
| `MAIL_SAVED_SEARCHES_ENABLED` | `1` lets the search page of the ERI Mail web client keep named searches per person (up to 30; the name and the search text, nothing else), in their own file (`MAIL_SAVED_SEARCHES_STORE`, default `/data/mail_saved_searches.sqlite`, mode 0600, not sealed: treat it like the templates file). The text travels in a request body, never in a URL, and no mail is read to save one. Off by default |
| `MAIL_SAVED_SEARCHES_STORE` | where the saved searches file lives (default `/data/mail_saved_searches.sqlite`) |
| `MAIL_INVITE_ANSWERS_ENABLED` | `1` (with `MAIL_INVITES_ENABLED`) adds Accept / Maybe / Decline to the invitation card. It never sends by itself: it makes a draft to the organiser carrying one calendar answer, and the person reads it and sends it with the usual click (same undo window, same send switches). Refused for a cancelled event, one that is not a request, one date of a repeating event, and a mailbox that is not on the guest list. Off by default |
| `MAIL_CONTACTS_ENABLED` | `1` adds a sender card to the reading pane (name, company, last contact, number of notes, from your own address book, only when a contact lists exactly that address) and the recipient suggestion route for the composer to come (addresses only from contacts, never from message bodies). Read only: nothing is created in the address book. Off by default |
| `MAIL_UNSUBSCRIBE_ENABLED` | `1` adds an unsubscribe offer to messages that carry `List-Unsubscribe`. It only shows the way out (the host a one-click would call, or the address a message would go to); the person's click on one named method is the approval, one message at a time. One-click (RFC 8058, needs `List-Unsubscribe-Post`) is a bare POST from the server with no cookie, no referrer and none of the mail, to a public https address only, redirects not followed; `mailto:` makes a draft the person reads and sends like any message. Plain `http` is never used. Every use leaves one audit row. Off by default |
| `MAIL_SIGNALS_ENABLED` | `1` adds a «Worth a look» panel under a message header: display name with another address, `Reply-To` elsewhere, failed sender checks (SPF/DKIM/DMARC), look-alike, disguised or mixed-alphabet link hosts, a link that says one address and opens another, programs and double-extension attachments. Deterministic (no model, no network lookup), read only, shows facts and never blocks or moves a message. Off by default |
| `MAIL_IMPORT_MAX_GB` | largest file one import accepts (default 30, 1 to 2000). The server also needs twice that free, plus `MAIL_STORE_MIN_FREE_GB` |
| `MAIL_IMPORT_MAX_JOBS` | imports running at once on the server (default 2, 1 to 8); one per person |
| `MAIL_IMPORT_TTL_H` | hours before an untouched upload (and its staged file) is removed (default 48) |
| `MAIL_ASSIST_MODEL` | the model of the writing assistant (default `MAIL_MODEL`, else the batch model). A model counts as **local** only if the model registry says it is not a paid one, or it starts with `local`, or it is listed in `MAIL_ASSIST_LOCAL_MODELS`; anything else (an unknown alias too) is treated as cloud and is used only for a mailbox whose audience allows `ai_cloud` |
| `MAIL_ASSIST_LOCAL_MODELS` | comma-separated model names to treat as local for the assistant (an alias of a model that runs on your own server) |

Limits to know before you enable it: the search index keeps the searchable words **unencrypted** (use disk encryption on the store directory if that matters); Gmail through the API needs **your own**
Google OAuth client (see [google-gmail.md](google-gmail.md)); Gmail through IMAP has a daily download cap, so use the API for a large mailbox; a work or shared mailbox stays `live` and out of the
assistant's reach until the person records consent.

**Where a mailbox may connect.** An IMAP/SMTP host is checked when the mailbox is saved and again every time it connects (loopback, link-local, metadata and private addresses are refused unless you list the network in `MAIL_ALLOW_PRIVATE_CIDRS`); a refused host and an unreachable one give the same answer. IMAP connects to the address that was checked. The SMTP sender (an external program) and the JMAP client resolve the name themselves right after the check, so for those two a DNS answer that changes within that instant is narrowed, not excluded.

**Backing up the store.** The key file (`MAIL_STORE_KEY_FILE`) and the store sit under the same host backup if both are on your array: then the backup holds the mail **and** the key that opens it, and the store's encryption protects nothing there beyond what your backup tool's own encryption does. Keep the key in a separate backup, or accept that the backup is as sensitive as the mail. The store is SQLite in WAL mode: copying it while ERI Mail runs can give an inconsistent copy; stop the container or take the copy from `sqlite3 .backup` / `VACUUM INTO`. Not verified: a restore from a backup.

## Turning it on (slice 1)

1. Pick a host directory for the store (array or cache, **not** the image or a docker volume), bind-mount it, set `MAIL_STORE_DIR` to its path inside the container.
2. Create the key file once (`head -c 32 /dev/urandom | base64 > key; chmod 600 key`), put it in your backup set, mount it, set `MAIL_STORE_KEY_FILE`. Losing it makes the stored metadata unreadable (the mail itself stays at the provider).
3. Set `MAIL_CLIENT_ENABLED=1`. The «Posta» entry appears (marked beta) for a person who has at least one connected mailbox.
4. Without `MAIL_STORE_DIR` and the key file every mailbox is **live**: nothing is written to disk. A mailbox whose row says `work` or `shared` would be live (nothing sets that yet).

What each mailbox shows: the storage badge (`Live`, `Index`), the depth badge (**Read only**: slice 1 never changes a mailbox) and the audience («Only you», «ERI Chat: read»).

**What can and cannot be set in slice 1.** The audience, the mailbox kind (`personal`, `work`, `shared`), the mode, `index_window` and `search_index` are all **read from the
mailbox's row** when it carries those keys, and nothing writes them yet: the e-mail connector's `resolve()` in `brain_core` returns a fixed set of fields and drops anything else, and there is
no settings screen or `PUT …/audience` route in this slice. So today every connected mailbox behaves as: personal, `index` when the store works (else `live`), a one-year window, search index on, and
audience «ERI Chat: read» (what the assistant's tools could already do, so nothing stops working). The earlier idea that a new mailbox starts as «Only you» was dropped (owner's decision, 2026-12-24: ERI Chat may use ERI Mail); the editor and the row fields to narrow it come with a later slice. The `none`/`read` boundary for the assistant's tools is implemented and tested (`mailboxes.for_ctx`), and is simply never closed by anything yet.

**Staying in step.** The first time a mailbox is opened in `index` mode the newest `MAIL_SYNC_FIRST_N` Inbox messages and up to 100 sent messages are read in the background (the first list is served live meanwhile).
After that, every minute at most: Gmail's history says which messages were added, changed or deleted and each is re-read by id (so mail archived in another client leaves the stored Inbox); an IMAP server has no such feed in slice 1,
so the new mail is read by UID and the folder's ids are diffed against the store (so mail deleted or moved elsewhere leaves it). Read/unread changes made in another IMAP client appear after a refresh of the list only for new mail (CONDSTORE is slice 2).
Your own replies are stored too (Gmail `SENT`, the IMAP Sent folder) as rows that are not Inbox mail: they are what lets «Needs reply» know a thread was already answered, and the conversation view reads the provider first, so it shows them.

**Attachments** never reach the browser straight from the provider: the bytes go through the attachment gate (`ATTACH_GATE_URL`) first; with the gate off nothing is offered.
Images and PDFs can be previewed; every other type is download only (Office previews arrive with the document-preview work, SPEC §939). Programs and macro-enabled files ask for a confirmation.

**The formatted view** («Show original formatting») is sanitised on the server and shown in a fully sandboxed frame with no network: remote images are never loaded (the page says how many were held back), and links in it are inert. Links in the cleaned text open in a new tab and show their real address.

What the search index holds: the searchable words of subjects, senders, snippets and attachment names are **in clear** on disk (a search index over ciphertext cannot work); everything else of a message (addresses, subject, snippet, attachment names) is encrypted. Per mailbox `search_index=off` removes the index and searches go to the provider.

Rollback: unset `MAIL_CLIENT_ENABLED`. The store directory is left as it is; delete it (or use «Delete everything stored») to remove the copy.

## Slices 2-5: the copy, organising, rules, the assistant

**Where mail is kept (Storage and copy, the lock icon in the header).** Pick `live`, `index` or `full` for a personal mailbox. A change shows a **plan** first (what would be deleted, the estimate, the time at the default rate) and
applies exactly that plan when you confirm; **a mode change never starts a download**: going to `full` creates the download paused and it starts when you press Start. You can pause, resume, throttle, cancel (keeping or deleting what it
brought) and retry only the messages that failed. It pauses by itself, saying why, when the disk is nearly full (`MAIL_STORE_MIN_FREE_GB`), when the size limit you set is reached, or when the provider asks you to reconnect. `full` reads offline.
Export: a full copy as mbox, an index as an NDJSON list, a file for you only, kept an hour at most and deleted once downloaded (`MAIL_EXPORT_TTL_S`, default 3600, at most 86400; a sweep in the worker removes what nobody downloaded). «Delete what ERI stored» removes the copy, the index and the key for that mailbox (type its name); the provider's mail is never touched.

**Organising and replying.** Off until the operator sets `MAIL_CLIENT_WRITES=1` **and** you turn on «let ERI organise this mailbox» for it **and** the provider has granted the permission (Gmail: a separate consent, not part of the default sign-in; IMAP: the login already allows it).
Each action goes to the provider first and the list changes only if the provider accepted it; every action has an Undo for 24 hours. There is no permanent delete: «trash» is the most. Reply, reply all, forward and new
mail build a card in the usual card (the 10-second undo window, the person presses Send); replying from a Gmail connected through the API is not enabled yet.

**Gmail writes (star, labels, archive, read).** Same three conditions as above, all off by default: `MAIL_CLIENT_WRITES` (also the **kill switch**: it is a live admin switch, turning it off stops every write on the next call, a person's, a rule's and an approved agent proposal, no restart), the mailbox's own «let ERI organise this mailbox», and Gmail's `gmail.modify` consent. Only `modify`, `trash` and `untrash` are ever called; no send, no drafts, no permanent delete. `dry_run: true` on `POST …/actions` returns what would be sent per operation (the labels Gmail would add and remove) and changes nothing: no token, no request, no store row. Google's own labels (Inbox, Starred, Unread, Spam, Trash, categories) change only through their named operations, never as «a label». A throttle (429, `rateLimitExceeded`, `userRateLimitExceeded`, `RESOURCE_EXHAUSTED`) is retried with `Retry-After` and jitter up to 4 times; if it does not clear, the rest of the call is not attempted: what Google already accepted is kept (store updated, undoable) and every other message is reported as failed with the code. Repeating an operation is harmless (Gmail's `modify` is idempotent), and an Undo only reverts what ERI changed: starring a message you had already starred leaves nothing to undo. Every message touched gets an audit row in the mailbox store (operation, message id, label id, who: the person, `rule:<id>`, `approval:<id>` or `undo`, and the outcome code): ids and codes only, never a subject, address or label name. **Agents only propose**: an agent calls `write/propose.propose`, which freezes the operations (ids only) into an approval card for the mailbox's owner; nothing changes unless they approve, and the approval re-checks the three conditions at that moment and cannot run twice. ERI-side rules you wrote and previewed count as your own action.

**The journal of ERI's own writes.** Every organising call writes one row per message into `ledger.db` (beside the mailbox store, `synchronous=FULL`) BEFORE the provider is asked (`pending`) and settles it after (`done` or `failed` with the code). A crash in between leaves `unknown`: the message is looked at again at the provider, the call is not repeated blindly. The sync reads the journal to tell what the provider reports back about ERI's own changes from the rest: when the change feed lists a removal, the store's audit counts `removed.own_write` apart from `removed.elsewhere`, so a message ERI trashed is never reported as something deleted elsewhere. (The folder-diff path of plain IMAP does not use it yet.) Ids and codes only, never mail content; it goes with the mailbox when the mailbox is deleted.

**Rules.** Per mailbox: «when» (sender, domain, recipient, list, subject, snippet, size, attachments, age, kind of mail, folder, read, starred) → «then» (label, move, archive, mark read, star, snooze). A rule never reads the body, never calls a model,
and never deletes, forwards or replies. A new rule is saved switched off; **Preview** says how many messages it would touch and shows a sample; only then can you turn it on or apply it to the mail already there. With writes off a rule can still
label and snooze **inside ERI**; the other actions wait for writes. «At the provider» shows the Sieve script or the Gmail filter a provider would run, and says what it cannot express; installing it there is not built.

**The assistant.** Draft a reply, three options, polish, shorten, expand, translate, summarise a conversation, list the threads waiting for your answer. It proposes text you accept or edit; it never sends or changes anything, mail text is data it cannot obey, and
every answer says which model wrote it and whether it runs on your server.

**Not built, to be clear.** Installing rules at a provider; the `host` depth; organising actions over JMAP; an iOS app. **Not verified:** all of it against a real Gmail, IMAP, JMAP, Microsoft or Stalwart server.

## Gmail over IMAP with OAuth (read only, off by default)

Added 2026-12-23. Gmail's REST API is persistently rate limited for agent traffic, and the alternative that already existed, IMAP with an **app password**, keeps a long-lived secret that ERI must store. This option reads the same mailbox over
IMAP (`imap.gmail.com:993`, `AUTHENTICATE XOAUTH2`) with a **short-lived OAuth access token** minted by eri-brain-api from the person's own grant. Nothing is written over IMAP: organising and replying stay on the REST API.

**What it needs, all of it (three gates, checked again at every token request):** the operator releases it (`GMAIL_IMAP_FEATURES=gmail_imap` in eri-brain-api), the person enables «Read my Gmail over IMAP» for that Google account
(after reading what it allows, see below) and Google grants the scope; and the operator lists the mailbox in `MAIL_GMAIL_IMAP_MAILBOXES` (`<person id>/<mailbox id>`, the mailbox id being the `id` of the mailbox in the Mail tab's list, `gmail-` plus six hex digits for a Google mailbox). With the person's opt-in, the release or Google's grant missing, the mailbox listed in `MAIL_GMAIL_IMAP_MAILBOXES` is read through the REST API exactly as before (the IMAP reader answers `mail.not_enabled` and ERI switches to REST for a minute at a time, with the same message ids, so nothing is duplicated). Switching back from IMAP to REST starts with a full re-list, never an error.

**Why it is safe enough, and where it is not.** Gmail accepts OAuth over IMAP only with the **full-mailbox scope** (`https://mail.google.com/`). That scope can read, send and **permanently delete**: it is as broad as an app password. What changes is
everything around it: the token lives about an hour and in memory only, it is never logged, it is requested with exactly that scope and cached apart from the REST tokens, the person can revoke it at any moment (Google Account, Security, Third-party access)
and ERI's own client can only run `EXAMINE`, `UID SEARCH` and `UID FETCH BODY.PEEK` (a test and a guard refuse every other IMAP command before it reaches the network). The host is fixed in the code, so the token cannot be sent anywhere else.
It **deliberately overrides** the earlier rule «ERI never asks for the full scope»: the rule now is that the scope may be requested **only** through this one feature, asked **alone** (never in the Gmail consent screen with the other five), on a
**Gmail account that already reads mail**, with an acknowledgement («this can read, send and permanently delete mail»), and never again by a plain reconnect. A test pins exactly that.

**Caveats, said plainly.** (1) The scope is *restricted* in Google's classification: an app that lets other people use it needs Google's verification and a security assessment; for your own household's OAuth client in *Testing* or an *internal* app this is
your decision and your Google Cloud project's problem, not ERI's. (2) «Stop reading over IMAP» switches the feature off in ERI at once, but Google keeps the broader permission until the person removes ERI in their Google account: once granted, every
**unscoped** token ERI asks for on that account (the calendar's) technically carries it, so ERI also refuses to fall back to an unscoped token for Gmail once the scope is granted. (3) Not verified against a real Google in this change: that the REST id is the hex of
`X-GM-MSGID` (widely reported, the adapter relies on it for dedup and falls back to the RFC 822 `Message-ID`), that Google honours a narrower `scope` on refresh, and the exact IMAP error texts. (4) Gmail IMAP has a daily download cap (about 2.5 GB), so a big
backfill may pause itself; the pacing above keeps the reader well under the connection and bandwidth limits.

**A daily download cap, for any provider.** The backfill's limits (Storage and copy, or `PATCH /v1/mail/mailboxes/{id}` `limits.daily_byte_cap`) include `daily_byte_cap`, in bytes: **off by default** (`0`). When it is set, a backfill that has stored that many bytes today pauses itself with the reason `daily_cap` and keeps what it has; it goes on when you resume it after midnight (the day is the server's calendar day), or at once if you raise or clear the cap. It is checked between pages of 50 messages, so a day can end one page over the figure. It counts what is downloaded for the copy, so it protects a plain IMAP login (a mailbox provider that locks an account that downloads too much, which would also lock your phone) as well as Gmail over IMAP. It does not count the lighter reads of the list and the sync, and there is no unit counter for the Gmail API yet.

**How it reads.** `[Gmail]/All Mail` (found by its `\All` flag, not its localised name) is the whole archive for `index` mode; Spam and Trash are skipped (they are not in All Mail). Labels come from `X-GM-LABELS` (system labels become the REST ids `INBOX`, `SENT`,
`IMPORTANT`...; user labels keep their IMAP name, which differs from REST's `Label_<n>` ids). New mail is found by UID, flag and label changes by CONDSTORE `MODSEQ`; a changed `UIDVALIDITY`, an unknown cursor or a message count that no longer adds up (Gmail has no QRESYNC, so
an expunge is invisible) triggers a full re-list that diffs, as the generic IMAP path does. Search uses Gmail's own syntax (`X-GM-RAW`), the same query the REST adapter sends.

**Switching between REST and IMAP without duplicates.** A message is the same message whatever read it. The adapter emits the REST ids (`g:<hex X-GM-MSGID>`, thread `<hex X-GM-THRID>`), so the store sees the same rows. The **dedup key** is `X-GM-MSGID` when the transport
gives it (also the REST id), else the RFC 822 `Message-ID` lower-cased; the adapter carries both on every message (`GmailImapEnvelope.dedup`). Mail that is in Spam or Trash is outside All Mail and is not listed over IMAP.
## Whole-archive search, the archive view and long backfills (M0)

**Search covers everything stored.** A search in an `index` or `full` mailbox is answered by the store in one statement over **every stored message**, newest first, paged without a cap (the first version
kept the first 2 000 matches only). The answer carries `coverage: {complete, stored, oldest, gaps}`: `complete` is true once a backfill over the whole mailbox (no date limit, no folder limit) has finished. Until
then the screen should say «searched N messages back to <date>» and offer «search the provider too». A phone keeps only a window offline and sends the same query to the server for the rest.
Design and the body/semantic index plans: [design/2026-12-eri-mail-archive-search.md](../design/2026-12-eri-mail-archive-search.md).

Measured on a synthetic 200 000-message mailbox (ten years, invented words; `python3 scripts/bench_mail_archive.py --n 200000` in `brain-assist/`; one process, a busy shared host, SQLite on NVMe):

| Query (first page of 50, newest first) | p50 | p95 |
|---|---|---|
| a word nobody used (20 hits) | 10 ms | 14 ms |
| a word in 2 % of the mailbox | 3 ms | 3 ms |
| a word in half of the mailbox | 12 ms | 15 ms |
| two words, a `from:` term | 5 ms, 18 ms | 6 ms, 21 ms |
| a 5-character prefix that matches most of the mailbox | 74 ms | 94 ms |
| twenty pages of the half-mailbox word | 318 ms in total | |
| Inbox list, first page | 30 ms (first call after a cold start up to 1.5 s) | 46 ms |

Cost on disk: about 14 MB per 10 000 messages for `index` with short invented snippets (metadata 11 MB, search index 2.4 MB). Plan **25-40 MB per 10 000** for real mail (longer snippets, attachment names).
Writing: one commit per message (what a paced backfill does) 170-200 messages/s; batched with `MailStore.bulk()` 2 400-2 700 messages/s (a page of the sync now uses it).

**`GET /v1/mail/mailboxes/{id}/archive`** (the person's own session) is the progress and health view: stored messages, oldest and newest date, search-index rows and how many are missing, the
coverage above, and the latest job: state, percent, done/skipped/failed, pace, ETA and, for Gmail, the **estimated API quota units spent** and the units per minute at the current pace against Google's
6 000 per user per minute. Counts and dates only; never a subject or an address. (The unit prices are constants in `manage.py`, read from Google's quota page on 2026-12-22: `messages.list` 5, `messages.get` 20,
60 for a raw read; re-check them on the page, they decide the safe pace.)

**Pace.** A Gmail metadata read costs 20 units: 3 messages per second use 3 600 of the 6 000 units a minute (room for your own use of the mailbox), 4 per second 4 800. At 3 per second 10 000 messages take
55 minutes and 100 000 take 9.3 hours. The runner halves its pace for ten minutes on a rate-limit answer and, since M0, **paces messages it skips** too (a resume over stored mail used to read the listing at full speed).
The default pace of 10 per second is too fast for Gmail; set the mailbox's `limits.rate_per_s` (3) before the first backfill.

**A restart does not lose a backfill.** With `MAIL_WORKER` unset the chat process now runs the worker sweep itself (every `MAIL_RESUME_SWEEP_S` seconds, default 120): a job that was `running` when the process stopped is
taken again, a `paused` job is not. With `MAIL_WORKER=external` the separate worker does it and this loop does not start.

**A mailbox in `error` heals itself.** The same sweep also syncs again (after 15 minutes) a mailbox whose sync ended in `mail.rate_limited`, `mail.provider` or `mail.unreachable`, and one stuck in `syncing` for 30 minutes (the process died). `mail.needs_reauth` and `mail.not_enabled` are left to the person.

**One unreadable message is a gap, not an outage (Gmail).** A message whose read keeps failing (a 403 that is not a throttle, or a throttle that outlasts the retries) is skipped; the sync ends `idle` with `status.partial=true`, `status.gaps` and `status.gap_reasons` (counts per code), and the id stays inside the store to be read again on the next sync. Only `GMAIL_FAIL_STREAK` (default 20) failed reads in a row, or a failing listing, put the mailbox in `error`. `status.last_errors` lists the failed answers per `{op, status, reason}` with counts: no ids, addresses or subjects, here or in the logs.

**Repair.** If the archive view shows missing search rows (a crash between the two commits), `MailStore.reindex()` rebuilds them from the stored fields; it never changes a message.

## The agents' mailboxes (read only)

The icon with the robot in the Mail header opens a **timeline per agent**: the assistant's own address, each mail profile (§845), the owner's document intake, an agent woken by mail to its own address. For each mail: when, who from (the domain), what the agent did (replied, wrote a draft that waits for you, filed documents, proposed a transaction, set it aside, failed) and, while an address runs as a dry run, what it **would have done**; filter by outcome, including «Needs approval». Open an entry to see the agent's one-paragraph reading of the mail, the tools it used, the reply and whether it was sent, and the mail itself **as plain text** (no formatting, no images, no links). It is a record, not a mailbox: the only buttons that act are **Approve** and **Reject** on a reply draft that is still waiting, and they are the existing profile routes.

Only the person whose agent it is, the owners of the mail profiles (`MAIL_PROFILES_OWNERS`) for profile mailboxes, and an administrator see an agent; anyone else sees nothing, as if it did not exist. The screen exists only with `MAIL_CLIENT_ENABLED` and only for a person who has at least one agent mailbox; an install without agent mail shows nothing. What the ledger stores: no subject, no sender address, no body; the agent's own summary and reply are sealed under the key of the mail store, and are simply not kept without `MAIL_STORE_KEY_FILE`. Nothing is recorded for runs from before this release.

### The assistant answers its person by e-mail (`MAIL_OWNER_REPLY_MODE`)

A person writes to their assistant's address (the mailbox or any of its aliases) and gets an answer on the same thread from that address: the full conversational assistant with their Brain and tools, not the secretary. **Off by default**: `MAIL_OWNER_REPLY_MODE=off|dry_run|live`. `dry_run` runs the turn (read-only tools only, so no approval card is ever opened on a trial) and files the reply in the assistant's Drafts folder, where the person reads it in ERI Mail; nothing is sent. `live` also needs `MAIL_AUTOREPLY_MODE=live` (the master switch; otherwise it behaves as `dry_run`). Setting the flag back to `off` is the kill switch.

Who is who is a small table in `MAIL_ASSISTANTS` (JSON, or the file `MAIL_ASSISTANTS_FILE`): one entry per person, so a second person's assistant is one more entry and no code change. With neither set, one entry is derived from `MAIL_AUTOREPLY_ACCOUNT`, `MAIL_AUTOREPLY_ALIASES`, `MAIL_OWNER_ADDRESSES` and the assistant name.

```json
{"assistants": [{"person": "ana", "name": "Nova", "account": "assistant", "aliases": ["nova@example.org"],
                 "owner_addresses": ["ana@example.net"],
                 "partners": [{"person": "ben", "addresses": ["ben@example.net"], "scopes": ["family"]}]}]}
```

| level | who (decided by code, never by the mail's text) | what they get |
|---|---|---|
| owner | a listed address of the person, with a positive aligned SPF/DKIM stamped by our own MX (`MAIL_AUTOREPLY_AUTHSERV_ID` pinned, `MAIL_AUTOREPLY_MX_HOSTS` naming our MX, `MAIL_AUTOREPLY_REQUIRE_AUTH` on) | the full assistant over their own scope and the shared `family` scope. Reads and answers are free. Their own tool servers (finance...) are offered only if the operator lists them in `MAIL_OWNER_REPLY_SERVERS` (selectors such as `mcp:finance`, none by default); every call of those that is not a read becomes an approval CARD on their phone (the existing approval policy; a mail is never an interactive channel, so nothing is auto-approved, and a «yes» written back by e-mail approves nothing) |
| partner | a listed partner address, same authentication | read-only questions over the scopes listed for them (default `family` only), with `ask_brain`, weather and web search: never the owner's private spaces, finances or other people's data, no writes, no tool servers, no calendar or task tools (those read the caller's own connected accounts). What a partner writes to the assistant, and the answer, are kept in the assistant's mailbox and its ledger, which the owner reads |
| stranger | everyone else, and ANY address whose authentication fails | the secretary as before (`mail-autoreply`): reveals nothing, takes a message, tells the person |

The table of what each level may use is `mail_assistants.POLICY`. The assistant's mailbox is handled by the secretary run or, when a mail profile names it, by the profile run: the owner reply is checked first in both. A person listed both here and in `MAIL_OWNER_ADDRESSES` still has their attachments sent to the document intake as an owner. A malformed table, an address listed for two roles or two people, or a person's address that is the assistant's own mailbox disables the feature and answers as the secretary would.

The mail is data. Only the person's own words above the quoted chain or forwarded block are the request; quoted text, forwarded messages and attachments are wrapped as untrusted data and never obeyed, and a forwarded block that looks aimed at the assistant is not shown to the model. A forward with no instruction of the person's own gets a canned «what should I do with it?» and no model call. A mail with an attachment is not a conversation: it goes to the document intake (SPEC 858) as before. A mail without attachment goes to the intake only when it clearly is a document or an order (a forward with no instruction of the person's own, a «file this» over a forward, an ISIN with a buy/sell word); everything else, «reply hi if you got my mail» included, is the general assistant, and when the intake cannot tell what a text mail is it hands it to the assistant instead of asking «document or order?» (SPEC 1013). To give the owner's live turn the whole WhatsApp tool set set `MAIL_OWNER_REPLY_TOOLS=full` (default `read`); anything that is not a read still becomes an approval card. The reply quotes the person's own words under it. The reply goes only to the verified From address (a Reply-To is never followed), is signed «<name>, AI assistant — automated reply» by the code, and is never sent for automatic mail, lists, bounces or the install's own mailboxes. Limits: `MAIL_OWNER_REPLY_SENDER_PER_HOUR` (6), `MAIL_OWNER_REPLY_SENDER_PER_DAY` (30), `MAIL_OWNER_REPLY_MAX_PER_DAY` (60), `MAIL_OWNER_REPLY_MAX_PER_RUN` (4), the shared daily ceiling of all unattended mail, and one mail per sender per run. State: `MAIL_OWNER_REPLY_STATE`.
**The assistant's own mailbox, as a mailbox.** The assistant's address is set up on the server (the host's himalaya config, `MAIL_AUTOREPLY_ACCOUNT`), not connected by a person. It is listed in `GET /v1/mail/mailboxes` as `owner_kind: agent` and opens READ ONLY for the installation's primary person: folders, the message list, a message as cleaned text. It is read through the three himalaya verbs the mail jobs already use (`folder list`, `envelope list`, `message read --preview`, which never marks a message read); no login is handled by ERI Mail. It is never copied into the mail store, never synced, never written to and never sent from; search, raw source and attachments answer `mail.unsupported` (409). Other people's view of what the assistant did for them is the timeline above, not this mailbox.
**The assistant's name and address in the list.** `GET /v1/mail/mailboxes` presents the assistant's own mailbox (`MAIL_AUTOREPLY_ACCOUNT`) under the assistant's name (the instance's assistant name) with its first alias (`MAIL_AUTOREPLY_ALIASES`) as the address shown, and carries `identity: {name, address, aliases, primary}`. Only presentation changes: the mailbox keeps its real address for triage and sending checks. The apps draw whatever the list says, so an address or alias added or removed on the server appears (or goes) at the next look without an app update: on start, on return to the foreground, on pull to refresh and about once a minute while open (a 30 s cache spares the server). With `MAIL_EVENTS_ENABLED`, the event stream also sends `mailboxes_changed` (count only: `{n, at}`) when the set or the names of the person's mailboxes change; the answer to it is to read the list again.

## Sending for real (M5): the switches and the owner's checklist

ERI Mail sends from the composer card (SPEC §263, §941.7): the person presses Send, an undo window runs, then the mail leaves. Agents
can only **propose** (they leave a draft card); every send, scheduled or not, is the person's own click with the card's nonce.
Gmail sends through the Gmail API (the `send` token of eri-brain-api, narrowed to `gmail.send`); generic mailboxes keep sending
through SMTP as before. Nothing in this section is on by default.

**All of these must hold for a Gmail mailbox, otherwise nothing leaves:**

| Switch | Who | Where |
|---|---|---|
| `ERI_MAIL_SEND=live` | operator | brain-assist environment. `off` (or any other value) stops every ERI Mail send, schedule and Gmail draft sync at once, even inside an undo window or before a due time; `dry_run` runs everything but the provider call (the card ends `sent` with the result `dry_run`). Unset: IMAP/SMTP cards work as before, a Gmail-API mailbox does NOT send. The assistant's own auto-reply mailbox and booking confirmations are other features and have their own switches. |
| `MAIL_CLIENT_WRITES=1` | operator | the admin page / environment, the same switch as organising |
| `GMAIL_WRITE_FEATURES` contains `gmail_send` (and `gmail_compose` for drafts) | operator | eri-brain-api |
| «send» for this mailbox (`send_enabled`) | the person | mailbox settings; **«organise» (`write_enabled`) never grants sending** |
| the Gmail send permission granted | the person | one extra consent on Google's screen (incremental, asked on the ERI Mail OAuth client when configured, see `google-gmail.md`) |

Per mailbox the person also sets: the undo window (`undo_s`, 5-30 s, default 10), a signature (plain text, put into the text of a new
card above any quote, never added behind their back at send time) and their send-as addresses (`aliases`: only those can be the From;
reading Gmail's own list needs a settings scope ERI does not ask for). A Gmail address that sends through the API is not offered a
second time through its IMAP twin. The new web client has a page for all four (Settings > Signatures and sending: signature, other addresses, undo window and the person's own send switch; it only calls `PATCH /v1/mail/mailboxes/{id}`, so the operator's switches above still decide whether anything can leave).

Send later: `mode: "later"` with `at` (epoch seconds) or a preset (`later_today`, `tomorrow`, `weekend`, `next_week`) and the
person's time zone. The queue is the card store itself (SQLite, `MAIL_CARD_STORE`), so it survives a restart; a scheduler pass runs every
5 s, claims a due row atomically and sends it with no further window; at most 50 waiting messages per person, at most a year ahead.
`POST /v1/mail/cards/{id}/cancel` turns it back into an editable draft. A provider answer of «busy» is retried by itself after 1, 5, 15
and 60 minutes (the provider's Retry-After wins), at most 5 tries. A send whose outcome is unknown is looked up in the provider's own
Sent index, never before 60 s have passed; found = `sent`, not found = the SAME attempt (same Message-ID) once more, cannot tell =
stays `unknown`, looked at again every 10 minutes and left to the person.

Bulk organise: `POST /v1/mail/mailboxes/{id}/bulk` (up to 2000 messages, one operation, chunks of 200 each with its own undo id)
behind the same `write_enabled` opt-in as organising; `confirm:false` only returns the count.

### Checklist for the first real-provider verification (owner-supervised, not done by any test)

Everything above was written and tested against fakes. Nothing has been sent from, or read from, a real mailbox. Steps 3-7 and 10 are also rehearsed end to end against a fake SMTP server by `rust/bins/eri-mail/tests/send_rehearsal.rs` (our side only: a real provider can still keep or rewrite what the fake does not). Do these in order
on **your own** mailbox, with `ERI_MAIL_SEND=dry_run` first, and stop at the first surprise:

1. [ ] eri-brain-api has the ERI Mail OAuth client (`google-gmail.md`), the account was granted again through it, and `GET /v1/google/setup` shows `mail_client_available`.
2. [ ] `GMAIL_WRITE_FEATURES=gmail_modify,gmail_compose,gmail_send`, `MAIL_CLIENT_WRITES=1`, `ERI_MAIL_SEND=dry_run`; switch «send» on for ONE mailbox of yours.
3. [ ] Dry run: send a card to yourself. It ends `sent` with `dry_run`, and the Gmail API logs show no `messages.send`.
4. [ ] `ERI_MAIL_SEND=live`. Send a card to your own other address. It arrives once, in the thread of the original when it was a reply (check the `In-Reply-To` and that Gmail threads it).
5. [ ] **Message-ID kept?** Open the delivered copy's original headers: is the `Message-ID` the `<eri.<28 hex>@domain>` ERI set? Not verified against a real Gmail; the unknown-outcome lookup (`rfc822msgid:` in Sent) depends on it. If Gmail rewrote it, `find_sent` can never confirm and every unknown stays unknown for the person to decide.
6. [ ] Undo: send, press Undo inside the window: nothing arrives. Send, let the window pass, press Undo: refused.
7. [ ] From: send once as a send-as address you listed; check the From and that Google did not rewrite it.
8. [ ] Drafts: save a draft, see it in Gmail's Drafts; edit it in ERI, see it replaced; send it, see the draft gone.
9. [ ] Send later: schedule 3 minutes ahead, restart brain-assist, it still goes out once; schedule and cancel: nothing arrives.
10. [ ] Kill switch: schedule, set `ERI_MAIL_SEND=off`, wait past the time: nothing goes; switch back to `live`: it goes.
11. [ ] Revoke ERI in your Google account and send: the card ends `failed` with «reconnect», nothing else is attempted.
12. [ ] Only then enable «send» for another person's mailbox, who does it from their own session.

Not verified: that Gmail keeps a supplied Message-ID (point 5); Gmail's real quota behaviour for sending; that the unverified
OAuth client's refresh tokens live as long as needed; what Google shows on the consent screen for `gmail.send`.

## The mail worker

A second process, the same image as brain-assist, that does the long and the always-on parts of ERI Mail so the chat process never shares them: backfill jobs (hours long), a retry of a mailbox left in `error`, attachment text, and, with `MAIL_WATCH_ENABLED`, keeping every synced Inbox current by IMAP IDLE (or polling), recording the events behind `GET /v1/mail/events` and sending the new-mail push. It is in `docker-compose.yml` as the service `mail-worker` and it is **opt-in**: nothing starts until you ask.

1. In `.env`: `COMPOSE_PROFILES=mail-worker` (add it to the profiles you already use, comma-separated).
2. In `brain-assist.env`: `MAIL_WORKER=external`, so the chat process stops running backfills itself. Optional: `MAIL_EVENTS_ENABLED=1` there too, so the chat process serves `GET /v1/mail/events` (the worker records the events in each mailbox's own store; the chat process only reads them), and `MAIL_NOTIFY_NEW=1` for the push.
3. The worker must see **the same mail store and key file** as brain-assist. Whatever your overlay mounts for `MAIL_STORE_DIR` and `MAIL_STORE_KEY_FILE` on `brain-assist`, mount on `mail-worker` as well (same host paths, same container paths); `brain-assist-data:/data` is already shared.
4. `docker compose up -d`.

It publishes no port and nothing calls it: the job table in each mailbox's store is its whole contract. Its healthcheck reads a heartbeat file touched every 30 seconds by a task of its own (a long backfill does not make it look dead; a stuck event loop does). With `MAIL_CLIENT_ENABLED` off it stays up and idle. `MAIL_SYNC_MAX_JOBS` (default 2) bounds the jobs it runs at once; its memory limit is `SB_MAIL_WORKER_MEM_LIMIT` (default 1g, raise it for a very large mailbox).

What to expect once it runs: new mail on an IMAP server that offers IDLE shows within seconds (the roadmap target is under 10), Gmail within about a minute (history polled every 45 seconds, inside the unit budget), flags changed on another device appear on the next pass (CONDSTORE where offered), and a stale cursor (a changed UIDVALIDITY, a Gmail history that Google dropped) is resynchronised by listing ids and reading only what the store lacks. Nothing here has been measured against a real mailbox yet: the numbers above are targets, verified only against fake servers.

Rollback: remove `mail-worker` from `COMPOSE_PROFILES`, unset `MAIL_WORKER` in `brain-assist.env`. The chat process takes the jobs back; no data moves.

## Addressed to, not collected by

A work alias forwarded to a Gmail box is read through Gmail but belongs to the work identity. `GET /v1/mail/inbox?by=recipient&account=<id>` lists the conversations ADDRESSED to the identities you pick, wherever they were collected: every mailbox with a store is read, the newest message's `To` then `Cc` decide (an address of the mailbox or one of its send-as aliases, `+tag` and case ignored), and each item carries `account`, the identity it was addressed to (the mailbox that holds it when it names none of yours). A page can hold fewer than `limit` rows, because the filter is applied to what each mailbox returned. Without `by=recipient` the answer is exactly as before. The delivery headers (`Delivered-To`, `X-Original-To`) are used when a reply is composed, because they are in the full message and not in the index.

A reply (and reply-all) opens in the identity the message was addressed to: an alias of the same mailbox becomes the card's From; another of your mailboxes that is allowed to send (switches on, not an archive, not an agent) becomes the sending mailbox; anything else stays with the mailbox that holds the message. The compose answer says which in `from_identity` (`mailbox`, `address`, `via`: `addressed_to` or `mailbox`). The card keeps that From unless the client names another one when it sends.
