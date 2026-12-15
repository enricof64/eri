[Index](README.md)

# ERI Mail: the mail client (design stub)

> **Status: design only, nothing is implemented.** The contract is SPEC §941 (`docs/brain-assist/spec/0941-eri-mail-native-web-mail-client-over-any-provider.md`).
> This page is the operator guide that slice 1 will fill in; it exists so the variables and the promises are written down before the code.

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

## What the operator sets (planned)

| Variable | What |
|---|---|
| `MAIL_CLIENT_ENABLED` | `1` turns the Mail tab and routes on (default off) |
| `MAIL_STORE_DIR` | host directory for `index`/`full` data: on your array or cache, **never** inside the docker image or a docker-managed volume. The store refuses to start on the container's root device and below `MAIL_STORE_MIN_FREE_GB` (default 5) |
| `MAIL_STORE_KEY_FILE` | host file (one line of base64, at least 32 bytes, mode 0600) that protects bodies, attachments, subjects, addresses and snippets. **Part of your backup set**; without it the store will not start. Same pattern as `FINANCE_RAW_KEY_FILE` |
| `GMAIL_WRITE_FEATURES` | already exists (SPEC §824.9): release `gmail_modify` / `gmail_send` only if you want ERI Mail to organise or reply in Gmail; each person must also tick the permission and switch on `write_enabled` for the mailbox |
| `MAIL_SYNC_MAX_JOBS` | backfill jobs at once (default 2) |

Limits to know before you enable it: the search index keeps the searchable words **unencrypted** (use disk encryption on the store directory if that matters); Gmail through the API needs **your own**
Google OAuth client (see [google-gmail.md](google-gmail.md)); Gmail through IMAP has a daily download cap, so use the API for a large mailbox; a work or shared mailbox stays `live` and out of the
assistant's reach until the person records consent.

Rollback: unset `MAIL_CLIENT_ENABLED`. The store directory is left as it is; delete it (or use «Delete everything stored») to remove the copy.
