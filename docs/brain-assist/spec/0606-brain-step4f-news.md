## 606. ERI Brain for Android: ERI News on `:core:brainshell` (2026-11-26, branches `refactor/brain-step4f-news`, then `refactor/brain-step4f-news-screen`)

Step 4, part F, of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 520, 550-552, 562 and 601-604. Same method, but the section is the biggest one left (about 860 lines of screen, 470 of feed, 300 of design, plus the widget that reads the same feed), so it goes in two pull requests, in this order: **1** the feed, its rules and its controller (this file, 606.1-606.4); **2** the screen (606.5, added by the second PR). Android does not change by a pixel in either.

### 606.1 Where it lives
- **`:core:brainshell`, package `brainshell.news`**, not a new `:core:news`: the controller and (in PR 2) the screen need the shell's `Load`, error kinds and resources, and a module with two files in it would only add a Gradle edge. The module got the `kotlinx-serialization` plugin for the snapshot of the feed, which is stored as JSON.
- **Moved from `androidApp/.../news/NewsFeed.kt`**: `NewsKv`, `NewsAction` (with `fromWire`), `NewsSnapshot`, `PendingNewsAction`, `NewsRemote`, `NewsView` (the pure rules: visible, grouped, filter choices, editions, topic groups) and `NewsFeedRepository` (cache, load, the queue of actions, the subtopics). `java.time` is gone from them: `LocalTime` is `kotlinx.datetime.LocalTime`, the «HH:mm» of an edition is parsed by hand (two digits each, as the old strict pattern did), `minutesUntil` counts in nanoseconds so it truncates exactly as `ChronoUnit.MINUTES.between` did, and the clock is `kotlin.time.Clock`.
- **Stays in `androidApp/.../news/`**: `NewsLayout` (the widget's breakpoints), `NewsDesign` and the tokens (PR 2), `Briefing*` (see 606.4), `NewsAndroid` (SharedPreferences, WorkManager, the thumbnails, the Custom Tab) and the widget itself. They import the moved types, and convert `java.time.LocalTime` with `toKotlinLocalTime()` where they call the rules.
- The `NewsAction` of iOS's light `NewsSection` was the same four values: there is one now.

### 606.2 The controller
`NewsController` is Android's `NewsViewModel` without the `ViewModel`: `start`, `reset`, `load(force, refreshServer)`, `setFilter`, `open`, `feedback`, `saveTopics`, `preview`, one `StateFlow<NewsUi>` (`snapshot`, `filter`, `refreshing`, `note`). The scope is the host's. The cached feed and the saved filter are what it starts from; a forced load that cannot reach the server keeps the copy and says `OFFLINE`.
- **Notes, not sentences**: the controller says `NewsNote` (`UP`, `DOWN`, `LESS`, `OFFLINE`, `TOPICS_ERROR`); the screen puts them in words. Android's screen still says them in Italian, as before.
- **`NewsHooks`, the platform's part, all optional**: `loaded` (a fresh successful load: Android syncs the thumbnails and schedules the editions), `changed` (Android redraws the widgets), `flushSoon` (Android schedules the job that sends the queued actions), `openUrl` (Custom Tab, or the system for a non-web address).
- `androidApp`: `NewsViewModel` keeps its name, constructor and a `preview(snapshot, filter)`; it holds the controller with those four hooks. `NewsWork.refreshNow` (the worker's path) and the controller share `NewsWork.afterLoad`.

### 606.3 Differences, on purpose (PR 1)
None visible. The thumbnails, the widget, the jobs and the strings are untouched.

### 606.4 Not moved, and why
- **«Briefing»** is the widget's agenda block (`BriefingRepository`, `BriefingView`, `WidgetViewRule`): it is not a state of the News screen, so it is not part of this step. It stays with the widget; it only imports `NewsKv` from the new place. The parity shots of the screen do not have a briefing state for that reason.
- `NewsDesign` and `NewsPalette` still return Italian sentences (the widget reads them); they become resources in PR 2, with the screen.

### 606.5 Checked (PR 1)
- `:core:brainshell:testDebugUnitTest` with `NewsFeedTest` (moved, 502 lines, `java.time` replaced) and the new `NewsControllerTest`; `:androidApp:testDebugUnitTest`; `:androidApp:recordParityShots` on the commit before (`6ec20251`, which adds the preview hook and eight states of News; two of them turned out weaker than their names, and part 2 replaces them before its own «before»: «empty section» still has a story in it, and the newsletter footer is below the fold, so that shot equals the plain feed) and after.
- iOS klibs on Linux for the touched module.
- `scripts/spec-sections.py`.
