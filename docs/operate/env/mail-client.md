[Index](README.md)

# ERI Mail: the core switches

The switches of the ERI Mail client (the «Posta» tab, `docs/operate/mail-client.md`) that decide whether it exists, whether it may write, and which optional parts are on. They are read by `brain-assist` (and by the mail worker, which is the same image). **Every one of them is off by default**; the defaults below are the ones in the code. The storage, Gmail and Microsoft settings of ERI Mail are described in [the operator guide](../mail-client.md) and [Microsoft](../microsoft-mail.md), the assistant's in [tuning](assist-tuning.md).

Boolean switches accept `1`, `true`, `yes`, `on`, case-insensitive; anything else, or unset, is off. A change needs a restart of the container.

## The client and its writes

| Variable | Default | What it does |
|---|---|---|
| `MAIL_CLIENT_ENABLED` | off | Turns the client on: the Mail tab and every `/v1/mail/*` route of the client. Off: every route answers `404 mail.disabled` and nothing is read, stored or started. |
| `MAIL_CLIENT_WRITES` | off | Operator switch for organising mail at the provider (read, archive, star, trash, move, labels, bulk actions). A person must also switch on `write_enabled` for the mailbox and the provider must have granted the permission; all three, or nothing is written. No permanent delete exists. |
| `ERI_MAIL_SEND` | unset | The send kill switch, read again at every call. `live` sends, `dry_run` runs everything but the provider call (the card ends `sent` with the result `dry_run`), `off` stops every send, scheduled send and Gmail draft sync at once. Any other value counts as `off`. Unset: IMAP/SMTP mailboxes send as the e-mail card always did, a Gmail-API or Microsoft mailbox does **not** send. |
| `MAIL_WORKER` | `inline` | `external` makes the chat process stop running backfills and syncs itself, for a separate `mail-worker` container that does it. |
| `MAIL_SYNC_MAX_JOBS` | `2` | Most mailbox syncs that run at the same time (1 to 8). |

## Optional parts

| Variable | Default | What it does |
|---|---|---|
| `MAIL_IMPORT_ENABLED` | off | «Mail from a file»: import an mbox, a folder of `.eml` files or a Takeout zip into a mailbox of its own. Needs the store (`MAIL_STORE_DIR`). |
| `MAIL_IMPORT_MAX_GB` | `30` | Largest file one upload may bring, in GB (1 to 2000). The file is read as a stream with bounded memory whatever its size. |
| `MAIL_IMPORT_TTL_H` | `48` | Hours an uploaded file waits for its import before it is removed (1 to 720). |
| `MAIL_IMPORT_MAX_JOBS` | `2` | Imports that may run at once (1 to 8). |
| `MAIL_CONTACTS_ENABLED` | off | The sender card (what the Brain knows of the sender) and recipient suggestions. Read only. |
| `MAIL_INVITES_ENABLED` | off | Shows the calendar invitation inside a message. Read only. |
| `MAIL_INVITE_ANSWERS_ENABLED` | off | Lets a person answer an invitation (accept, decline, maybe) as a draft card they then send. Only has an effect together with `MAIL_INVITES_ENABLED`. When the organiser is not who sent the message the answer is refused until the person confirms. |
| `MAIL_EVENTS_ENABLED` | off | `GET /v1/mail/events`: the server-sent event stream that tells the page a mailbox changed. |
| `MAIL_WATCH_ENABLED` | off | Keeps every synced Inbox current: IMAP IDLE where the server offers it, polling otherwise. |
| `MAIL_WATCH_POLL_S` | `120` | Seconds between polls of a mailbox without IDLE (30 to 3600). |
| `MAIL_WATCH_GMAIL_S` | `45` | Seconds between history polls of a Gmail mailbox (30 to 3600). |
| `MAIL_JMAP_ENABLED` | off | A connector mailbox whose row says `protocol: jmap` and has a `jmap_url` is read and organised (flags, moves, labels) through JMAP instead of IMAP. The server host is checked like an IMAP host at every session. |
| `MAIL_FILTER_ENABLED` | off | The mail filter (`docs/brain-assist/mail-filter.md`): labels every new message, counts what it WOULD sort or silence (shadow), serves `/v1/mail/filter/*`. Changes nothing until a person flips `live_notify` or `live_sort` for a mailbox. |
| `MAIL_FILTER_SORT` | off | The operator's release of the filter's sort (the one write: a move into a folder the person named, never a delete). Also needs `MAIL_CLIENT_WRITES`, the mailbox's own switch, `mode: sort` and `live_sort`. |
| `MAIL_FILTER_WAIT_S` | `6` | Seconds a push waits for the local model's verdict on a leftover before the mailbox's `on_unknown` applies (0 to 30). |
| `MAIL_FILTER_MIN_CONF` | `0.7` | Confidence under which a verdict is never acted on (never sorted). |
| `MAIL_FILTER_SPAM_SCORE` | `8.0` | The mail server's own spam score from which a message counts as spam (its yes/no flag always counts). |
| `MAIL_FILTER_OBSERVE_AGE_H` | `72` | Mail older than this many hours is not observed by the filter. |
| `MAIL_FILTER_DB` | `/data/mail_filter.sqlite` | The filter's SQLite file: hashes, labels and counts only, never mail text. |

## The agents' mailboxes page

The page «Agent mailboxes» of the web client (the assistant's own address, the project agents, the mail profiles) needs **no switch**: it reads
`GET /v1/mail/agents` and its timeline, which answer for every install and say 404 `mail.no_agents` when the person has no agent mailbox to see
(the page then shows an empty state). Only the suggestions for the person's own mailboxes sit behind a switch.

| Variable | Default | What it does |
|---|---|---|
| `MAIL_AI_AGENTS_PAGE` | off | `1` adds, below the agents' mailboxes, the suggestions page for the person's own mailboxes: triage proposals, senders worth screening and the ids-only trail of what the person decided. Without it that block shows one line saying it is off; the agents' mailboxes, their timeline and the approval queue are unaffected. |
| `MAIL_AI_EXPLAIN` | off | `1` adds the «Explain» panel (why a message got its label, why a screening rule is proposed). Local models only. |

## Where a mailbox may connect

| Variable | Default | What it does |
|---|---|---|
| `MAIL_ALLOW_PRIVATE_CIDRS` | empty | Comma-separated networks (for example your LAN) that a mailbox host may resolve to. Without it a host must resolve only to public addresses; loopback, link-local, multicast and cloud-metadata addresses are refused even when listed. The same rule applies when a mailbox is saved, on the «Test» button and every time it connects. |
| `MAIL_EXTRA_IMAP_PORTS` / `MAIL_EXTRA_SMTP_PORTS` | empty | Extra ports, besides 993/143 and 465/587, that the connection test accepts. |
| `MAIL_UPLOAD_DIR` | next to the card store | Folder for the files a person attaches to a draft from their device (one sub-folder per card, removed when the card is sent, discarded or expires). Must be on a persistent, private volume. |

## The Rust core (`eri-mail`, compose profile `mail-core`)

Read by the `eri-mail` container (`rust/bins/eri-mail`, [design](../../dev/eri-mail.md)). Off by default; nothing calls it yet.

| Variable | Default | What it does |
|---|---|---|
| `ERI_MAIL_ENABLED` | `0` | Off: the container serves only `/health` and `404 mail.disabled` and reads no store, key or secret. On: every `/v1/mail` request needs a signed actor. |
| `ERI_MAIL_ACTOR_SECRET` (or `_FILE`) | empty | The secret the Brain signs the actor with, at least 32 bytes. Required when enabled: with none, the service refuses to start. |
| `ERI_MAIL_LISTEN` | `127.0.0.1:8799` | Listen address (the compose block sets `0.0.0.0:8799`, no published port). |
| `ERI_MAIL_STORE_DIR` | none | The mail store directory, the same one brain-assist writes. |
| `ERI_MAIL_KEY_FILE` | none | The store key file (mode 0600 for the container user). |
| `ERI_MAIL_MAILBOXES_FILE` | none | `mailboxes.json`: person to mailbox chips. |
| `ERI_MAIL_PIN_WRITES` | `0` | Allows the one write of the read side, the sender pin. |
| `ERI_MAIL_STORE_HOST_DIR` / `ERI_MAIL_KEY_HOST_FILE` / `ERI_MAIL_MAILBOXES_HOST_FILE` | `./mail/...` | Compose only: the host paths mounted on the three variables above. |
| `SB_MAIL_CORE_MEM_LIMIT` | `256m` | Compose only: memory limit of the container. |
