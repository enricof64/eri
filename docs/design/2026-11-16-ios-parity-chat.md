# ERI Chat: iOS vs Android parity (2026-11-16)

Android reference: `apps/brain-android/app-chat` (about 31k lines, Android view-models) and `:core:chatui` (shared, about 2k lines).
iOS: `:app-ios-chat` + `apps/brain-ios/ERIChat` (a 20-line SwiftUI host) + the shared `:core:chatui`.
Effort: S under a day, M a day or two, L more. "Common" = Compose Multiplatform in a shared module, "Swift" = needs a native piece.

What iOS ERI Chat has today: a flat list of chats, the conversation (streaming over the Assist socket, reattach after a lost socket,
Markdown with tables and code, step timeline, retry), a composer with send/stop and the iOS voice hook, offline/error states,
the shared theme and Geist font, and (since PR 1) the shared onboarding.

## Gap table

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
| Email card, draft | `assets/parity/android/chat/mail-draft-light-en.png` | `assets/parity/ios/chat/mail-draft-light-en.png` |
| Email card, sending (Undo) | `assets/parity/android/chat/mail-sending-light-en.png` | `assets/parity/ios/chat/mail-sending-dark-it.png` |
| Email card, sent | `assets/parity/android/chat/mail-sent-light-en.png` | `assets/parity/ios/chat/mail-sent-light-en.png` |
| Sources chips + Copy / Regenerate / Share | (app-chat, existing) | `assets/parity/ios/chat/answer-sources-actions-light-en.png` |
| Chat list with the ⋮ menu button | history drawer | `assets/parity/ios/chat/list-actions-light-en.png` |

Android shots are of the card alone (Robolectric); the iOS ones are the card inside the chat. Still different: Android's Android-only composer (model picker, Deep Search, context ring, attachments), drawer filters and project folders, read aloud.
