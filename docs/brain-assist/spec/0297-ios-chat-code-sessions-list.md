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

### 297.1c Send, stop, approvals (PR 3)

- `POST …/message {text, delivery}`: `prompt` when idle, `follow_up` while the agent works (queued behind the run); Stop (`POST …/abort`) is the round
  button only with an empty field; «Resume» (`POST …/resume`) after a stopped, failed or interrupted run.
- Approvals: each pending key is linked to its phone request (`GET /v1/app/approvals/{id}`; the server links it a moment after the event, so
  up to 12 retries). **Approve** is offered only on a device with an unlock gate and only after Face ID / Touch ID / the passcode
  (`LocalAuthentication`, `NSFaceIDUsageDescription`), the same bar as Android's biometric-or-screen-lock; a device with no passcode cannot approve
  here (it says so). **Deny** needs no unlock. A request already decided or expired cannot be answered. The nonce is used for the one call and is
  never shown, stored or logged. «Approve for this session» only when the server offers `remember`.

### 297.1d Composer: model, branch, attachments (PR 4)

- The model chip and the reasoning chip use `GET /v1/code/models` and `POST …/model {model?, reasoning?}`: only between prompts (idle, nothing in
  flight); a paid (API) model asks the same confirmation as in the chat. `CodeModelChoice` moved to common (same package).
- The branch / direct / new-project label is read-only. The «+» uses the chat's platform pickers (photos, camera, files): each file is uploaded with
  `POST …/files` (`X-File-Name`) into the session workspace and named in the message (`attachments`); a files-only message sends the text `(attachments)`.

### 297.1e Changes and files, read-only (PR 5)

- Tabs Activity / Changes / Files. Changes: `GET …/diff` parsed with the shared `DiffParser`: a card per file (status, path, +/-), the lines with numbers,
  `truncated` said; it reloads on `done` when it was open. Files: `GET …/files?path=` of the session's workspace (`CodeFileSource`, same routes as
  Android's browser), breadcrumb, folders first, `GET …/file?mode=preview` for text, Markdown and images; a locked file, one over the 1 MB cap (413) or a
  binary (415) says why it is not shown. Nothing here writes or downloads. Keep / discard / pull request stay on web and Android.

### 297.1f New session (PR 6)

- «New session» on the Code page: `GET /v1/code/catalog` (an older server falls back to `/v1/code/projects`), ONE list of folders; a project linked to a
  work space (`project_id`) carries the Work marker. A tap starts an EMPTY session (`POST /v1/code/sessions {mode, path, code_mode: classic}`): `worktree`
  on a repository, `direct` in a folder that is not one; the first message written in it is the task (§28.5). In a work space the request carries
  `project_id` and `visibility` (`project` | `private`, a switch «Only me») and a folder that is not a git repository cannot start one.
- Not on iOS yet (Android and the web have them): clone from a forge, new project, refresh from a remote, the planner model, plan / semi-auto / full-auto
  modes, the check command, forks, keep / discard / pull request, the context ring and the terminal pane, `!` host commands, shared-file downloads.

### 297.2 Tests and what is verified

`CodeControllerTest`: list order, Work marker, forbidden / not configured, offline keeps the old rows, open / close, history + stream, detach / attach resumes from the last seq, pending direct session does not stream, 404, retry, send as follow-up, stop, resume, approvals (unlock, no gate, expired, deny without unlock), model change (paid asks first, not while running), attachments, diff, file previews, new session (personal, work, refused).
Verified: the JVM unit tests above (they run the common code), `compileKotlinIosSimulatorArm64` of `:core:chatui` and `:app-ios-chat`, and the Android CI job (unit tests and debug APK; Android keeps its own `CodeViewModel` and only imports the moved model files).

NOT verified: no simulator run and no Xcode link of these screens happened (the shared Mac's build lock was held by another job and its load was very high). So not seen on a screen: the list, the session view, the tabs, the approval card, the new-session page, in any language or theme. Not verified either: `LocalAuthentication` linking (`-framework LocalAuthentication` was added to the Xcode project) and the Face ID prompt; the stream closing when the app goes to the background and reopening; picker uploads (photos, camera, files); a real server's session list, SSE stream, diff and files. The launch seams `-eriDevCodeSession`, `-eriDevCodeTab`, `-eriDevCodeNew` with `-eriDevFixture YES` exist to take those screenshots.

#### Update (SPEC 466)

The Changes tab now has Keep / Discard / PR, the composer a mode chip and the activity a plan review card; see SPEC 466.
