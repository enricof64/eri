# ERI Mail: what the classic Posta still does that the new client does not

The classic Posta page (`eri-brain-dashboard/js/mail/page.js` and the `*-ui.js` screens beside it) is the first, read-only web client.
The new client (`eri-brain-dashboard/js/mail-app/`, served as `mail.html`) replaces it. Before the classic page and its «Classic Posta»
entries can be closed, every screen it has must exist in the new client. This page is that audit, read from the code of both. It is
**not** a plan to delete anything: the classic code stays behind its entry until this table is empty and a release has passed.

State of the audit: **not empty**. The classic page therefore stays reachable. Re-run the comparison (list the classic screens, grep the
new client for the same string or behaviour) before every change to this table; do not trim a row to make it empty.

## Screen by screen

| Classic screen or behaviour | Where | New client | Status |
|---|---|---|---|
| Mailboxes list, unified inbox, smart views | `page.js` | `app.js`, `list.js`, `nav` | covered |
| Thread view, formatted mail in a sandboxed frame, «show quoted» / «show original» | `page.js` | `reading.js` | covered |
| Attachments, with the confirmation before a risky file type | `page.js` | `reading.js` | covered |
| Links show their real host | `page.js` | `links.js`, `reading.js` | covered |
| Search | `page.js` | `search.js`, `query.js` | covered |
| Organise (archive, trash, star, read, labels, undo) | `organise-ui.js` | `app.js` `act()`, bulk bar | covered |
| Copy modes (live, index, full) and backfill progress | `copy-ui.js` | `settings.js` (account cards), `health.js` | covered |
| Rules: list, editor, preview, enable | `rules-ui.js` | `settings.js` Rules | covered |
| Keyboard shortcuts and the help sheet | `shortcuts.js` | `keys.js` | covered |
| Agents' mailboxes: the list with kind, mode, counts | `agents-ui.js` | `agent-boxes.js` | covered (needs no switch since PR #470) |
| Agents' timeline, filters, one entry with the mail as text | `agents-ui.js` | `agent-boxes.js` | covered (PR #470) |
| Approve or reject a waiting agent reply | `agents-ui.js` | `agent-boxes.js`, with a second confirmation on approve | covered (PR #470) |
| Sync status line («syncing», «synced», the error code) | `page.js` `renderHead` | `health.js` | covered |
| Open an agent mailbox in the reading UI | not in classic | `agent-boxes.js` opens the mailbox read only | new (separate PR) |

## What the classic page does that the new client does not

| # | Classic behaviour | Where in the classic code | Why it matters | Size of the fix |
|---|---|---|---|---|
| 1 | A note under a thread that was cut at 40 messages (`truncated` in the thread answer) | `page.js` `tab.posta.thread_truncated` | Without it a long thread looks complete when it is not. | small: one line in `reading.js` |
| 2 | The audience badge of a mailbox: who may read it (chat, agents, cloud AI) and how many agents | `page.js` `badgeRow` (`tab.posta.aud*`) | It is the one place the person sees which agents can read a mailbox. The new client receives `audience` in the account and never shows it. | small: a badge in the account card (`settings.js`) |
| 3 | The mailbox's `mode_note` (why a mailbox is not in the mode that was asked for) and the live-mode note («read live from the provider, nothing is copied») | `page.js` side column, list footer | The new client receives `mode_note` and `live_note` in the account and does not display them. | small |
| 4 | The list refreshes by itself every 60 seconds | `page.js` `POLL_MS` | The new client refreshes on actions and navigation only. A visible Sync button and an events stream are being added separately (see the open pull request for the sync button); once they land this row can be closed. | in progress elsewhere |
| 5 | Unread count of an AGENT mailbox | `agents-ui.js` does not show one either | `GET /v1/mail/mailboxes` does not send `unread`, so the new page shows the count only when the server provides it. Opening the mailbox shows the unread flags per message. | needs a server field |

## Rule for the final step

Closing the classic Posta means: remove the «Classic Posta» entry from the new client's sidebar and the classic section from the Brain menu,
keeping the code behind a flag for one release, and deleting the files in the release after. It happens only when this second table has no
row left. Rows 1 to 3 are each a few lines; row 4 depends on another pull request; row 5 needs a server change.
