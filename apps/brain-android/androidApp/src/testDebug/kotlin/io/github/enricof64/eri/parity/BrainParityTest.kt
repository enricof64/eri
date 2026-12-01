// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.TodayTasks
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.model.WeatherNow
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.ui.AssistViewModel
import io.github.enricof64.eri.today.Extra
import io.github.enricof64.eri.ui.HomeScreen
import io.github.enricof64.eri.today.full.TodayExtras
import io.github.enricof64.eri.today.full.TodayUi
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.brainshell.sections.AgendaView
import io.github.enricof64.eri.ui.sections.CalendarViewModel
import io.github.enricof64.eri.ui.sections.MemoriesViewModel
import io.github.enricof64.eri.ui.sections.NewsViewModel
import io.github.enricof64.eri.ui.sections.NotificationsViewModel
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.ShellTab
import io.github.enricof64.eri.brainshell.nav.SectionNav

/**
 * ERI Brain, the real Android shell (HomeScreen with its bottom bar and orb, Today, Agenda, Memorie, Altro, Notifiche; Diario has no preview hook, so it is not rendered) on
 * the same invented data the iOS app shows (`FixtureSectionsBackend` in :core:brainshell for the sections; the fake Today of the
 * iOS QA for Today). Several labels of the Android shell are Italian-only strings in code, so the English variants still show them.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h874dp-xxhdpi")
class BrainParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    @Before fun setUp() {
        SectionNav.consumeSection()
    }

    private fun shoot(state: String, tab: ShellTab = ShellTab.OGGI, section: AppSection? = null, view: AgendaView = AgendaView.DAY, detail: Boolean = false, know: String? = null, diary: String? = null, tasks: String? = null, notifState: String = "default", newsState: String? = null) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                // a Surface like every MainActivity (it sets the default content colour)
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val ctx = androidx.compose.ui.platform.LocalContext.current
                    val app = ctx.container
                    val todayVm = viewModel { TodayViewModel(app) }
                    val assistVm = viewModel { AssistViewModel(app, ctx.applicationContext) }
                    val cal = viewModel { CalendarViewModel(app) }
                    val mem = viewModel(key = "memories-") { MemoriesViewModel(app, null) }
                    val notif = viewModel { NotificationsViewModel(app, ctx.applicationContext) }
                    val news = if (newsState != null) viewModel { NewsViewModel(app, ctx.applicationContext) } else null
                    val knowledge = rememberKnowledgePreview(know)
                    val diaryCalls = rememberDiaryCallsPreview(diary)
                    if (tasks != null) TasksParity.install(app)
                    if (section != null) SectionNav.open(SectionNav.Request(section))
                    LaunchedEffect(Unit) {
                        // The screens load on their own (and fail: no profile) at unpredictable moments; keep putting the fixture
                        // back, in REAL time, until the shot is taken.
                        repeat(14) {
                            todayVm.preview(Fx.todayUi(), Fx.extras())
                            cal.preview(Fx.events(), view)
                            if (detail) cal.open(Fx.events()[1])
                            mem.preview(Fx.memories(), io.github.enricof64.eri.shared.model.MemoryFacets())
                            NotificationsFx.apply(notif, notifState)
                            if (news != null && newsState != null) NewsFx.apply(news, newsState)
                            knowledge?.invoke()
                            diaryCalls?.invoke()
                            kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { kotlinx.coroutines.delay(250) }
                        }
                    }
                    HomeScreen(Profile("sample", "Dev"), todayVm, assistVm, onProfileClick = {}, initialTab = tab)
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain", state, lang, dark)
    }

    @Test fun today() = shoot("today")
    @Test fun agenda() = shoot("agenda", ShellTab.AGENDA)
    @Test fun agendaWeek() = shoot("agenda-week", ShellTab.AGENDA, view = AgendaView.WEEK)
    @Test fun agendaDetail() = shoot("agenda-detail", ShellTab.AGENDA, detail = true)
    @Test fun agendaMonth() = shoot("agenda-month", ShellTab.AGENDA, view = AgendaView.MONTH)
    @Test fun memories() = shoot("memories", ShellTab.MEMORIE)
    @Test fun more() = shoot("more", ShellTab.ALTRO)
    @Test fun notifications() = shoot("notifications", ShellTab.ALTRO, AppSection.NOTIFICHE)

    // SPEC 603: the states of Notifiche (data in NotificationsParity.kt)
    @Test fun notificationsApprovals() = shoot("notifications-approvals", ShellTab.ALTRO, AppSection.NOTIFICHE, notifState = "approvals")
    @Test fun notificationsEmpty() = shoot("notifications-empty", ShellTab.ALTRO, AppSection.NOTIFICHE, notifState = "empty")
    @Test fun notificationsOffline() = shoot("notifications-offline", ShellTab.ALTRO, AppSection.NOTIFICHE, notifState = "offline")
    @Test fun notificationsMore() = shoot("notifications-more", ShellTab.ALTRO, AppSection.NOTIFICHE, notifState = "more")
    @Test fun notificationsExpanded() = shoot("notifications-expanded", ShellTab.ALTRO, AppSection.NOTIFICHE, notifState = "expanded")

    // SPEC 606: ERI News (data in NewsParity.kt)
    @Test fun news() = shoot("news", ShellTab.ALTRO, AppSection.NEWS, newsState = "default")
    @Test fun newsFilter() = shoot("news-filter", ShellTab.ALTRO, AppSection.NEWS, newsState = "filter")
    @Test fun newsEmpty() = shoot("news-empty", ShellTab.ALTRO, AppSection.NEWS, newsState = "empty")
    @Test fun newsEmptyFilter() = shoot("news-empty-filter", ShellTab.ALTRO, AppSection.NEWS, newsState = "empty-filter")
    @Test fun newsOffline() = shoot("news-offline", ShellTab.ALTRO, AppSection.NEWS, newsState = "offline")
    @Test fun newsOfflineEmpty() = shoot("news-offline-empty", ShellTab.ALTRO, AppSection.NEWS, newsState = "offline-empty")
    @Test fun newsNoProfile() = shoot("news-no-profile", ShellTab.ALTRO, AppSection.NEWS, newsState = "no-profile")
    @Test fun newsNewsletter() = shoot("news-newsletter", ShellTab.ALTRO, AppSection.NEWS, newsState = "newsletter")

    // SPEC 602: Contatti, Documenti, Wiki, Grafo (data in KnowledgeParity.kt)
    @Test fun contacts() = shoot("contacts", ShellTab.ALTRO, AppSection.CONTATTI, know = "contacts")
    @Test fun contactDetail() = shoot("contact-detail", ShellTab.ALTRO, AppSection.CONTATTI, know = "contact-detail")
    @Test fun files() = shoot("files", ShellTab.ALTRO, AppSection.DOCUMENTI, know = "files")
    @Test fun fileDetail() = shoot("file-detail", ShellTab.ALTRO, AppSection.DOCUMENTI, know = "file-detail")
    @Test fun wiki() = shoot("wiki", ShellTab.ALTRO, AppSection.WIKI, know = "wiki")
    @Test fun wikiFolder() = shoot("wiki-folder", ShellTab.ALTRO, AppSection.WIKI, know = "wiki-folder")
    @Test fun wikiSearch() = shoot("wiki-search", ShellTab.ALTRO, AppSection.WIKI, know = "wiki-search")
    @Test fun wikiPage() = shoot("wiki-page", ShellTab.ALTRO, AppSection.WIKI, know = "wiki-page")
    @Test fun graph() = shoot("graph", ShellTab.ALTRO, AppSection.GRAFO, know = "graph")
    @Test fun graphEntity() = shoot("graph-entity", ShellTab.ALTRO, AppSection.GRAFO, know = "graph-entity")

    // SPEC 605: the Task section of Altro
    @Test fun tasks() = shoot("tasks", ShellTab.ALTRO, AppSection.TASK, tasks = "open")

    // SPEC 604: Diario and Chiamate (data in DiaryCallsParity.kt)
    @Test fun journal() = shoot("journal", ShellTab.ALTRO, AppSection.DIARIO, diary = "journal")
    @Test fun journalVoice() = shoot("journal-voice", ShellTab.ALTRO, AppSection.DIARIO, diary = "journal-voice")
    @Test fun calls() = shoot("calls", ShellTab.ALTRO, AppSection.CHIAMATE, diary = "calls")
    @Test fun callDetail() = shoot("call-detail", ShellTab.ALTRO, AppSection.CHIAMATE, diary = "call-detail")
    @Test fun callFailed() = shoot("call-failed", ShellTab.ALTRO, AppSection.CHIAMATE, diary = "call-failed")
}

/** The iOS fixtures' data (invented), dates relative to today. */
private object Fx {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()

    fun todayUi(): TodayUi = TodayUi.Loaded(
        Today(
            date = d(0), userId = "sample",
            events = Section(listOf(CalendarEvent("e1", summary = "Team sync", start = "${d(0)}T10:00:00", end = "${d(0)}T11:00:00"))),
            tasks = Section(TodayTasks(
                overdue = listOf(BrainTask("t2", "Send the invoice", dueDate = d(-1))), dueSoon = emptyList(), openCount = 2,
                top = listOf(BrainTask("t1", "Water the plants")),
            )),
            birthdays = Section(emptyList()), reminders = Section(emptyList()),
            journal = Section(JournalEntry("j1", memory = "", metadata = JournalMetadata(date = d(0), analysis = JournalAnalysis(summary = "A quiet day.")))),
        ),
    )

    fun extras() = TodayExtras(
        weather = Extra(Weather(place = "", current = WeatherNow(temp = 18.0, feels = 18.0, code = 0, text = "Sunny", wind = 5.0), daily = emptyList()), loading = false),
        finance = Extra(loading = false, hidden = true), health = Extra(loading = false, hidden = true),
        location = Extra(loading = false, hidden = true), notifications = Extra(loading = false, hidden = true),
    )

    fun events() = listOf(
        CalendarEvent("e1", summary = "Team sync", start = "${d(0)}T10:00:00", end = "${d(0)}T11:00:00"),
        CalendarEvent("e2", summary = "Dentist", start = "${d(0)}T16:30:00", end = "${d(0)}T17:15:00", location = "Main Street"),
        CalendarEvent("e3", summary = "Library day", start = d(1), end = d(1), allDay = true),
        CalendarEvent("e4", summary = "Dinner with friends", start = "${d(3)}T19:30:00", end = "${d(3)}T22:00:00", location = "Corner restaurant"),
    )

    fun memories() = listOf(
        MemoryItem("m1", memory = "Prefers tea over coffee in the afternoon", createdAt = d(0)),
        MemoryItem("m2", memory = "The cottage key is under the blue flowerpot", createdAt = d(-5)),
        MemoryItem("m3", memory = "Sam's birthday is in March; likes board games", createdAt = d(-30)),
        MemoryItem("m4", memory = "Library books are due every second Thursday", createdAt = d(-9)),
    )

}

/** The real Application, with WorkManager ready first: Robolectric starts content providers (androidx.startup) after onCreate. */
class ParityBrainApplication : io.github.enricof64.eri.BrainApplication() {
    override fun onCreate() {
        try { androidx.work.WorkManager.initialize(this, androidx.work.Configuration.Builder().build()) } catch (_: IllegalStateException) { }
        super.onCreate()
    }
}
