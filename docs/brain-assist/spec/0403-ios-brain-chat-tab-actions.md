## 403. ERI Brain iOS: the chat tab gets the chat's actions (2026-11-18, branch `feat/ios-brain-parity`)

> **Superseded in part by §456 (2026-11-24).** The tab is no longer «light»: it is the whole ERI Chat screen (filters, side panel, model / thinking / Deep Search, attachments, dictation, agent picker, artifacts, second opinion). The text below is the state of 2026-11-18; the list of what the tab «deliberately does not have» and the claim that it had a second-opinion pill do not hold (the pill needs the composer, which Brain only gets since §456).

Row 1 of the gap table «Update 2026-11-18» in `docs/design/2026-11-16-ios-parity-brain.md`. ERI Brain's embedded chat tab (`ChatRoot` of `:core:chatui`) kept plain
bubbles while ERI Chat on iOS got edit, branches, quote, «Not right», export, question cards, approvals, archive and trash, read aloud and an offline copy
(§375, §381, §382, §390, §391, §392). **No server change**: the tab talks to the same history API. The tab is the assistant's chat («ERI», the agent with the
person's tools), and some of those tools write, so the approval card in the chat is the one that matters most: without it a write waits for a tap the person
could not give on an iPhone (no push, no approvals screen).

### 403.1 Contract

- **A new flag, not ERI Chat's `filters`.** `RepositoryChatBackend(repository, filters, fullActions = filters)` and `FixtureChatBackend(…, fullActions = filters)`.
  `fullActions` turns on `supportsMessageActions`, `supportsLibrary` and `supportsApprovals`; `filters` alone keeps owning the All / Chat / Voice / Code row, the side panel
  (projects, agents, schedules, Code) and the artifacts. ERI Chat passes only `filters = true`, so nothing changes there; neither does Android (it never passes either).
  `RepositoryChatBackend.webUrl()` falls back to the active profile's server address when there is no panel, so the chat's Settings page keeps its «more on the web» link.
- **What the tab now has:** edit a sent question and the «‹ 2/3 ›» branch switcher (§381), quoted reply (§381), «Not right» with a note, «Share as Markdown», second
  opinion, question cards (§391), inline approvals with Face ID / passcode before «Approve» (§312), the list's ⋮ menu with Archived chats, Trash (restore, delete
  forever) and chat Settings (§382, no account card: the account is in Brain's Settings), «running» and «unread» dots (§390), read aloud (§375, not gated),
  the offline copy of the chat list and of the last 30 chats and the queue of messages written without a connection (§392).
- **What it deliberately does not have:** the filter row, the side panel, artifacts, the composer's model picker / thinking / Deep Search / ring, attachments and
  dictation (the orb is Brain's way to talk). Those are ERI Chat's. Not in the tab: the agent picker (needs the panel).
- **Wiring.** `BrainShellEnv` gets `approvalGate`, `chatOffline`, `chatOfflineRetain`, `chatSeen` (all default null = as before). `BrainShell` drops the offline data of profiles
  that are gone and passes the stores of the active profile to `rememberChatController`. `:app-ios-brain` gets two **copies** of ERI Chat's small iOS files,
  `IosApprovalGate.kt` and `IosOfflineStorage.kt` (folder `ERIBrainChatOffline`), so the two apps do not depend on each other; `Info.plist` gets
  `NSFaceIDUsageDescription` (the Xcode project is generated, `generate-xcodeproj.rb` is unchanged).
- **Layout.** Unchanged: the shell still consumes the bottom inset while the bar shows and hides the bar while the keyboard is up; every new row (edit banner,
  quote chip, notices) is inside the composer / conversation column of `:core:chatui`.
- **Debug seam:** `-eriDevOpenChat <id>` (with `-eriDevFixture YES`; fixture chats `fx-long`, `fx-trip`, `fx-bills`) opens that conversation in the tab.

### 403.2 Tests and what is verified

JVM: `BrainTabFlagsTest` (the flags: actions without filters, panel or artifacts; ERI Chat unchanged). `compileKotlinIosSimulatorArm64` of `:core:chatui`, `:core:brainshell`,
`:app-ios-brain`; Android `app-chat` and `androidApp` compile and tests unchanged.

### 403.3 Mac checklist (not done by the author)

Open ERI Brain on the phone, tab ERI: (1) the list has a ⋮ with Archived / Trash / Settings, and the bar stays under it; (2) open a chat, tap «Edit» under one of your questions:
the banner, send, «1/2» appears; (3) swipe a message to quote it; (4) with the keyboard up the bar is hidden and the composer is above the keyboard, with the edit banner above it;
(5) ask ERI for something that needs approval («add a task…»): the card appears in the chat and «Approve» asks for Face ID or the passcode; (6) airplane mode: the list shows the
saved chats under a banner, write a message, it waits and leaves when the connection returns; (7) «Not right» and «Share as Markdown» in the header; (8) hold the orb to talk still works.
