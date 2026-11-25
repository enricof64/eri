## 500. ERI Code on iOS: the live activity, the budget and cost, the plan documents, server access and «Revoke internet» (2026-11-25, branch `feat/ios-code-live`)

### Problem

SPEC 466 left ERI Code on iOS without what Android shows around a running session: the line that says what the agent is doing (SPEC §90), the budget and cost (P3), the OpenSpec documents of a plan, the card of a server-access request (SPEC §27.9), the access the session has and «Revoke internet» (SPEC §138.2).

### What was already shared

The stream's `activity`, `usage`, `budget`, `context` and `workspace` events are folded by the shared `CodeReducer` into `CodeLive`; `CodeActivity`, `ActivityFmt`, `CodeBudgetView`, `CodeFormat` and `CodeApi` (`plan`, `net-access`) are in `commonMain`. Only the composables and the controller's calls were Android's. Android's `CodeViewModel`, its screens and its tests are untouched.

### Decision

- **Activity line** (`CodeActivityBar`, above the composer, only while the agent works): the orb (thinking / speaking / listening / error by phase), the phase in words («Reading the prompt», «Running bash»…), the time in the phase (it ticks on the phone: no traffic), its numbers (`64 tok/s · 380 tok`, prefill progress, queue position), the newest reasoning headlines (SPEC §195). A tap opens the details: the model and the last call, the session totals, who is ahead in the GPU queue, the error, the command. Same phases and words as Android (`strings_code_activity.xml`, en + it, in `code_live_strings.xml`).
- **Under the header** (`CodeSessionInfo`): the access line («access: sandbox», «full», «+ server», «internet allowed / on approval»), «Revoke internet» while internet is allowed for the session (`POST …/net-access` `enable: false`; no approval, it only takes power away; the session is read again), the budget bar (`LLM 12/60 · 3:10 / 20:00 · 45k tokens`, amber from 85%), the cost on API models (`Cost ≈ 0,42 $ (estimate)`; the decimal comma is a string resource, no platform locale API), the project context and the archived-workspace note.
- **Plan documents** (read only): under the tasks of the plan card, the change's proposal (open), design, tasks and specs as folded Markdown sections (`GET …/plan`, 404 `code.plan_none` = nothing yet, not an error). They are read when the card shows and again on a `plan` event, once asked for.
- **Server access**: the session's `approvals.host_access` shows its approval card (title «Turn on server access?» and the help, unlocked with Face ID / passcode like every Code approval); a denied or decided request leaves no card; access already `on` / `always` shows none. Like Android there is no «request» or «revoke» button for server access: it is asked by the agent and answered on the phone.
- `CodeBackend` gains `plan` (default: no documents) and `revokeNet` (default: unsupported).

### Not on iOS

- **Code maps** («Maps» of a work project, SPEC §181, §185): on Android they live in the work-project screen, not in an ERI Code session, and are built on an `androidMain` network layer and a locked WebView. iOS has no work-project screen; they are not ported.
- The terminal pane (the command output of a session) and the slim one-line fold of the live bars (SPEC §148): the activity bar is always the full line.
- The auto-mode usage line (SPEC §25 caps) and the «+1 h» extension.

### Tests

`CodeLiveTest` (commonTest): documents read only when asked, no plan is not an error, a `plan` event reads them again only once asked, «Revoke internet» calls the server and refreshes the session, a server-access card (shown, deny clears it, access already on shows none), the activity event reaches the page and `idle` clears it, the orb per phase, the live budget wins over the session's.

### Not verified

Compiled by CI only; nothing was run on a device or simulator, so the look of the bars (orb, spacing, dark mode) is unseen.
