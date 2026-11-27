## 681. ERI Work on iOS: the shared Lavoro shell hosted by ERI Brain, in slices (2026-11-27, branch `feat/ios-work`)

Enrico's point 2: ERI Work (the Lavoro lens: Oggi, Progetti, ERI, Ticket, Altro over the person's work spaces; tickets, projects, ERI Code as on Android) on iOS, with the most shared KMP code and no visible change on Android. Orientation first, because most of it is already there.

### 681.1 What exists (read from the code, 2026-11-27)
- **Android**: «ERI Work» is not a separate app. It is a lens of ERI Brain (SPEC §77, §131): «Modalità Lavoro» (per profile, per device, default from the web `work_mode`) swaps ERI Brain's personal shell for `WorkShell` when the person has at least one work space (`ShellKind.of`). The icon «ERI Work» (activity alias) only turns the lens on (`WorkLauncher`). `HomeScreen` does the swap.
- **Shared already (commonMain)**: the whole Lavoro UI and logic live in `:core:brainshell` `brainshell/work/` (about 4900 lines): `WorkShell`, `WorkViewModel`, `WorkToday`, `WorkProjects`, `WorkTickets`, `WorkTicketSheet` (with the new-ticket form and its drafts), `WorkProjectTabs` (Panoramica, Ticket, Documenti, Chat, Codice, File, Architettura, Mappe, Docs), `WorkMore`, `WorkNewProject`, `WorkNav`, `WorkMerge`. The pure rules and REST models are in `:core:network` (`shared/work`, `shared/spaces`, `WorkApi`, `SpaceStore`, `WorkLensStore`), tested there. `WorkShellTest` covers navigation and merge. The iOS actuals of the three `expect`s (dates, full-screen dialog) already exist (`WorkPlatform.ios.kt`).
- **Platform seam**: `WorkHost` (browser, ERI Chat / ERI Code launch, file pickers, attachments, image decode, File / Architettura / Mappe tabs); every default is «the platform has none» and the screen hides or refuses it. Android gives `AndroidWorkHost`.
- **What iOS lacked**: nothing hosted the lens. `MainViewController` built a `BrainRepository` without a `SpaceStore`, there was no `BrainServices` implementation (Android's is `AppContainer`), `BrainShell` had no `WorkShell` branch and the personal top bar had no lens switch. So the Lavoro UI compiled for iOS (it is in the klib) but could not be reached.
- **Not Work's, left alone** (another series): `:core:chatui` (ChatController, ConversationViewModel, HistoryViewModel, ComposerModel, ChatHost, ChatHome, ConversationPane, ERI Code inside the chat, DevFixture) and `:app-ios-chat`. Work needs chat and Code only through `WorkHost.newChat/openChat/openCode`, so it adds files in `:core:brainshell` and `:app-ios-brain` and depends on nothing in chatui beyond what `:core:brainshell` already used.

### 681.2 The slices
1. **The lens on iOS (this PR).** `SharedBrainServices` (the `BrainServices` of an app that builds its own objects), `WorkEnv`, `WorkLensScreen`, `rememberWorkShellOn`; `BrainShellEnv.work` (null = no lens); `BrainShell` draws the Lavoro shell when the lens is on and puts `WorkLensToggle` in Oggi's top bar; `MainViewController` builds the `SpaceStore`, `WorkLensStore`, `SectionsRepository` and gives `IosWorkHost` (browser only). Avatar in the lens = leave the lens, open personal Settings (no profile sheet yet). Oggi, Progetti, Ticket (list, sheet, comments, transitions, new ticket) and Altro work with what the server answers; chats and Code buttons say «app missing». Dev fixture runs have no lens (no server).
2. **Chat and Code from Work.** `IosWorkHost.newChat/openChat/openCode` route to the chat tab of ERI Brain: turn the lens off for the moment, `router.openConversation` / new chat with the draft, Code on the project. **Depends on the other agent's chatui rework** (ChatHost / ConversationViewModel / ERI Code inside the chat, their piece 9): do it after that lands, only through `ShellRouter`, no edit of chatui from here.
3. **Pickers and attachments.** `rememberFilePicker` (PHPicker, camera, `UIDocumentPicker`), `openAttachment` (`QLPreviewController` / share sheet), `decodeImage` (Skia `Image.makeFromEncoded`), so the new-ticket form attaches files and the ticket sheet shows them.
4. **Web-view tabs.** Architettura (locked `WKWebView`, data/blob only), Mappe (reuse of the ERI Chat map pane), File (read-only browser of the project folder).
5. **Personal screens in «Altro»** (`WorkScreens`: memories and journal of the space, members, space settings) and the profile sheet in the lens.
6. **Deep links and push**: `brain://work/…/tickets/<id>` and `…/projects/<id>` → `WorkTicketRequest` / `WorkProjectRequest` (the parameters exist in `WorkLensScreen`; the router does not produce them yet); APNs payload routing.
7. **Work fixture** for the simulator (a scripted work space and tickets, like `FixtureChatBackend`) so the lens can be screenshotted without a server, and iOS parity screenshots.

### 681.3 Contract of slice 1
- `BrainShellEnv(work: WorkEnv? = null)`. Null = the personal shell exactly as before (ERI Chat, Task, Note and the dev fixture runs never see the lens).
- The lens decision is `ShellKind.of(spaces, lens)`, the same function as Android: lens on AND at least one work space AND spaces enabled on the server.
- `BrainRepository` on iOS is now built with the `SpaceStore`. Requests keep going without `X-Brain-Space` (SPEC §131: only the Work calls name their space).
- Android: no file of `androidApp`, `app-chat`, `core:chatui` changed; `BrainShell.kt` is iOS' frame (Android's ERI Brain does not use `BrainShell`).

### 681.4 Tests and what is verified
`WorkLensHostTest` (commonTest of `:core:brainshell`): the services share the repository's space store and profile store; the lens switches the shell per profile (off by default, on, back to personal); the default `WorkHost` refuses chat / Code and offers no File / Architettura tab. Gates run for this PR are in the PR description.

### 681.5 Not verified
Nothing of this ran on a simulator or a phone: no work space exists in a fixture, and the lens needs a server with spaces on. Slice 7 closes that. `IosWorkHost.openWeb` (`UIApplication.openURL`) was only compiled.
