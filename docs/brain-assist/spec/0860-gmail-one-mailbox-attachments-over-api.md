## 860. Gmail: one mailbox, attachments over the Gmail API (2026-12-10, branch `feat/gmail-unify-drive-connect`)

A Gmail connected through «Connect Google» now behaves like any other mailbox for `mail_search`, `mail_read` and
`mail_save_attachments` (it could not download attachments, SPEC §859), and the same address linked two ways is ONE mailbox.

### 860.1 Contract

- **Two supported ways to connect a mailbox.** (1) **Connect Google** (OAuth, SPEC §824): the preferred way for Gmail, no app password.
  (2) **App password over IMAP/SMTP** (Settings > Connections > Mail, the `email` connector; for any other provider, and for Gmail only
  when someone wants to *send* from it). The installation's own himalaya config (`MAIL_HIMALAYA_CONFIG`, `MAIL_ACCOUNTS_ENABLED`) is
  the operator's legacy way for the owner's mailboxes and for the assistant's own mailbox; it is not offered to anyone in the UI.
- **One address, one mailbox** (`mailboxes.merge_same_address`, `address_key`). A Google mailbox and an IMAP account (connector or
  legacy himalaya) with the same address, compared lower case and, for gmail.com/googlemail.com, without dots and `+tag`, are listed
  ONCE, as the Google one. The IMAP account becomes its `twin` (`himalaya.Account.twin`): it carries the *default sender* flag over and
  is the account that sends. `mail_accounts` shows one line; `mail_send` on the Google mailbox prepares the e-mail card from the twin
  (reading `reply_to_id` through the Gmail API, because a Gmail id is not an IMAP uid); without a twin it is still refused as read only.
  `mailboxes.for_user(user, twins=True)` is the view of the jobs that poll or send through himalaya (proactive mail poll, the
  `mail_since` schedule check, the e-mail card's send, the proactive reply): they still see the IMAP account, and still skip the
  Google one. The assistant's own auto-reply mailbox is never merged away. The twin's name and label (for example `gmail`) still
  select the merged mailbox in `account` arguments and in `mail_triage`'s `mailbox`, so schedules and presets written before the merge keep working.
- **Attachments over the API.** `GmailReadClient.attachment(message id, attachment id)` is one more GET path
  (`users.messages.attachments.get`; the `gmail.readonly` scope the connection already holds covers it; no new scope, nothing to re-consent).
  `GmailApiBackend.attachments(id)` reads the part tree once (`format=full`) and downloads each part with a file name: inline parts
  need no call, the 15 MB cap (`MAIL_ATTACH_MAX_BYTES`) and the 50-files cap are applied from the part size BEFORE the download,
  repeated names become «name (2).ext». It returns the same `({name: bytes}, [skipped])` as himalaya, so `mail_save_attachments`
  keeps one code path: dry run, the person's yes in a later turn, every file through the attachment gate, idempotent, never overwriting.
  A search on a Gmail mailbox adds `has:attachment` (Gmail filters) instead of the `multipart/mixed` guess. Ids of messages are the
  Gmail ids that `mail_search` prints. The client still refuses every write path and any action word where an id belongs.
- **UI** (Settings > Connections > Mail): an app-password row whose address is also linked through Google says that ERI shows it once,
  reads it through Google and uses the password only to send; picking Gmail in the app-password list while Google is on says Google is
  the preferred way. Nothing was removed: the app-password route for Gmail stays.
- **Settings search** (same PR): every settings card has translated `keywords` (`settings2.card.<id>.keywords`), so «Gmail», «Google»,
  «Nextcloud» or «posta» find the card they live in; matching ignores accents and case and every word of the query must match.

### 860.2 Not done, on purpose

Writes to Gmail (labels, archive, send over the API) stay off (SPEC §824). Two Google accounts with the same address are not merged; if two IMAP accounts share the Google address, only the first becomes the twin and the other stays listed.
A person with the Google mailbox and an IMAP *non*-Gmail address is untouched. Native Android/iOS settings screens do not render this
card: they open the web settings, so nothing changed there.

### 860.3 Tests and what is verified

`brain-assist/tests/test_gmail_api.py` (fake Gmail with an attachments endpoint: names, bytes, inline parts, duplicate names, size and
count limits without a download, id validation before the network, vanished attachment; write paths still refused; address key; one
mailbox for Google + IMAP and the default flag; the assistant's mailbox kept; send through the twin), `test_mail_attach_gmail.py`
(dry run over the API writes nothing, the confirmed run scans every file and saves only clean ones, idempotent repeat, same-turn
confirmation refused, second person refused, gate off), `mem0-dashboard/tests/mail-connect.test.mjs` and `settings-pages.test.mjs`.
**Not verified:** a real Gmail mailbox (the real `attachments.get` payload, a very large attachment, the quota of many downloads in
one run), a real Nextcloud, the web card in a browser.
