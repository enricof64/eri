## 565. ERI Chat: the share sheet is drawn by `:core:chatui` (2026-11-26, branch `refactor/chat-sharesheet`)

The "Condividi con ERI" sheet (about 130 lines of pure Compose in `ShareActivity.kt`) moves to `:core:chatui` `commonMain` (package `chat.share`), with its state (`ShareSheetUi`, `ShareResult`) and a port, `ShareSheetActions` (select profile, continue last chat, open chat, quick action, answer a confirmation).

### 565.1 What stays on Android
`ShareActivity` (Intent in, `finish()`, opening `MainActivity`), `ShareSheetViewModel` (implements `ShareSheetActions`; `FileProvider` copies, shortcuts, `describeError` with a `Context`), `SharedFiles`. iOS keeps its native share extension; the sheet can be hosted by anything that gives it a `ShareSheetUi`.

### 565.2 Differences, on purpose
None visible. The "no profile" line uses a shared string (`share_no_profile`, same text) instead of Android's `error_no_profile`.
