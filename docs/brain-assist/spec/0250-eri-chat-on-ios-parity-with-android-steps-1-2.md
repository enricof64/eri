## 250. ERI Chat on iOS: parity with Android, steps 1-2 (2026-11-16, branches `feat/ios-parity-chat-1`, `-2`)

Gap table: `docs/design/2026-11-16-ios-parity-chat.md` (20 rows; the Android Chat is about 31k lines, the shared `:core:chatui` about 2k).

- **Tables** in the shared chat Markdown (`ChatMarkdown.kt`, `:core:designsystem`): column widths are measured with a `TextMeasurer`, not guessed from the character count, so single words no longer break mid-word; a column wider than 280 dp wraps between words. Same code on Android.
- **`:core:onboarding` strings**: every user-visible string is in the en/it Compose resources (`onboarding_*`). `humanMessage()` keeps its signature and is backed by `humanMessageRes()` (resource id + arguments, tested without reading a resource); `resolveString()` reads a resource outside a composable. `NoHardCodedStringsTest` (androidUnitTest) fails on a sentence-like literal in the UI code; `// i18n-ok: reason` allows one (product names). The text of `ServerUrlPolicy` is Italian in `:core:network` (not changed here): onboarding re-derives the reason.
- **ERI Chat on iOS now has onboarding** (it showed a dead "not signed in" screen): the shared `OnboardingScreen` (QR, token, server sign-in) when there is no profile. `:core:chatui` resources are public.
- **Chat list**: search field (server-side `q`, 300 ms debounce, empty state), relative time on each row (`relativeAge`: `DateUtils` on Android, `NSRelativeDateTimeFormatter` on iOS). **Conversation**: copy button under a finished answer.
- **Dev launch arguments** (debug builds): `-eriDevSearch <text>`.
- **Next, in order**: list management (pin, archive, rename, delete, projects), regenerate/edit/branches, sources, model picker and context ring; attachments and artifacts need Swift pickers/WebView.

