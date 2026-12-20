# UI parity: web chat vs the apps (chat and agent screens)

This page lists the main feature gaps between the web chat (`eri-brain-dashboard/js/chat/`) and the
mobile chat (`apps/brain-android/core/chatui`). The iOS chat reuses the same Compose UI through
`app-ios-chat` (`ComposeUIViewController { ChatApp(env) }`), so everything here applies to Android
and iOS alike unless a row says otherwise.

The list is from 2026-12-19 and reflects the web **after** the "consulting an agent" fix on branch
`fix/chat-agent-files-ui`. It changes no app code: it is a to-do list with priorities. The Android
rule still applies: change as little as possible, and declare UI improvements in the PR.

App paths below are relative to `apps/brain-android/core/chatui/src/commonMain/kotlin/io/github/enricof64/eri/`.

## The duck

QuERI, the 25×25 pixel duck (`js/chat/queri.js`, `chat/ui/QueriMascot.kt`), is the ERI Code mascot.

Where each side draws it:
- **Both:** the Code session banner and the CLI rows.
- **App only:** the list of CLI machines.

Neither side uses the duck in the chat or the agent screens. An empty chat shows the orb on both
sides, and the empty Code home shows the code icon on both.

So "the app shows the duck" really means this: on the Code home and in the chat/agent screens,
the web shows more around the same elements. The rows below list exactly what.

## P1: what the person notices every day

| # | Feature | Web | App | Impact |
|---|---|---|---|---|
| 1 | **Consult card visible while an agent works** | `page/messages.js` `timelineHtml`: one card per consulted agent, outside the folded "N steps" | `chat/ui/StepTimelineView.kt` `TurnTimelineBlock`: the card is reachable only inside the collapsed `StepsPill`; `conversation/TurnTimeline.kt` has no consult field | On the phone you cannot see that ERI is asking an agent unless you open the pill |
| 2 | **Now-line names the agent and what it is doing** ("Asking ERI X… · read file · plan.md") | `steps.js` `nowLine` kind `consult` | `conversation/StepTimeline.kt:77` `Kind { STATUS, TOOL, THINK, WRITE, WAIT }` has no consult kind: it shows the generic "Asking an agent…" | Who is working, and on what, is invisible |
| 3 | **What ERI asked the agent, and why it failed** | `consult-card.js` `consultModel.question` / `.error`; card and panel | `ConsultCardModel` keeps only the waiting question; FAILED shows a bare "Failed"; the panel shows only reasoning and calls | A failed consult cannot be understood from the phone |
| 4 | **Stop on a running consult** | `consult-card.js` `data-consult-stop` (same action as the composer's stop) | absent in `chat/ui/ConsultCard.kt` | Only the composer's stop |
| 5 | **Calls and failed calls on the card** ("3 calls · 1 failed"), current call in words | `consultCardHtml`, `currentHint` | absent; the status shows the raw "name args" | How far the specialist got is hidden |
| 6 | **Time and sender on each message** in shared/work chats | `messageHtml` (`<time>`, `senderName`) | `chat/ui/MessageItem.kt`: neither | You cannot see who wrote what, or when, in a shared chat |
| 7 | **Share-link confirmation card** (per-file ticks, preview) | `share-card.js`, `share-card-ui.js` | absent | The phone falls back to text and you cannot untick files |

Rows 1-5 have the same data on both sides (the turn's steps). Porting them means extending
`ConsultCardModel`/`ConsultCard` and `TurnTimeline` with a `consults` list. Adding a `CONSULT`
kind to `StepTimeline.nowLine` mirrors the web's `consultNow` in `steps.js`. These are pure
functions, and `ConsultCardModelTest` already exists.

## P2: agent screens (Studio)

| # | Feature | Web | App |
|---|---|---|---|
| 8 | Test chat with an unsaved agent | `studio-ui.js` `testHtml`/`testSend` | absent: you must save first |
| 9 | Per-tool Allow / Ask / Deny | `studio-toolmodes.js` | absent; `ToolPicker` only selects tools |
| 10 | Per-agent autonomy and budget | `agents.js` `autonomyBody` | absent from the editor (only a global default in `SafetyScreen.kt`) |
| 11 | Limits and alarm clock | `studio-alarm.js` | `chat/ui/AgentHomeScreen.kt` is read-only ("edited on the web") |
| 12 | Triggers and webhooks | `studio-triggers.js` | absent |
| 13 | Agent notes | `studio-notes.js` | absent |
| 14 | ERI Architect (build an agent by chatting) | `studio-architect.js` | absent |
| 15 | Hub catalogue and updates, agent backups and trash, instructions language switch | `hub-ui.js`, `studio-ui.js` | absent from the UI (the hub API exists in `core/network/.../AgentsApi.kt`) |

The rest of the agent screens are at parity:
- gallery: search, recent, all, hidden, menu, resume;
- editor basics: name, look, model, instructions, templates, knowledge, starters, visibility, versions;
- share and export.

## P3: smaller gaps

| # | Feature | Web | App |
|---|---|---|---|
| 16 | Live "steps so far · <agent or tool>" on the pill | `timelineHtml` | the pill shows only the count |
| 17 | Loop warning variants (same page, read errors) | `stepsHtml` | only the generic loop line |
| 18 | ERI's browser: live view and takeover | `browser-ui.js`, `browser.js` | only the approval picture |
| 19 | Empty chat of an agent (its avatar) or of a project (its files) | `emptyConversationHtml` | always the orb plus the project name |
| 20 | Code home cards: mode/plan/work chips, "parked" note, error line | `code-ui-home.js` | `CodeScreens.kt` `SessionRow`: paid badge, status, meta |
| 21 | Code maintenance panel | `code-ui-home`/`code-ui-events` | absent |
| 22 | Project-secret card (`request_project_secret`) | `code-secret-ui.js` | absent: a session waiting for a secret cannot be unblocked from the phone |
| 23 | Small app bug: the Code banner mode line reads "Classic · " | n/a | `chat/ui/CodeScreens.kt:937` passes `permission = ""` and `QueriBanner` joins `"$workflow · $permission"` |

## What the app has and the web lacks

These are candidates for the web, not gaps in the app:

- **Message actions:**
  - read aloud on answers (with Stop on iOS);
  - a native Share action (`MessageItem.kt`).
- **Composer:**
  - camera and photo-library attach;
  - a second opinion with a custom question (`Composer.kt`, `ConversationViewModel.askSecondOpinion`).
- **Offline and on-device:**
  - offline queue;
  - on-device model;
  - temporary chat as a user-facing mode (`chatui/offline`, `conversation/TemporaryMode.kt`).
- **App-only screens:**
  - Crews (`CrewsScreen.kt`);
  - the agent home page;
  - the CLI "Machines" page with Disconnect (`CodeCliUi.kt`).
- **Expandable "Tools used":** with source, result count, time and error (the web shows a one-line chip).

## Already at parity

These need no action:
- approvals, including batch select, countdown and outcome checks;
- progress lists;
- the board card;
- ask cards;
- sources with PDF page and quote;
- artifacts with versions;
- OpenUI cards;
- the context ring and condense;
- the folder bar;
- dictation, voice mode and stop;
- the model picker with effort;
- branches;
- edit and regenerate.
