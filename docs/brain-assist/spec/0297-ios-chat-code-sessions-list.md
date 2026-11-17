## 297. ERI Chat on iOS: ERI Code sessions (2026-11-17, branches `feat/ios-chat4-code-N`)

ERI Code in ERI Chat on iOS, in common Kotlin (`core/chatui`, package `chatui.code`), plugged into the side panel
(§292) as the area with id `code` and into `ChatController.codeHook`. Android keeps its own `CodeViewModel`
(`app-chat`); iOS shares its network layer (`CodeApi`, `Code.kt`) and, from the session-view PR on, its pure model
(`CodeReducer`, moved to common with the same package name so nothing changes on Android).

### 297.1 Contract (PR 1: the list)

- `GET /v1/code/sessions?limit=100` (the person's own: the token is per person), newest first. A session of a work space
  (`space_id`) carries the quiet «Work» marker. ONE list, never a personal / work split (§290).
- 403 `code.*` = ERI Code is not enabled for this person; `code.not_configured` = the server has none. Both are
  messages, not errors, as on Android's `CodeAccess`.
- A Code row of the chat list calls `codeHook` with the session id (`HistoryConversation.code.sessionId`, else the
  conversation id); the Code area opens that session. Tapping a session shows a read-only summary (project, branch,
  model, PR, last message); the live view is the next PR.
- `-eriDevCodeSession <id>` (debug build) opens a session at launch; the fixture has `fx-code-1..4` with invented data.

### 297.1b The session view (PR 2)

- Opening a session: `GET /v1/code/sessions/{id}`, then the history `GET …/events?after=0&wait=0`, then the live SSE stream
  `GET …/events?after=<last seq>&view=1`. Reconnect with a back-off (1 s doubling to 15 s) from the last seq; a replayed seq is never applied
  twice (`CodeReducer`). A runner that does not answer in 20 s shows «Retry», never a spinner forever; a 404 goes back to the list.
- `view=1` tells the server this screen shows the session's approvals, so it does NOT push them: the stream is closed when the page leaves the
  screen or the app leaves the front (`attach()` / `detach()`, driven by the host's lifecycle), and re-opened from the last seq.
- A direct session `pending_approval` (waiting for the phone) is polled every 3 s, not streamed, until it runs.
- What it shows: the turns (what was asked, the steps: tools, thoughts, plan tasks, auto-approvals, compaction, loops, shared files; the markdown
  answer with copyable code blocks), the outcome of a stopped / failed run, the changed-files summary, how it ended.
- `CodeModel.kt` (`CodeReducer`, `DiffParser`, approvals, formats) and `CodeActivity.kt` moved from `app-chat` to `core/chatui` commonMain with the
  same package: Android's imports are unchanged. Android keeps `CodeViewModel`; there is no second copy of the rules.

### 297.2 Tests and what is verified

`CodeControllerTest` (list order, Work marker, forbidden / not configured, offline keeps the old rows, open / close).
iOS simulator screenshots of the list and the summary (en, it, light, dark). Not verified: a real server's list.
