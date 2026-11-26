## 665. App open attachments (2026-11-26, branch `feat/app-open-attachments`)

Phase 1 of opening the attachments of a sent chat message in the Android and iOS apps (shared KMP code), on
top of the server contract of §313.1. The chip of a sent attachment (`AttachmentChip`) was static.
Now, when the history row says `available: true`, it is a button: tap -> `POST /v1/history/attachments/{id}/link`
with the app's own authenticated session -> the signed URL (`baseUrl + url`) goes to the platform URI handler
(`LocalUriHandler.openUri`), so the system opens the PDF, image or file. Not done on purpose: thumbnails in the
bubble and the full-screen viewer with pinch-zoom (phase 2: the app has no authenticated image loader yet, and
adding a library is a separate decision).

### 665.1 Contract

- `HistoryAttachment` gains `available`, `thumb`, `width`, `height` (all default to "not there", so an old
  server or an old row decodes as a plain chip). `HistoryApi.attachmentLink(id)` -> `AttachmentLink(url, expiresAt)`.
- `available` false (old chat, over the cap, ERI Code session files, offline copy): the chip looks and behaves
  exactly as before, no action. Android screens without attachments are unchanged.
- The signed URL is a capability: it is never logged, never stored; it lives in one call
  (`openStoredAttachment`). 404, offline, empty answer or no app able to open it: the notice «Questo allegato non
  è più disponibile» / «This attachment is no longer available» (toast on Android, the flash line on iOS), never a crash.
- Accessibility: the chip has role Button and the description «Apri allegato: <name>» (`attachment_open_cd`).

### 665.2 Tests and what is verified

Verified: `HistoryApi` tests (POST on the id path with the Bearer token, 404 as `BrainApiException`, new row fields
and old rows), `openStoredAttachment` tests (opens, no copy = no call, error or empty link or failing opener =
«no longer available»), Android unit tests and the iOS klib compile of `core:network` and `core:chatui`;
`i18n-check` and `i18n-lint` clean.
NOT verified: real taps on a phone (Android and iOS), what the system viewer does with each type, link expiry in
the middle of a session, VoiceOver/TalkBack reading, and the Android screenshot parity run (no chip changes when
there are no stored attachments, by construction only).
