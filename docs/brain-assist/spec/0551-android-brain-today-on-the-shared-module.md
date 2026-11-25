## 551. ERI Brain for Android: Oggi on the shared module (2026-11-25, branch `refactor/brain-today-shared`)

Step 2 of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), block «Today». The Android «Oggi» (`ui/today/`, ~1,150 lines) moves to `:core:today`; Android keeps a 60-line glue file, a thin `TodayViewModel` and its date/number spelling. Android loses no function and, with the exceptions listed in 551.5, no pixel.

### 551.1 What moved
- `TodayCards.kt` (Agenda, Tasks, People, Weather, Notifications, Net worth, Health, Journal, Location) and the screen (halo, header, glass chips, adaptive staggered grid, skeleton, error state): to `:core:today` `commonMain`, package `...today.full` (`TodayFullScreen`, `AgendaSectionCard`, `TasksSectionCard`, `PeopleSectionCard`).
- The state holder: `TodayViewModel`'s logic is `TodayFullController` (same file as `TodayUi`/`TodayExtras`). It takes a scope and a `BrainServices`; the Android `TodayViewModel` is a `ViewModel` around it that adds what only Android has: the wording of a server failure (`humanMessage()`), the phone's language for «Needs you», the `onWeather` hook that keeps the forecast for the offline Assist, `preview()` for the design gallery and the parity shots.
- `Extra<T>` (loading / error / hidden tri-state) moves to `today.Extra` and is now the type of every card under the day, iOS included (`Extra.of(value)`).
- `CalendarColors` and `notificationColor` move to `today` (their two tests to `commonTest`, `TodayColorsTest`).
- Deleted from androidApp: `TodayCards.kt` (505), `NeedsYouHomeCard.kt` (85), and the 280-line body of `TodayScreen.kt` (now 70 lines of glue: `openSection`, the toast, `Inbox.unread`, `TodayLink` → `AppSection`).

### 551.2 One card, one composable
Weather, Notifications, Net worth, Health, Journal and «Needs you» existed twice (`TodayExtraCards.kt` for iOS, `TodayCards.kt` for Android). Each is now ONE composable, Android's rendering, called by both screens: `WeatherCard(Extra<Weather>)`, `NotificationsHomeCard`, `FinanceSnapshotCard`, `HealthSnapshotCard`, `JournalCard`, `LocationCard` (new for iOS, unused there until the shell offers it), and `NeedsYouCard` (it already was a superset of Android's: `NeedsYouHomeCard` is deleted). What differs per platform is a parameter, not a copy: `onOpen` null = not a link (iOS cards), `chevron` (Android's journal card is a link without the arrow).
- NOT merged: Agenda, Tasks and People. iOS reads `GET /v1/agenda/widget` (`AgendaWidgetDay`: times already formatted, `start_ts`/`end_ts`, the morning brief), Android reads `GET /v1/today` (`Today`: events with calendar and location, tasks in groups, per-section errors). Neither payload contains the other, so the three cards and the two controllers stay two (`TodayController` for iOS, `TodayFullController` for Android). Making iOS draw Android's cards needs a product/endpoint decision (have iOS call `/v1/today`, or add the groups and calendars to the widget payload); it is left open on purpose.

### 551.3 Dates and numbers: a port, not a rewrite
`java.time`, `NumberFormat` and `String.format(locale)` cannot live in `commonMain` (`PureCommonMainTest`). The cards take a `TodayFormats` (`shortWeekday`, `relativeDay`, `money`, `signedMoney`, `signedPercent`, `score`, `journalDate`); the full screen a `TodayDayFormats` (adds `longDate`, `time`, `isToday`). `CommonTodayFormats` is the pure version iOS had (resource arrays); `AndroidTodayFormats` delegates to `ItFormat`, `Money` and `fmt1`. Chosen because `ItFormat` is used by about 12 other Android screens (Calendar, Memories and Contacts are being moved by other sessions) and the output must stay byte-identical; `ItFormat`/`Money` go to `kotlinx-datetime` with the step that moves `Format.kt`. Known consequence: «72.04» is «72.0» on Android and «72» on iOS, «1.234 €» follows the device locale on Android and the app language on iOS, exactly as before.

### 551.4 Strings
`today_refresh_failed` and `today_error_title` (it) differ between Android and shared; the shared key takes Android's text. The Android copies of keys that only the deleted file used are removed from `res/` (`today_unavailable`, `today_refresh_failed`, `card_task_done`, `card_task_todo`); `card_tasks_title`, `card_tasks_more`, `card_task_done`, `card_task_todo` are new in `today_strings_screens.xml`. 15 shared keys of the iOS cards that nothing reads any more are removed (`today_weather_*`, `today_finance_*`, `today_health_*`, `today_notifications_*`, `today_journal_empty`, `needs_you_*`).

| key | Android (kept) | shared before (iOS) |
|---|---|---|
| `today_refresh_failed` | en «Refresh failed: %1$s», it «Aggiornamento non riuscito: %1$s» | «Update failed. %1$s» / «Aggiornamento non riuscito. %1$s» |
| `today_error_title` (it) | «Oggi non disponibile» | «Oggi non è disponibile» |
| journal empty | «No journal page. Two lines tonight?» | «No journal page yet. Two lines tonight?» (en only) |
| `today_task_not_updated` / `today_task_failed` | not unified: the Android toast keeps its `res` key, iOS keeps its inline line | |
| `mem_*`, `journal_voice` | not in Today, decided with Memories / Journal | |

### 551.5 Deliberate differences
See the PR description (each with before/after screenshots): 1. English «+N more» under a task group (was the Italian «altri» in every language); 2. empty journal summary falls back to the entry text (iOS's rule; Android showed an empty block); 3. the texts of 551.4 on iOS; 4. net-worth card on iOS shows «as of <date>» when the server has no 30-day change; 5. `Extra` loading skeleton / «Unavailable» line is now possible on iOS cards (the iOS controller never produces it).

### 551.6 Checked / not checked
In the PR description.
