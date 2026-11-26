## 563. ERI Chat: one set of error sentences for Android and iOS (2026-11-26, branch `refactor/chat-errortext`)

Closes the `ChatErrorText` copy of the chat/note/task audit (`_plans/audit-finale-chat-note-task-20261125.md`): Android had its own table from `ChatErrorKind` to text (`app-chat/ChatErrorText.kt`, 38 `error_*` keys) next to the shared `ChatErrorTexts` (`chat_err_*`).

### 563.1 What changed
- `ChatErrorTexts` (`:core:chatui`) gets what only Android's copy had: `text(info, at, detail)`, `note(info, message)` (the server's one-line note for an unknown failure) and `loadChatErrorTexts()`, a suspend loader for places outside composition (toasts, view-model callbacks).
- `describeError` and the error-frame texts of `MainActivity` read `ChatErrorTexts` (cached per locale); `ChatErrorText.kt` and its 38 Android `error_*` keys (en + it) are gone.

### 563.2 Differences, on purpose
Android's wording is the base; iOS reads like Android now. Android shows the same sentences as before.
1. TLS: "the phone's date and time" (iOS had "the device's").
2. Session expired: "... or pair the app again from the settings" (iOS had no "from the settings").
3. Not found: "Not found on the server (deleted, or the server is not updated yet)." (iOS had "It no longer exists ... Reload the list").
4. Read only: "This conversation is read only." (iOS had "... Open one of your own to write").
5. No user-facing error names Tailscale: the network is a "VPN". `ChatErrorStringsTest` checks it for every kind.
