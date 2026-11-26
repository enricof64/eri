## 627. ERI Brain for Android: the widget's Briefing on `:core:brainshell` (2026-11-26, branch `refactor/brain-briefing-shared`)

The «Briefing» (the agenda block of the «ERI Brain» widget: SPEC 177) was left in `androidApp` by SPEC 606.4 because it is not a state of the News screen. It has no Android in it either (a cache, a fetch rule, a redraw rule, a view rule), so it moves; the widget, the jobs and the strings stay.

### 627.1 What moved
- **`androidApp/.../news/Briefing.kt` (223 lines) → `:core:brainshell`, package `brainshell.briefing`**: `BriefingSnapshot`, `BriefingRemote`, `BriefingRepository`, `BriefingView` (upcoming, ended, next, running, labels, counts, date title, greeting, `isEmpty`, `viewKey`, quiet hours), `WidgetView`, `WidgetViewRule`, `WidgetViewStore`.
- **`java.time` → `kotlinx-datetime`, mechanically**: `ZoneId` is `TimeZone` (default `TimeZone.currentSystemDefault()`), `LocalTime`/`LocalDate` are kotlinx's (`LocalTime(5, 0)`, `t >= from && t < to` for `isBefore`), the weekday is `dayOfWeek.ordinal` (Monday first, as `value - 1`), the month `monthNumber - 1`, the start of the morning `date.atTime(from).toInstant(zone)`, the clock `kotlin.time.Clock` (as 606). Words and rules are untouched (the sentences stay Italian, as in the widget).
- **`BriefingTest` (208 lines) → `:core:brainshell` `commonTest`**, same tests on `kotlinx.datetime` (it runs on the JVM and on Kotlin/Native). Its one test of a News sentence (`newsletterTitle`, `NewsText`, which is Android's) moved to `NewsTextTest` in `androidApp`.
- **Stays in `androidApp`**: `BriefingAndroid.kt` (`ApiBriefingRemote`, `BriefingWork`, the worker: WorkManager, the push, the profile), `BrainWidgetSections`, `NewsWidget` (Glance). They import the shared types and convert `java.time.LocalTime.now()` with `toKotlinLocalTime()` where they call `greeting` and `quietHours`.

### 627.2 Parity state «briefing»
The parity suite (`recordParityShots`) draws screens; the Briefing is a Glance widget, so it had no state (606.4). `WidgetParityTest` composes the 2×2 widget in Briefing view with `GlanceRemoteViews`, inflates the RemoteViews and draws them like a launcher: states `widget-briefing` (events, tasks, birthday, reminder) and `widget-briefing-free` (nothing on the agenda, tasks and a reminder), light/dark, en/it, written next to the Brain shots. The medium and large widgets show the Briefing in a list that a launcher fills through a service, so they have no still image. Two things follow the clock: the greeting (the hour of the run) and the `BrainContent` visibility (made `internal` for the test; no change of behaviour).

### 627.3 Differences, on purpose
None. Dates, labels, the morning window, the redraw key and the cache are the same values (the test of 625.1 is the old one, on the new types).

### 627.4 Checked
- `:core:brainshell:testDebugUnitTest` (`BriefingTest`, 9 tests on `kotlinx.datetime`), `:androidApp:testDebugUnitTest` (with `NoHardCodedStringsTest`: the ten Italian literals of `Briefing.kt` left `i18n-baseline.txt`, they are in the shared module now), iOS klibs on Linux (`:core:brainshell:compileKotlinIosSimulatorArm64`, `compileTestKotlinIosSimulatorArm64`, `:app-ios-brain:compileKotlinIosSimulatorArm64`).
- Parity: `origin/main` vs this branch, `:androidApp:recordParityShots`: of the 192 shots the branch writes, 184 also exist on main: 180 are identical files, the 4 `agenda-week` differ (they follow the clock, ignored as always) and the 8 `widget-briefing*` are new. Main's run also had `work-*` shots that this branch's base does not (main moved while the branch was open): not a difference of the code.
- The two `widget-briefing` states looked at by eye (light/dark, en/it): the orb, the greeting, the next appointment with its time, the counts.

### 627.5 Not checked
- A device or the launcher: the widget was inflated by Robolectric, not by a home screen; WorkManager's periodic fetch, the «today changed» push and the redraw on change are Android's and unchanged, but not run here.
- The shared types are compiled for iOS, but nothing on iOS uses them yet (there is no widget on iOS).
- The greeting in the shot follows the hour of the run.
