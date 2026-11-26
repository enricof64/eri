## 606. ERI Brain for Android: ERI News on `:core:brainshell` (2026-11-26, branches `refactor/brain-step4f-news`, then `refactor/brain-step4f-news-screen`)

Step 4, part F, of the `androidApp` code-sharing plan (`_plans/audit-androidapp-20261125.md`), after 520, 550-552, 562 and 601-604. Same method, but the section is the biggest one left (about 860 lines of screen, 470 of feed, 300 of design, plus the widget that reads the same feed), so it goes in two pull requests, in this order: **1** the feed, its rules and its controller (this file, 606.1-606.4); **2** the screen (606.5, added by the second PR). Android keeps its layout in both (its Italian shots are byte-identical; the English ones change on purpose, see 606.7).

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

### 606.6 The screen (PR 2)
- **`NewsScreen`** (`:core:brainshell` `sections/NewsScreen.kt`): Android's layout verbatim: the header (orb, «ERI News», the edition line with «updated 2 min ago» and «offline»), the refresh button, the section chips with «For you» first and «Sub-topics…» (the dialog) inside a section, pull to refresh, the top story as a card with its 2:1 picture, topic and section labels, the list rows with the 72 dp thumbnail, the «⋯» / long-press menu (Open, like, not for me, less like this), the line of the latest newsletter with «Read», the empty, no-profile and offline states, and the one-line notes.
- **Slots**: `image(id, wide): ImageBitmap?` (Android: the thumbnails on disk, decoded on `Dispatchers.IO` by Android's lambda; iOS: `NewsImages`, the session cache that was already there) and `onOpenEdition(conversationId)`; `refreshOnOpen` (iOS reloads each time the section opens). Opening a story, the queue of actions, the thumbnails and the jobs are the controller's hooks (606.2).
- **`NewsDesign`** (the tokens, the palette and the pure layout: `page`, `sectionLabels`, `badge`, `sectionTone`, `topicLabels`, `digestCount`) moved to the same package; `topicLabels` says a topic or «the rest» (`TopicLabel`) instead of «ALTRO IN …», and `NewsView.age` says Now / Minutes / Hours / Yesterday / Days: the words are the screen's (resources) or the widget's.
- **The widget keeps its sentences** in `androidApp` as `NewsText` (the old Italian-only `NewsDesign.meta`, `subtitle`, `footer`, `newsletterTitle`, `updatedAgo`, the chip layout of Glance); it reads the shared rules for everything else.
- **`androidApp`**: `NewsScreen.kt` goes from 861 lines (PR 1 took it to 820) to 61: the view model (same name, constructor and `preview`) and the two slots.
- **iOS**: `BrainShell` draws the shared screen over a `NewsFeedRepository` on `SectionsNewsRemote` (a new adapter over the `SectionsBackend`, which gains `newsRefresh` and `newsSetSubtopics`) and the shell's preferences (`StorageNewsKv`; in memory when there are none). `NewsSection`, `NewsRules` (but the http(s)-only guard, now in the `openUrl` hook), `NewsImage`, `SectionsBackend.newsRead` and the iOS-only keys (`sec_news_all`, `sec_news_empty`, `news_like`, `news_dislike`, `news_featured`, `news_msg_*`, `news_feedback_failed`, `news_edition_last`, `news_newsletter_hint`) are gone.
- **Strings**: 35 keys `nw_*` in it and en (the Italian is the literal of the old screen, character for character), `news_topics_error` moved with `move_strings_to_shared.py --also`; the `NewsScreen.kt` lines are out of `i18n-baseline.txt`.

### 606.7 Differences, on purpose (PR 2)
1. **English**: the screen was Italian-only; it now follows the app language, so the English shots change (they showed Italian). The Italian shots are byte-identical.
2. **iOS gets Android's screen**: the grouped order of the sections (priority sections first, then the server's order) instead of «priority, then rank», the section chips with «For you», the top story whether or not it has a picture, the topics of a section and their dialog, the edition line, the newsletter line with «Read» (it opens the conversation through the router). A tap marks the story read at once and the server hears about it later (a queue kept in the preferences), as on Android.
3. **iOS loses** the card with the latest newsletter's «Il punto» lines (Android never had it; the line with «Read» replaces it); the «⋯» menu always offers Open (as Android's), and an address that is not http(s) is simply not opened (the guard the old iOS section had).
4. A story with an empty address opens its first source's (it opened nothing); the sub-topics dialog starts from the feed on screen, not from a second read of the cache.
5. «Altro», the name of the section of a story that has none, stays Italian in the data (it is a key of the chips); a follow-up can name it from resources.

### 606.8 Checked (PR 2)
- Parity: `01cfd101` (the «before», test-only: two states fixed, see 606.5) vs this branch: 144 PNG, **128 byte-identical** (everything but News in English) and the 16 English News shots changed on purpose (606.7 point 1; looked at by eye: «For you», «TOP STORY», «updated just now», «3 sources», «The newsletter is ready · 1 story»). All 16 Italian News shots are identical.
- `:core:brainshell:testDebugUnitTest` (159, with `NewsDesignTest` and `NewsFeedTest` age tests moved or added), `:androidApp:testDebugUnitTest`, `:core:brainshell:lintDebug`, `:androidApp:lintDebug`.
- iOS klibs on Linux: `:core:brainshell:compileKotlinIosSimulatorArm64`, `compileKotlinIosArm64`, `compileTestKotlinIosSimulatorArm64`, `:app-ios-brain:compileKotlinIosSimulatorArm64`, `compileKotlinIosArm64`.

### 606.9 Not checked
- No emulator or device: a story opened in the Custom Tab, the long-press, the pull to refresh, the sub-topics dialog with a keyboard, the thumbnails on disk, the widget redrawn after a feedback.
- iOS is not linked or run (no Mac): the screen on an iPhone, the pictures through `NewsImages`, the queue of actions in the preferences, the newsletter line through the router.

### 606.10 Not moved
- **Briefing** (606.4) and the widget (Glance, WorkManager, the jobs) stay in `androidApp`. `NewsText`, the widget's Italian sentences, stay too.
- `NewsThumbs` (the thumbnail files, `BitmapFactory`) is the Android slot's implementation.
