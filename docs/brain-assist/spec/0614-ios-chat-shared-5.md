## 614. ERI Chat for iOS draws the small dialogs and pages of Android (2026-11-26, branch `feat/ios-chat-shared-5`)

Piece 5 of the merge of the two trees of `:core:chatui` (plan in `_plans/ios-chat-shared-roadmap-20261126.md`; pieces 1-4 are SPEC 610-613). Five small things were written twice, once for Android in `chat/ui` and once for iOS in `chatui`: the cited-document sheet, the trash page, the rename / delete / move dialogs of a chat, and the two dialogs of a work space. iOS now draws the Android ones; every difference iOS needed became an optional parameter whose default is what Android did before, so no Android call changes.

### 614.1 What moved
- `SourcePreviewDialog` (Android) gets `notice`: one line saying why the document or its PDF could not be opened. `SourceViewerOverlay` (iOS) is now this dialog; while a PDF page is up the dialog steps aside (it is a window of its own) and comes back under the page's close button. The PDF page screen and `PdfPlatform` (PDFKit) stay: the page is drawn by the platform, like `PdfViewerDialog` on Android.
- `TrashPage` (Android) gets `error` + `onRetry` (the load failed), `actionError` (a restore or delete failed) and `removedToday` («Removed today» in place of «0 days left»). iOS maps `ChatLibraryModel.trash` onto it.
- `MoveDialog` (Android) gets `status` (one line instead of the list: loading, the error, «no projects yet», which also turns «Move» off), `statusIsError` and `requireChange` (turn «Move» off until another project is chosen). `onMove` stays last, so the trailing lambda of Android's call is unchanged.
- `WorkChatVisibilityDialog` gets `blocked` (the server cannot be reached: the sentence replaces the choice and turns «Start» off). `NewWorkProjectDialog` gets `createAsync`: waits for the server, shows the reason under the field, closes itself on success.
- The rename and delete dialogs of `ChatListHost` are `RenameDialog` and `ConfirmDialog`.

### 614.2 Deleted from iOS
`MoveToProjectDialog`'s own list and radio row, the trash page and its confirm dialog of `ChatMoreUi.kt`, the document sheet of `SourceViewerUi.kt`, the two dialogs of `chatui/spaces/SpacesUi.kt` and the rename / delete dialogs of `ChatListHost.kt`; and the strings only they read (en + it): `chat_rename`, `chat_save`, `more_trash`, `move_no_project`, `move_confirm`, `move_shared`, seven `sources_*`, nine `spaces_*`.

### 614.3 Deliberate differences
- iOS gains: the trash and the dialogs now look like Android's (the compact top bar of the drawer pages, `Cancel` / `Save` of the shared strings), the document sheet is the dialog with the selectable text scrolled to the passage and the marker colour of Android's theme.
- iOS changes: the cited document is a dialog, not a full-screen sheet; the field of a new work project is labelled «Name» (was «Project name») and its button is «Save» (was «Create»); the trash page title is «Trash» in the bar (was a large title).
- Android: nothing visible; see 614.4.
- Not done: the artifact viewer (`ArtifactViewerOverlay`, 268 lines) stays. Android's `ArtifactViewer` reports through `rememberToast` and `currentCodeHost()`, which are no-ops on iOS, and its platform interface (`ArtifactViewerPlatform`) is not the sandbox one iOS has; it needs its own piece. The Archive page stays too: Android has no such page (archive is a filter of `HistoryPane`).

### 614.4 Verified
- Linux: iOS klib compile of `:core:chatui` (main and test), `:app-ios-chat`, `:app-ios-brain`; Android compile of `:app-chat` and `:androidApp`; `:core:chatui:testDebugUnitTest`; `recordParityShots` base vs branch (256 shots, byte-identical except the clock ones: `brain/agenda-week-*` and `brain/notifications-approvals-light-en`); `i18n-check`, `spec-sections`.
- Mac (Xcode 26.6, iPhone 17 / iOS 26.3): `:core:chatui:iosSimulatorArm64Test`, link of both frameworks, `xcodebuild` of ERI Chat, screenshots of the cited document (en, it), its PDF, the trash (en, it) and the archive, through the dev seams.

### 614.5 Not verified
- Anything that needs a touch: the rename, delete and move dialogs of a chat, restore / delete forever / empty in the trash, the PDF page buttons, the link of the document. The simulator could not be driven by taps (no `idb`, Simulator window not scriptable).
- The system notification prompt covers the screenshots (it cannot be answered without a tap), so the dialogs are seen dimmed behind it.
- The work-chat dialogs on the simulator, and the error / «Removed today» states of the trash (the fixture has neither).
