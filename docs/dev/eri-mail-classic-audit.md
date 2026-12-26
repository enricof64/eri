# ERI Mail: what the classic Posta still does that the new client does not

The classic Posta page (`eri-brain-dashboard/js/mail/page.js` and the `*-ui.js` screens beside it) is the first, read-only web client.
The new client (`eri-brain-dashboard/js/mail-app/`, served as `mail.html`) replaces it. Before the classic page and its «Classic Posta»
entries can be closed, every screen it has must exist in the new client. This page is that audit, read from the code of both. It is
**not** a plan to delete anything: the classic code stays behind its entry until this table is empty and a release has passed.

State of the audit: **not empty** (one row left, below). The classic page therefore stays reachable. Re-run the comparison (list the classic screens, grep the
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
| The note under a thread cut at 40 messages | `page.js` | `reading.js` | covered |
| The audience badge of a mailbox (who may read it, plus the agents) | `page.js` `badgeRow` | `settings.js` account card | covered |
| Why a mailbox is read live (`mode_note`) and the live-mode note | `page.js` | `settings.js` account card | covered |
| Unread count of an agent mailbox | not in classic | `GET /v1/mail/mailboxes` carries an additive `unread` for agent mailboxes (a peek, nothing marked read; absent when the provider does not answer); shown on the agents page | covered |
| Open an agent mailbox in the reading UI | not in classic | `agent-boxes.js` opens the mailbox read only | new (separate PR) |

## What the classic page does that the new client does not

| # | Classic behaviour | Where in the classic code | Why it matters | Size of the fix |
|---|---|---|---|---|
| 4 | The list refreshes by itself every 60 seconds | `page.js` `POLL_MS` | The new client refreshes on actions and navigation only. A visible Sync button and an events stream are being added in the sync-button pull request; when it merges this row closes. | in progress elsewhere |

## Rule for the final step

Closing the classic Posta means: remove the «Classic Posta» entry from the new client's sidebar and the classic section from the Brain menu,
keeping the code behind a flag for one release, and deleting the files in the release after. It happens only when this second table has no
row left. Row 4 depends on the sync-button pull request.
