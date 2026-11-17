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

### 297.2 Tests and what is verified

`CodeControllerTest` (list order, Work marker, forbidden / not configured, offline keeps the old rows, open / close).
iOS simulator screenshots of the list and the summary (en, it, light, dark). Not verified: a real server's list.
