# ERI Chat: iOS vs Android parity (2026-11-16)

Status: **audit, point in time (2026-11-16)**. The iOS ERI Chat has moved on since: the gap list below is superseded by later iOS PRs; re-derive it from the code before relying on it.

Android reference: `apps/brain-android/app-chat` (about 31k lines, Android view-models) and `:core:chatui` (shared, about 2k lines).
iOS: `:app-ios-chat` + `apps/brain-ios/ERIChat` (a 20-line SwiftUI host) + the shared `:core:chatui`.
Effort: S under a day, M a day or two, L more. "Common" = Compose Multiplatform in a shared module, "Swift" = needs a native piece.

What iOS ERI Chat has today: a flat list of chats, the conversation (streaming over the Assist socket, reattach after a lost socket,
Markdown with tables and code, step timeline, retry), a composer with send/stop and the iOS voice hook, offline/error states,
the shared theme and Geist font, and (since PR 1) the shared onboarding.

## Update 2026-11-18: code-verified gap table

The table further down is **historical** (2026-11-16): most of its "none" rows have since shipped. This section was
produced by reading the code on `main` (4f844c1d), not the PR titles. Paths are under `apps/brain-android/`.
Shorthand: **A** = Android (`app-chat/src/main/kotlin/io/github/enricof64/eri/chat/...`), **S** = shared
(`core/chatui/src/commonMain/kotlin/io/github/enricof64/eri/chatui/...` and `.../chat/...`), **I** = iOS-only
(`app-ios-chat/src/...`; the Swift host `apps/brain-ios/ERIChat/ERIChatApp.swift` is 20 lines, so iOS Chat is almost all common Compose).
Effort S (under a day), M (a day or two), L (more). How: *common* = Compose/Kotlin in a shared module, *Swift* = needs a native
iOS piece (can still be written as Kotlin `iosMain` against Apple APIs). Priority is for a non-technical daily user who
replaces ChatGPT and uses an iPhone: P1 = she will miss it within days, P2 = noticeable, P3 = power user or rare.
Important detail: the server calls for almost everything below (`switchBranch`, `exportMarkdown`, `feedback`, `trash`,
`restoreFromTrash`, move-to-project, chat prefs) already live in `core/network` (`HistoryApi.kt`), so the work is UI plus controller wiring.

> Status 2026-11-18 (SPEC §381, `feat/ios-chat-messages`): rows 1 (edit), 2 (branch switcher), 4 (copy/edit on own messages) and 9 (quoted reply) of the
> gap table below are done in common Compose; what is not: paging older messages (a quote of an older message cannot be revealed yet).

### Has it (verified in code)

| Feature | iOS (file) | Android (file) |
|---|---|---|
| Onboarding, QR, sign-in | `I ChatApp.kt` `Pairing` | `MainActivity.kt` |
| Conversation list: search, relative age, preview, pin, rename, archive, delete | `S ChatScreens.kt` `ChatListScreen`, `ConversationRow` | `ui/HistoryPane.kt` |
| List filters All / Chat / Voice / Code | `S ChatListFilter.kt`, `ChatListFilterBar.kt` | `ui/HistoryPane.kt` |
| Streaming, stop, retry, reattach after a lost socket | `S ChatController.kt` (`stop`, `retry`, `resume`, `scheduleReattach`) | `conversation/ConversationViewModel.kt` |
| Markdown, tables, code with Copy | `S ChatScreens.kt` `ChatMarkdown` | `ui/MessageItem.kt` |
| Answer actions: copy, regenerate (last answer), share | `S ChatScreens.kt` `AnswerActions`, `ShareText.ios.kt` | `ui/MessageItem.kt` |
| Sources chips and inline [n] | `S SourcesRow.kt` | `ui/SourcesUi.kt` |
| Step timeline, "Thinking" toggle, progress list, compact outcomes | `S approval/TurnTimelineView.kt`, `ProgressListCard.kt`, `ApprovalOutcomeView.kt` | `ui/StepTimelineView.kt`, `ui/LiveTurnUi.kt` |
| Inline approval card and grouped approval (Approve/Deny, batch) | `S approval/GroupedApprovalCard.kt`, `ChatApprovalRows.kt`; `ChatController.decideApproval/decideGroup` | `ui/InlineApprovalCard.kt`, `ui/GroupedApproval.kt` |
| Email card (draft, sending with Undo, sent) | `S mailcard/*` | `conversation/MailCardsViewModel.kt` + shared `mailcard` |
| Model picker with local/API tags and price per million tokens | `S composer/ComposerControls.kt`, `ModelPriceUi.kt` | `ui/Composer.kt` |
| Reasoning (thinking on/off + level), Deep Search chip | `S composer/ComposerControls.kt` (`ThinkingChip`, `DeepSearchChip`) | `ui/Composer.kt` |
| Context ring, "Condense now", paid-model cost per chat and paid confirmation | `S composer/ComposerControls.kt` `ContextRing`, `ChatController.condense/confirmPaid` | `ui/ChatContextRingUi.kt` |
| Attachments: photos, camera, files, upload, sent chips | `S composer/ComposerAttachUi.kt`; `I IosPickers.kt`, `IosComposerTools.kt` (PHPicker, camera, document picker) | `ui/Composer.kt`, `data/Attachments.kt` |
| Linked folders (Nextcloud / server) in the composer | `S composer/FolderLinkUi.kt` | `ui/ProjectFoldersUi.kt` |
| Dictation in the composer (server STT) | `S composer/ComposerDictation*.kt`; `I IosComposerTools.kt` | `voice/ComposerVoice.kt` |
| Hands-free voice conversation (orb, overlay) | `I IosChatVoice.kt`, `ChatVoiceOverlay.kt` | `voice/VoiceModeScreen.kt` |
| Side panel: Projects (list, detail, new chat in project, default agent, linked folders, Work marker) | `S panel/ProjectsArea.kt` | `ui/ProjectFoldersUi.kt`, `ui/WorkProjectUi.kt` |
| Agents gallery with starters, "new chat", "continue last chat" | `S panel/AgentsArea.kt` | `ui/AgentGalleryUi.kt` |
| Scheduled: list, pause/resume, open the chat it writes to | `S panel/SchedulesArea.kt` | `ui/SchedulesScreen.kt` |
| Artifacts: library, sandboxed WKWebView viewer, inline cards and `ui` cards | `S artifacts/*`; `I artifacts/IosArtifactWebView.kt` | `artifacts/*` |
| ERI Code: sessions list, live event stream, send/stop, approvals behind Face ID, model choice, attachments, changes, files, new session | `S code/*`; `I CodeWiring.kt`, `IosApprovalGate.kt` | `code/*`, `ui/CodeScreens.kt` |
| Precise, actionable error messages | `S ChatErrorTexts.kt` | `ChatErrorText.kt` |
| Theme, Geist font, orb | shared `:core:designsystem` | same |

### Gap table: missing, partial, impossible

| # | Feature | iOS state and file | Android (file) | Effort | How | Prio |
|---|---|---|---|---|---|---|
| 1 | **Edit a sent message** (and re-run from it) | **missing**: `UserBubble` in `S ChatScreens.kt` has no actions; no `edit` in `ChatController.kt`. The reducer already supports cutting the branch (`S conversation/ConversationModel.kt`) | `ui/MessageItem.kt` (`action_edit`), `ConversationViewModel.kt`, composer "editing message" state in `ui/Composer.kt` | M | common | **P1** |
| 2 | **Branches** (sibling switcher after edit/regenerate) | **partial**: `siblings` is parsed into `UiMessage` (`ConversationModel.kt:43,214`) but nothing draws or switches it, so regenerate silently hides the old answer | `ui/MessageItem.kt` (`branch_previous/next`), `ConversationViewModel.switchBranch`; API `HistoryApi.switchBranch` (shared) | S | common | **P1** (without it, edit and regenerate feel lossy) |
| 3 | **Read aloud** on an answer | **missing** (no `read_aloud` string or action) | `ui/MessageItem.kt` (`action_read_aloud`), `voice/ChatVoice.kt` | S-M | Swift (`AVSpeechSynthesizer` or server TTS; `iosMain`) | **P1** (a household member used ChatGPT's read aloud; on iPhone it is a headline feature) |
| 4 | **Copy / edit actions on the user's own message** and long-press menu | **missing**: only assistant answers have actions | `ui/MessageItem.kt` | S | common | P1 (bundle with #1) |
| 5 | **Settings page** (chat defaults: default model, thinking, level, tone; links; server functions; notifications; appearance) | **missing**: `ChatBackend.chatPrefs()` is read but cannot be edited on the phone; only the account card exists (`6b10bd345`) | `ui/SettingsUi.kt`, `settings/ChatSettings*.kt` | M | common | P1 for the minimal part (default model, thinking, language/appearance, sign-out, switch profile); P3 for the rest |
| 6 | **Push notifications** (answer finished, schedule result, approval needed) | **missing**: no push code; `Info.plist` has no background modes. Blocked on the Apple account, not on the code design (see `2026-11-15-ios-push-and-background-sync.md`: no push entitlement on the free account, local notifications only) | `push/ChatNotifier.kt`, `ChatPushService.kt` (UnifiedPush/ntfy) | L (M with local notifications only) | Swift (APNs or local notifications) | **P1 once the paid account exists**; until then: **blocked** |
| 7 | **Offline: pending queue, cached conversations, offline copy** | **missing**: the list and chat show an error state; `offlineCopy`/`local` flags exist in the shared state but nothing fills them | `offline/PendingQueue.kt`, `data/ChatCache.kt`, `conversation/Outbox.kt` | L | common (storage via a `KeyValueStorage`/file seam; Android files are `java.io.File`, needs an iOS actual) | P2 |
| 8 | **Share into ERI Chat** (iOS share sheet: text, links, images, files) | **missing**: no share extension in `ERIChat.xcodeproj` | `share/ShareActivity.kt`, `share/ShareRouting.kt`, `share/AgentShortcuts.kt` | M | Swift (Share Extension target + hand-off to the app via app group) | P2 (high for the "ask about this PDF/photo from another app" habit; extension is allowed on the free account) |
| 9 | **Quoted reply** (swipe or Reply, composer chip, quote in bubble) | **partial**: the pure rules are shared (`S conversation/ReplyQuote.kt`) and Android's `d82cd8af9` uses them; iOS has no UI and does not send `reply_to` | `ui/ReplyUi.kt`, `ui/MessageItem.kt` | M | common | P2 |
| 10 | **Move chat to a project/folder** | **missing** (projects can only start a new chat inside a project, `panel/ProjectsArea.kt`) | `history/HistoryViewModel.moveToProject`, `ui/HistoryPane.kt` (`move_to_project`) | S | common | P2 |
| 11 | **Archived chats list and un-archive**, **Trash** (restore / purge) | **missing**: archive removes the row with no way back on iOS | `ui/HistoryPane.kt` (`show_archived`, `unarchive`), `ui/TrashPage.kt`; API `HistoryApi.trash/restoreFromTrash` (shared) | S-M | common | P2 (an accidental delete cannot be undone from the phone) |
| 12 | **List polish**: pinned/recent sections, "running" and "unread" dots, scope filter (mine / shared), category filters beyond All/Chat/Voice/Code (API, imported, WhatsApp, secretary) | **partial**: pin icon only; no sections or dots | `ui/HistoryPane.kt`, `history/HistoryModel.kt` | S-M | common | P2 |
| 13 | **Agent picker inside a chat** (switch agent from the header, `AgentPickerSheet`) | **partial**: agents are only reachable from the side panel ("new chat with this agent") | `ui/AgentPickerSheet.kt`, `ui/AgentGalleryUi.kt` | M | common | P2 |
| 14 | **Ask card** (the agent asks the user a question with choices; tap to answer) | **partial**: `ask_user` steps show amber in the timeline (`S conversation/StepTimeline.kt:244`), no tappable card; the person can still answer by typing | `ui/AskCard.kt`, `conversation/AskCards.kt` | M | common | P2 |
| 15 | **Read-only / shared chats**: "promote to chat", shared-with banner | **partial**: `canSend`/read-only line exist; no promote action, no shared-with | `ui/ConversationPane.kt` (`promote_to_chat`, `shared_with`) | S | common | P3 |
| 16 | **Feedback** (thumbs and note on an answer) | **missing** | `ui/FeedbackDialog.kt` (API `HistoryApi.feedback`, shared) | S | common | P3 |
| 17 | **Export chat as Markdown** | **missing** (per-answer share exists) | `ui/ConversationPane.kt` (`export_markdown`), `HistoryApi.exportMarkdown` | S | common (+ share sheet, already in `ShareText.ios.kt`) | P3 |
| 18 | **Second opinion** (ask another model about an answer) | **missing** | `ui/Composer.kt` (`second_opinion_header`) | M | common | P3 |
| 19 | **Focus mode** and chat popup (floating mini chat) | **missing** | `ui/ChatFocus.kt`, `ui/ConversationPane.kt` (`ChatPopup`) | M | common | P3 (popup is Android-window specific) |
| 20 | **Scheduled: create/edit** and **Studio editor** (agents, tool sources, MCP) | **partial by design**: read-only lists + "open on the web" (`S panel/SchedulesArea.kt`, `StudioArea.kt`) | `ui/SchedulesScreen.kt`, `studio/*`, `ui/StudioUi.kt`, `ui/McpScreen.kt`, `automation/AutomationViewModels.kt` | L | common | P3 (the web is the owner's chosen place for editing, see memory "settings are edited on the web") |
| 21 | **Work spaces** (personal/work switch, private work chats, new work project) | **partial**: projects list shows the Work marker; no space switch or visibility dialog | `ui/SpacesUi.kt`, `projects/WorkProjectModel.kt` | M | common | P3 (owner decided spaces are seamless; revisit only for work users) |
| 22 | **Phone tools the agent can call**: timers/alarms, current location | **missing**: no phone-tool bridge on iOS | `conversation/PhoneTimer.kt`, `ui/TimerCard.kt`, `ui/LocationSection.kt` | M each | Swift (UNUserNotificationCenter for timers, CoreLocation) | P3 |
| 23 | **PDF page viewer** for source previews | **missing** (sources show chips; no in-app page preview) | `ui/PdfPageViewer.kt` | M | Swift (`PDFKit`) | P3 |
| 24 | **Notification, location, car settings sections** | **missing** (tied to #5, #6, #22) | `ui/NotificationsSection.kt`, `ui/LocationSection.kt`, `ui/CarSetupUi.kt` | with the parent row | | P3 |
| 25 | **Phone local model (Gemma E2B), offline brain** | **impossible for now**: no on-device LLM runtime wired on iOS (`offline/LocalBrain.kt` is Android-only) | `offline/LocalBrain.kt`, `MessengerLocalBrain.kt` | n/a | revisit with an iOS runtime (llama.cpp/MLX) | n/a |
| 26 | **Android Auto** (`car/*`) | **impossible as such**: CarPlay is a different product with its own entitlement (and Apple category limits on chat apps) | `car/*` | n/a | | n/a |
| 27 | **Home-screen widgets** (`widget/*`) | **different product, not impossible**: WidgetKit extension, no Compose reuse | `widget/*` | M | Swift (WidgetKit) | P3 |
| 28 | **Share-to-agent app shortcuts** | **different mechanism**: Android dynamic shortcuts map to iOS App Intents / Shortcuts | `share/AgentShortcuts.kt` | M | Swift (App Intents) | P3 |
| 29 | **Side-button Assist / default assistant** | **impossible**: iOS has no replaceable system assistant (Siri/App Intents only, via #28) | `androidApp` (Assist role) | n/a | | n/a |
| 30 | ERI Orb v2, haptics | out of scope: owned by the Brain agent, do not edit | `:core:designsystem` | wait | | n/a |

### Recommended order for the iPhone user

P1 first: **1+4** (edit and copy on user messages), **2** (branch switcher), **3** (read aloud), **5-minimal** (settings: default
model, thinking, sign-out), then **6** when the paid Apple account is in place. Then P2 by value: **11** (trash/archived, safety net),
**10**, **8** (share extension), **9**, **12**, **7**, **13**, **14**.
Rows 1, 2, 4, 9-14, 15-18 are pure common Kotlin and can run as small parallel PRs; 3, 6, 8, 22, 23, 27 need a native iOS piece.

## Historical: gap table of 2026-11-16 (superseded by the section above)

### Original table (2026-11-16)

| # | Feature | Android (file) | iOS state | Effort | How |
|---|---------|----------------|-----------|--------|-----|
| 0 | Onboarding / add profile | `MainActivity.kt` OnboardingScreen | was a dead "not signed in" screen; PR 1 wires the shared onboarding | S, done | common |
| 0b | Markdown tables | `ChatMarkdown.kt` | words broke mid-word; fixed in PR 1 | S, done | common |
| 1 | Conversation list: search, relative time, preview, pin/archive/rename/delete, category filter | `HistoryPane.kt`, `HistoryViewModel.kt` | flat title list, no search | M | common (backend already has `ConversationQuery`) |
| 2 | Chat by projects (project chips/folders, move to project, project default agent) | `HistoryPane.kt`, `ProjectFoldersUi.kt` | none | M-L | common |
| 3 | Message actions: copy, share, edit, regenerate, read aloud | `MessageItem.kt` MessageActions | none (code-block copy only) | M | common, share sheet Swift-free via Compose |
| 4 | Branches (sibling switcher) | `MessageItem.kt` BranchSwitcher | none (loads active branch only) | M | common |
| 5 | Citations and sources («Fonti» chips, inline [n], preview dialog) | `SourcesUi.kt`, `ChatSources.kt` | none | M | common (move `ChatSources`) |
| 6 | Attachments (photo, file, camera) and upload | `Composer.kt`, `data/Attachments.kt` | none | L | needs Swift picker (PHPicker, document picker) + common upload |
| 7 | Model picker with coloured API/local tags | `Composer.kt` ModelSelector, `ModelRow` | none | M | common (models registry call) |
| 8 | Reasoning selector, Deep Search chip | `Composer.kt` ReasoningChip, DeepSearchChip | none | M | common |
| 9 | Context ring and "condense" | `ChatContextRingUi.kt` (ring itself is `:core:designsystem` ContextRing) | none | M | common |
| 10 | Agents gallery and picker | `AgentGalleryUi.kt`, `AgentPickerSheet.kt` | none | M-L | common |
| 11 | Artifacts viewer and inline cards | `artifacts/*` (WebView) | none | L | Swift WKWebView host or common WebView |
| 12 | ERI Code sessions | `code/*`, `CodeScreens.kt` (about 5k lines) | none | L | common, large |
| 13 | Offline queue and cache | `offline/PendingQueue.kt`, `data/ChatCache.kt` | error screen only | M-L | common |
| 14 | Settings (account, chat prefs, links, server functions) | `SettingsUi.kt` | none | M | common (account card exists in `:core:onboarding`) |
| 15 | Voice mode in chat (orb states) | `voice/*` | hook exists, mic button in composer | M | Swift audio + common |
| 16 | Push notifications | `push/ChatNotifier.kt` | none | M | Swift (APNs/UnifiedPush decision) |
| 17 | Share into chat | `share/ShareActivity.kt` | none | M | Swift share extension |
| 18 | ERI Orb v2, haptics | `:core:designsystem` | Brain agent changes the Orb | wait | do not edit |
| 19 | Phone local model (Gemma E2B) | `offline/LocalBrain.kt` | none | not possible now: no on-device runtime on iOS yet |
| 20 | Android Auto, widgets, car | `car/*`, `widget/*` | N/A on iOS (CarPlay is a different product) | n/a | |

## Order chosen

1 (list search and management), 3 (message actions), 5 (sources), 4 (branches), then 7-9 (composer chips and context ring).
6 and 11 need Swift work and the real iPhone, so they come after the owner's first test.

## What was seen (simulator, iPhone 17 Pro, iOS 26)

Onboarding en and it: orb, title, subtitle, three fields, Connect, Scan a QR, Keychain note, all translated.
Tables of `fx-long`: single-word columns are no longer broken; a wide prose column wraps between words at the cap and scrolls sideways.

## Wave 2 additions (2026-11-16): email card, sources, list actions, answer actions

| State | Android | iOS |
|---|---|---|
| Email card, draft | `assets/parity/android/chat/mail-draft-light-en.webp` | `assets/parity/ios/chat/mail-draft-light-en.webp` |
| Email card, sending (Undo) | `assets/parity/android/chat/mail-sending-light-en.webp` | `assets/parity/ios/chat/mail-sending-dark-it.webp` |
| Email card, sent | `assets/parity/android/chat/mail-sent-light-en.webp` | `assets/parity/ios/chat/mail-sent-light-en.webp` |
| Sources chips + Copy / Regenerate / Share | (app-chat, existing) | `assets/parity/ios/chat/answer-sources-actions-light-en.webp` |
| Chat list with the ⋮ menu button | history drawer | `assets/parity/ios/chat/list-actions-light-en.webp` |

Android shots are of the card alone (Robolectric); the iOS ones are the card inside the chat. Still different: Android's Android-only composer (model picker, Deep Search, context ring, attachments), drawer filters and project folders, read aloud.

## Update 2026-11-18 (Settings, archive and trash, move to project: gap table rows 5 and 11, part of 2)

Settings (code-verified table row 5, old row 14) is done in the minimal form the owner wants («settings are edited on the web»): account card, default model, thinking, link to the web
settings; and the trash and the archive with restore, and «Move to project» in the list menu, are in (SPEC 382). Code: `:core:chatui`, package
`chatui.more` (models, pure rules, pages), `ChatController.more` / `moveToProject`, `ChatBackend.supportsLibrary`; the account card is the shared
`AccountSection`, wired in `:app-ios-chat` (`ChatAccount.kt`, `MainViewController`). Project chips and folders in the list (rest of row 2) are still open.

## Update 2026-11-18 (list polish, agent picker, read-only chats, older messages: gap table rows 12, 13, 15)

Row 12 (list polish: Pinned / Recent sections, «running» and «unread» dots, scope filter mine / shared, categories WhatsApp / secretary / API /
imported), row 13 (agent picker in the chat header, the sheet of Android's `AgentPickerSheet`) and row 15 (read-only chats: shared-with line and
«Continue as a chat») are in, in common Compose, with no server change (SPEC 390). Also done: paging older messages on iOS, so a tap on a quote
of an old message pages back and scrolls to it instead of showing a notice (the open point of the 2026-11-18 messages update, SPEC 381.3). Code:
`:core:chatui` (`ChatListView.kt`, `ChatListUi.kt`, `AgentPicker.kt`, `ChatConversationExtras.kt`, `ChatController.loadOlder / revealQuote /
pickAgent / promote`). Not verified: on the simulator and the phone (Mac checklist in SPEC 390.3). Still open from row 12: the Android drawer's
per-category counts and project chips in the list.

## Update 2026-11-18 (question cards, «Not right», export, second opinion: gap table rows 14, 16, 17, 18)

Done in common Compose (SPEC 391, branch `feat/ios-chat-ask-feedback`): the ask card (tappable chips, one-tap reply for a single question, paged
card for several or multiple choice, answer sent as `ask_answer`), «Not right» with a note and the server's diagnosis, «Share chat as Markdown»
in the conversation header (iOS share sheet), and the second-opinion section of the model menu. No server change. The server has no thumbs
up/down, only the «Not right» verdict (as on Android), so row 16 is one thumb-down action. Still open: work-space chats cannot be reported from
iOS, and the card/actions must also check the offline copy once agent F's offline cache lands.

## Update 2026-11-19 (phone tools, PDF page viewer, App Shortcuts: gap table rows 22, 23, 28)

Done (SPEC 400, branch `feat/ios-chat-native`), with no server change and nothing that needs the paid Apple account (no App Group, extension or widget):
row 22 (the agent's `set_timer` as a local notification that «Cancel» on the new timer card also removes, and `current_location` over CoreLocation, asked on
first use with a precise Settings message when refused), row 23 (iOS had no source preview at all: a tap on a cited Brain document now opens a sheet with the
passage highlighted and, when the server has the original, a PDFKit page viewer at the page of the passage) and row 28 (App Intents «Ask ERI» and «New ERI chat»
for Siri, Spotlight and Shortcuts, handed to the chat through an in-memory inbox). Not done: anything while the app is suspended (the device action rides the chat
socket), a share-sheet target (needs an extension and an App Group), per-agent shortcut entities, «Open with…» for the PDF. Not verified: Siri phrases, a real device.
## Update 2026-11-19 (work spaces and focus mode: gap table rows 19 and 21; rows 15 and 20 checked)

Done in common Compose (SPEC 404, branch `feat/ios-chat-spaces`). Row 21 follows the owner's «seamless spaces» decision (SPEC 78): no visible switcher; the
list shows every space (a quiet «Work · Acme» marker, a lock on private chats, space chips), a chat opens in its own space, «New work chat» asks the
work project and shared or private, «New project» creates a project of the work space. Row 19: focus mode (header and composer controls hidden, back and
a way out kept), remembered on the device; the floating mini-chat popup is an Android window feature and is not ported. The reason row 21 was bigger than it
looked: iOS had no space store and no `X-Brain-Space` header at all, so a work chat would have run as personal; that plumbing is in. Row 15 was already
in (SPEC 390) and the 391 remark «work-space chats cannot be reported from iOS» is closed (the chat's space rides on «Not right»). Row 20: the Scheduled page
now has «Open Scheduled on the web» like Studio. Not done: a work space's ERI Code sessions, cross-space search, the voice overlay in a work space,
focus mirrored on the server. Not verified: a real server with a work space; the simulator (Mac checklist in SPEC 404.9).

**Update 2026-11-24 (SPEC 465):** row 20, the agent editor, publishing and sharing: now shared and on iOS. Still read-only on iOS: Scheduled, tool sources (MCP), skills.
