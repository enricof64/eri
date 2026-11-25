## 524. ERI Chat for Android: the home-screen widget data moves to `:core:chatui` (2026-11-25, branch `refactor/chat-clean-4`)

Final audit of chat / notes / tasks, step 4: `WidgetData.kt` (189 lines, «Oggi» glance, the agents of «ERI rapido», their store and source ports) was the one of the audit's «B of little value» files that is pure Kotlin except for `java.time`. No visible change on Android; no function removed; iOS does not use it yet.

### 524.1 What moved
- `WidgetData.kt` is now in `:core:chatui` `commonMain` (same package, `io.github.enricof64.eri.chat.widget`). `java.time` became kotlinx-datetime (already in the version catalog; `:core:chatui` now declares it as `api` because the zone is a parameter of the public `TodayWidgetRepository`): `ZoneId` to `TimeZone`, `System::currentTimeMillis` to `Clock.System`, `DateTimeFormatter("HH:mm")` to a two-line `hh:mm`.
- What stays in `:app-chat` (`widget/Widgets.kt`, the Glance widgets): `PrefsWidgetStore` (SharedPreferences), `ApiTodaySource` and everything that draws.

### 524.2 The risk, and how it was closed
Reading a calendar's date strings is the one place where two libraries can disagree. `OffsetDateTime.parse` accepts `2026-10-13T07:30Z` (no seconds); `Instant.parse` of kotlinx-datetime does not, so such an event vanished from the widget. A `WidgetDataJavaTimeParityTest` now keeps the old `java.time` `eventLine` verbatim as the oracle and compares it with the new one on 38 shapes of date (with and without offset, space for the `T`, fractions, `+0200`, `24:00`, impossible dates, garbage, blank), 5 end shapes, all-day or not, 5 zones (Paris, UTC, New York, Kolkata, Auckland) and 7 days including the summer-time jumps of 2026, 3 clocks each: about 160,000 pairs. The first run found the seconds case above (fixed with a one-line normalisation for «hh:mm» followed by `Z` or an offset); the second run found nothing. `WidgetDataTest` (the behaviour of the repository) stays in `:app-chat` with `TimeZone` in place of `ZoneId`; its assertions are unchanged.

### 524.3 Not moved
The share sheet UI in `ShareActivity` (about 160 lines): it draws `ShareSheetViewModel`, which takes a `Context`; it needs a state-plus-callbacks seam, `error_no_profile` copied into `composeResources`, and a replacement for `collectAsStateWithLifecycle`, and no parity state draws it, so a move could not be shown byte-identical. iOS uses a native share extension. About 5 hours with a state for the parity test.

### 524.4 Checked
- `:app-chat:testDebugUnitTest` (all, with `WidgetDataTest` and the parity test), `:app-chat:lintDebug`; `:app-chat:recordParityShots` on `origin/main` and on this branch: byte-identical (48 states); `scripts/spec-sections.py`.

### 524.5 Not checked
- `:core:chatui` for iOS (only the JVM / Android target compiles here; `kotlin.time.Clock`, `kotlinx.datetime` and the format API are common): to compile on the Mac.
- The widgets were not drawn on a device.
