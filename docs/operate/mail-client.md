[Index](README.md)

# ERI Mail: the mail client (design stub)

> **Status: slice 1 is implemented, READ ONLY, and off by default.** The contract is SPEC §941 (`docs/brain-assist/spec/0941-eri-mail-native-web-mail-client-over-any-provider.md`).
> What exists: the «Posta» tab (mailboxes, folders, smart views, list, conversations, search, cleaned text, a sandboxed formatted view, attachments through the
> gate), Gmail through the API and any IMAP server, the `live` and `index` modes, the per-mailbox audience. What does **not** exist yet, and the page below says so
> wherever it matters: compose, replies, flags, archive, labels, rules (slice 3), the backfill job, `full` mode, export (slice 2), the apps (slice 4), JMAP.
> Nothing here has been verified against a real mailbox yet: the tests use fake Gmail and IMAP servers.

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

Connecting a mailbox is one login. **Who may use it is a separate choice per mailbox** (default: only you, in the Mail tab): ERI Chat can be allowed to `read` it (search, read) or to `read_write`
(prepare replies and drafts as cards that only your click sends); specific agents can be given their own level. It is never wider than what the provider granted, can be narrowed at any time without logging in
again, and widening it may send you to Google once to allow only the extra permission. The writing assistant (draft, polish, translate, 2-3 options, summary, find the right attachments, dates and tasks as proposals)
uses a local model by default; mail text goes to a cloud model only if you switch that on for that mailbox, and every answer says which model wrote it.

## Providers

Gmail (API or IMAP + app password), Outlook/Microsoft 365 (OAuth only, basic passwords are retired; coming later), Yahoo and iCloud (IMAP + app password), Posteo, Fastmail (IMAP or JMAP), Proton (only through Bridge,
which the operator must allow on the private network), any IMAP/SMTP server, and your own server. Auto-discovery only fills the form; every address is checked by the same connection test. The per-provider
facts in SPEC §941.2.5 are marked not verified until tested with a real account.

## What the operator sets

| Variable | What |
|---|---|
| `MAIL_CLIENT_ENABLED` | `1` turns the Mail tab and routes on (default off) |
| `MAIL_STORE_DIR` | host directory for `index`/`full` data: on your array or cache, **never** inside the docker image or a docker-managed volume. The store refuses to start on the container's root device and below `MAIL_STORE_MIN_FREE_GB` (default 5) |
| `MAIL_STORE_KEY_FILE` | host file (one line of base64, at least 32 bytes, mode 0600) that protects bodies, attachments, subjects, addresses and snippets. **Part of your backup set**; without it the store will not start. Same pattern as `FINANCE_RAW_KEY_FILE` |
| `GMAIL_WRITE_FEATURES` | already exists (SPEC §824.9): release `gmail_modify` / `gmail_send` only if you want ERI Mail to organise or reply in Gmail; each person must also tick the permission and switch on `write_enabled` for the mailbox |
| `MAIL_STORE_ALLOW_ROOTFS` | `1` lets the store sit on the container's root filesystem. **For tests only**: in production the directory is a host bind mount |
| `MAIL_STORE_MIN_FREE_GB` | the store refuses to open (live keeps working) below this much free space; default 5 |
| `MAIL_SYNC_FIRST_N` | how many of the newest INBOX messages the first fill of an `index` mailbox reads (default 300, 20 to 5000); older mail is the backfill of a later slice, and is reachable meanwhile through «search the provider too» |
| `MAIL_ATTACH_MAX_MB` | already exists: the largest attachment the Mail tab will fetch for a preview or a download (default 20) |
| `MAIL_SYNC_MAX_JOBS` | **later (slice 2):** backfill jobs at once (default 2) |

Limits to know before you enable it: the search index keeps the searchable words **unencrypted** (use disk encryption on the store directory if that matters); Gmail through the API needs **your own**
Google OAuth client (see [google-gmail.md](google-gmail.md)); Gmail through IMAP has a daily download cap, so use the API for a large mailbox; a work or shared mailbox stays `live` and out of the
assistant's reach until the person records consent.

## Turning it on (slice 1)

1. Pick a host directory for the store (array or cache, **not** the image or a docker volume), bind-mount it, set `MAIL_STORE_DIR` to its path inside the container.
2. Create the key file once (`head -c 32 /dev/urandom | base64 > key; chmod 600 key`), put it in your backup set, mount it, set `MAIL_STORE_KEY_FILE`. Losing it makes the stored metadata unreadable (the mail itself stays at the provider).
3. Set `MAIL_CLIENT_ENABLED=1`. The «Posta» entry appears (marked beta) for a person who has at least one connected mailbox.
4. Without `MAIL_STORE_DIR` and the key file every mailbox is **live**: nothing is written to disk. A mailbox whose row says `work` or `shared` would be live (nothing sets that yet).

What each mailbox shows: the storage badge (`Live`, `Index`), the depth badge (**Read only**: slice 1 never changes a mailbox) and the audience («Only you», «ERI Chat: read»).

**What can and cannot be set in slice 1.** The audience, the mailbox kind (`personal`, `work`, `shared`), the mode, `index_window` and `search_index` are all **read from the
mailbox's row** when it carries those keys, and nothing writes them yet: the e-mail connector's `resolve()` in `brain_core` returns a fixed set of fields and drops anything else, and there is
no settings screen or `PUT …/audience` route in this slice. So today every connected mailbox behaves as: personal, `index` when the store works (else `live`), a one-year window, search index on, and
audience «ERI Chat: read» (what the assistant's tools could already do, so nothing stops working). The «new mailbox starts as Only you» default of SPEC §941.5D needs the editor and the row fields,
which come with a later slice; until then it is **not** applied. The `none`/`read` boundary for the assistant's tools is implemented and tested (`mailboxes.for_ctx`), and is simply never closed by anything yet.

**Staying in step.** The first time a mailbox is opened in `index` mode the newest `MAIL_SYNC_FIRST_N` Inbox messages and up to 100 sent messages are read in the background (the first list is served live meanwhile).
After that, every minute at most: Gmail's history says which messages were added, changed or deleted and each is re-read by id (so mail archived in another client leaves the stored Inbox); an IMAP server has no such feed in slice 1,
so the new mail is read by UID and the folder's ids are diffed against the store (so mail deleted or moved elsewhere leaves it). Read/unread changes made in another IMAP client appear after a refresh of the list only for new mail (CONDSTORE is slice 2).
Your own replies are stored too (Gmail `SENT`, the IMAP Sent folder) as rows that are not Inbox mail: they are what lets «Needs reply» know a thread was already answered, and the conversation view reads the provider first, so it shows them.

**Attachments** never reach the browser straight from the provider: the bytes go through the attachment gate (`ATTACH_GATE_URL`) first; with the gate off nothing is offered.
Images and PDFs can be previewed; every other type is download only (Office previews arrive with the document-preview work, SPEC §939). Programs and macro-enabled files ask for a confirmation.

**The formatted view** («Show original formatting») is sanitised on the server and shown in a fully sandboxed frame with no network: remote images are never loaded (the page says how many were held back), and links in it are inert. Links in the cleaned text open in a new tab and show their real address.

What the search index holds: the searchable words of subjects, senders, snippets and attachment names are **in clear** on disk (a search index over ciphertext cannot work); everything else of a message (addresses, subject, snippet, attachment names) is encrypted. Per mailbox `search_index=off` removes the index and searches go to the provider.

Rollback: unset `MAIL_CLIENT_ENABLED`. The store directory is left as it is; delete it (or use «Delete everything stored») to remove the copy.
