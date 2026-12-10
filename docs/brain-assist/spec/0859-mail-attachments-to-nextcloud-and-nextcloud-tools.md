## 859. Mail attachments to Nextcloud, and Nextcloud tools (2026-12-10, branch `feat/mail-attachments-nextcloud-tools`)

ERI's mail agent can find many messages, save their attachments to the person's own Nextcloud after the attachment gate has scanned every
file, and ERI itself can browse and change that Nextcloud. Every write is a two-step action: a dry run first, the change only after the person's yes.

### 859.1 Contract

- **`mail_search`** returns up to 100 messages (`limit`, default 25; was 10 default and 25 maximum) and takes `page` (himalaya `--page`; a Gmail
  mailbox connected through «Connect Google» is read up to the page and sliced). From 26 rows on, each row is compact (ISO day, sender's name,
  subject cut at 52 characters). The answer stays under 12,000 characters (`max_chars`); rows that do not fit are counted («N more matched but do
  not fit»), never half-printed, and the answer says when more may exist. `mail_read` and `mail_show` name up to 50 attachments of a message (was 10) and say how many more.
- **`mail_save_attachments`** (`account`, `nextcloud_folder`; `id` / `ids` / `query`+`since`+`folder`+`page`; optional `name` filter; `confirm_id`).
  1. *Dry run.* The first call picks up to 40 messages with attachments, downloads their attachments only to learn names and sizes, and returns a
     table `date | sender | file | size | new / already there`, wrapped as untrusted data, plus the confirmation draft (the usual `confirm` card). Nothing
     is written, nothing is scanned, the draft holds message ids and file names, never bytes. Without `ATTACH_GATE_URL`/token it answers that nothing can be saved and
     creates no draft.
  2. *Run.* Only a call with `confirm_id` in a LATER turn whose user text is a yes (`files._take_draft`: bound to person, token and session, 10 minutes,
     single use). Each file is downloaded again and passes `attachment_gate.scan` (quarantine, antivirus, sandbox), whoever sent it and the owner's own
     mail included; only a verdict `delivered`/`clean` that really scanned is uploaded. Infected, rejected, unscanned or unreadable files are listed
     in the answer and never saved. The folder is created after the yes if it is missing.
  3. *Idempotent, never overwriting.* A file whose name (or a «name (n).ext» variant) and size are already in the folder is skipped, so a repeated
     call, or the same search after a timeout, adds nothing; a name taken by a different file becomes «name (2).ext» (`If-None-Match: *`). A file the scan
     blocked stays «new» in the next dry run (it was never saved). The run stops after 420 s and says what is left.
  4. *Who.* Only the caller's own mailboxes (`mailboxes.for_ctx`: a second person never reaches the first one's, a named account that is not theirs is
     «not configured»), their own Nextcloud account (or the operator's fallback folder), person profiles in a private conversation (`files.allowed`: not the
     secretary, not a couple group, not a `family` token). A Gmail mailbox through «Connect Google» works too since SPEC §860 (attachments over the Gmail API).
- **Nextcloud tools** (`tools/nextcloud.py`, built on `docstores` and `project_folders`, nothing duplicated): `nextcloud_list(path, limit)` and
  `nextcloud_read(path, offset)` are free (read text files, PDFs with a text layer, DOCX, or the text ERI already indexed from a scan; names and text come back as
  untrusted data). `nextcloud_mkdir(path)`, `nextcloud_write_text(path, content, overwrite)` (text/markdown files only, in an existing folder, 200 KB; refuses an
  existing name unless `overwrite=true` AND the draft is confirmed; Nextcloud keeps the old version), `nextcloud_move(path, to)` (never replaces; into a folder
  keeps the name) and `nextcloud_delete(path)` (Nextcloud's trash bin keeps it) are two-step like `nextcloud_upload`, and are in `ephemeral.CONFIRMED_WRITES`.
  `nextcloud_read` refuses a file or a folder above it that carries the `nobrain` system tag, as the ingest does.
- **Registration.** `CANONICAL` (tail), packs `mail` and `filing`, the `eri-posta` preset (`mail_save_attachments`, `nextcloud_list`, `nextcloud_mkdir`),
  `architect.DENY_DEFAULT` (a generated agent cannot take the writes), `undo_log`, `egress.PRIVATE_READ_TOOLS`, eval `READ_ONLY` (the two reads).
- **Not done, on purpose:** a share link (nothing in ERI creates one); background-task use (`BG_TOOLS` stays mail-read only); trusted-sender fast path (every file takes the full gate); fetching more than 40 messages in one call (use `page`).

### 859.2 Tests and what is verified

`brain-assist/tests/test_mail_attach_nextcloud.py` (fake himalaya, fake gate scanner, in-memory WebDAV; invented names): dry run writes and scans nothing, same-turn
and non-yes refused, scan result per file (infected and «clean without a scan» not saved), gate off, idempotent repeat and no third copy, folder created only after the yes, name filter,
second person and shared profiles refused, list/read, `nobrain`, mkdir/write/move/delete two-step and no-overwrite, registrations. `tests/test_mail.py`: 100 rows within budget, `--page`.
**Not verified:** a run against a real mailbox, the real gate and a real Nextcloud (the himalaya `attachment download` output on a large mailbox, the gate's
time per file, WebDAV `MOVE` against a real server), a phone Yes/No card for the new tools.

### 859.x File names round-trip exactly (2026-12-10)

The names `nextcloud_list`, `nextcloud_read` and the «Saved:» line of `mail_save_attachments` show are names the model passes back in a `path`, so they are shown as stored: apostrophes (`'`, `’`), quotes, parentheses and accents are kept (`attachment_gate.name_label`; the tool results are inside `wrap_untrusted` blocks, and the `«name»` header line has no quote role). Still removed: control, format (bidi), private/unassigned characters, line separators, `<`, `>` and backticks. The gate's own `_label` (sender and header labels, attacker-controlled) is unchanged and keeps stripping quotes. Before, «L'Essentiel» was listed as «LEssentiel» and the copy-back failed with «file does not exist». The path the model sends is normalised to NFC, and `nextcloud_read` falls back to the entry whose name matches ignoring case, accents (NFD/NFC) and apostrophe style; `docstores._fold` treats `’` as `'`.
