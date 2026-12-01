// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.parity

import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Modifier
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.lifecycle.viewmodel.compose.viewModel
import io.github.enricof64.eri.container
import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetReminder
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.shared.model.Birthday
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.CurrentLocation
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceChange
import io.github.enricof64.eri.shared.model.FinancePoint
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
import io.github.enricof64.eri.shared.model.Reminder
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.TodayTasks
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.model.WeatherDay
import io.github.enricof64.eri.shared.model.WeatherNow
import io.github.enricof64.eri.shared.needsyou.NeedsYou
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.today.TodayBackend
import io.github.enricof64.eri.today.TodayController
import io.github.enricof64.eri.today.Extra
import io.github.enricof64.eri.today.full.TodayExtras
import io.github.enricof64.eri.today.full.TodayUi
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate

/**
 * SPEC 551 guard: the whole of «Oggi» with EVERY card filled (the standard `BrainParityTest` hides finance, health, location,
 * notifications and has no forecast, birthdays or needs-you), on a tall viewport so nothing is below the fold:
 *  - `android-*`: Android's screen (the `TodayScreen(vm)` of androidApp);
 *  - `shared-*`: the screen iOS draws (`io.github.enricof64.eri.today.TodayScreen(TodayController)`), same data shape, rendered on the JVM.
 * Recorded before and after the change; any pixel difference has to be listed as a deliberate difference.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = ParityBrainApplication::class, qualifiers = "w402dp-h2600dp-xxhdpi")
class TodayFullParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun android(state: String, ui: () -> TodayUi, extras: () -> TodayExtras, frozen: Boolean = true) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val app = androidx.compose.ui.platform.LocalContext.current.container
                    val vm = viewModel { TodayViewModel(app) }
                    if (frozen) LaunchedEffect(Unit) {
                        repeat(14) {
                            vm.preview(ui(), extras())
                            kotlinx.coroutines.withContext(Dispatchers.IO) { kotlinx.coroutines.delay(250) }
                        }
                    }
                    io.github.enricof64.eri.ui.today.TodayScreen(vm, "Dev", Modifier.fillMaxSize())
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain-today", "android-$state", lang, dark)
    }

    @Test fun androidFull() = android("full", { TodayFx.ui() }, { TodayFx.extras() })
    @Test fun androidSparse() = android("sparse", { TodayFx.uiSparse() }, { TodayFx.extrasSparse() })
    @Test fun androidLoading() = android("loading", { TodayUi.Loading }, { TodayExtras() })
    /** No profile: the load fails by itself, whichever way (access denied or unavailable). */
    @Test fun androidFailed() = android("failed", { TodayUi.Loading }, { TodayExtras() }, frozen = false)

    @Test fun sharedFull() = shared("full", TodayFx.backend(sparse = false))
    @Test fun sharedSparse() = shared("sparse", TodayFx.backend(sparse = true))

    private fun shared(state: String, backend: TodayBackend) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    val controller = androidx.compose.runtime.remember { TodayController(backend, CoroutineScope(SupervisorJob() + Dispatchers.Default)) }
                    io.github.enricof64.eri.today.TodayScreen(controller, "Dev", onOpenConversation = {}, unread = 2, modifier = Modifier.fillMaxSize())
                }
            }
        }
        Thread.sleep(3200)
        Parity.shoot(rule, "brain-today", "shared-$state", lang, dark)
    }
}

/** Invented data that fills every card; dates relative to today. */
private object TodayFx {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()
    private val nowS = System.currentTimeMillis() / 1000.0

    fun ui(): TodayUi = TodayUi.Loaded(
        Today(
            date = d(0), userId = "sample",
            events = Section(listOf(
                CalendarEvent("e1", "Family", "Team sync", "${d(0)}T10:00:00", "${d(0)}T11:00:00"),
                CalendarEvent("e2", "Work", "Dentist with a very long title that has to be cut after two lines of text on the phone", "${d(0)}T16:30:00", "${d(0)}T17:15:00", location = "Main Street"),
                CalendarEvent("e3", "Personal", "Library day", d(0), d(0), allDay = true),
                CalendarEvent("e4", null, "Tomorrow lunch", "${d(1)}T12:30:00", "${d(1)}T13:30:00"),
                CalendarEvent("e5", "Family", "Trip", "${d(3)}T08:00:00", "${d(3)}T09:00:00"),
                CalendarEvent("e6", "Work", "Last week", "${d(-2)}T08:00:00", "${d(-2)}T09:00:00"),
            )),
            tasks = Section(TodayTasks(
                overdue = listOf(BrainTask("t1", "Send the invoice", dueDate = d(-1)), BrainTask("t2", "Call the plumber", dueDate = d(-8))),
                dueSoon = listOf(BrainTask("t3", "Book the dentist", dueDate = d(2)), BrainTask("t4", "Renew the passport", dueDate = d(0)), BrainTask("t5", "Old", dueDate = "0001-01-01")),
                openCount = 12,
                top = (1..8).map { BrainTask("p$it", "Someday task $it") },
            )),
            birthdays = Section(listOf(Birthday("b1", name = "Sam Rossi", age = 41), Birthday("b2", firstName = "Alex"), Birthday("b3"))),
            reminders = Section(listOf(Reminder("r1", "Call Mom", d(0), contactName = "Mom"), Reminder("r2", "Pay the rent", d(5)), Reminder("r3", "Ancient", d(-30)))),
            journal = Section(JournalEntry("j1", memory = "raw text", metadata = JournalMetadata(date = d(-1), analysis = JournalAnalysis(summary = "A quiet day by the lake, a long walk and dinner with friends. ".repeat(6), mood = "calm")))),
        ),
    )

    fun extras() = TodayExtras(
        weather = Extra(Weather(place = "Lyon", current = WeatherNow(temp = -0.5, feels = -3.4, code = 71, text = "light snow", wind = 12.6, isDay = false),
            daily = listOf(
                WeatherDay(d(0), 71, "snow", -4.2, 1.5, 80), WeatherDay(d(1), 3, "cloud", 0.4, 6.5, 10),
                WeatherDay(d(2), 95, "storm", 3.0, 9.9, 55), WeatherDay(d(3), 0, "sun", 2.0, 12.0, null), WeatherDay(d(4), 0, "sun", 2.0, 12.0, 90),
            )), loading = false),
        finance = Extra(Finance(total = 1234567.89, asOf = d(-1), history = listOf(100.0, 101.0, 99.5, 103.0, 110.0).mapIndexed { i, v -> FinancePoint(d(i - 5L), v) },
            change30d = FinanceChange(d(-30), delta = -2345.6, pct = -1.26)), loading = false),
        health = Extra(Health(latest = mapOf(
            "recovery" to HealthScore(72.04), "sleep" to HealthScore(88.0), "strain" to HealthScore(14.55))), loading = false),
        location = Extra(CurrentLocation(found = true, lat = 12.3456, lon = 7.8901, place = "Lyon, France", ageHuman = "12 min ago"), loading = false), // privacy-guard: allow (invented point)
        notifications = Extra(InboxPage(listOf(
            InboxNotification("n1", "briefing", "Morning brief", "A quiet day: one meeting, two tasks.", createdAt = nowS - 3600),
            InboxNotification("n2", "reminder", "Water the plants", "", createdAt = nowS - 7200),
            InboxNotification("n3", "alert", "", "Backup finished with a warning, one folder was skipped for no reason at all.", createdAt = nowS - 90000),
            InboxNotification("n4", "message", "New message from Sam", "Are we still on for Friday?", createdAt = nowS - 180000, read = true),
        ), unread = 3), loading = false),
        needsYou = Extra(NeedsYou(count = 9, items = listOf(
            NeedsYouItem("a1", "approval", "Approve the transfer", severity = "warning"), NeedsYouItem("a2", "question", "Which hotel should I book for the long weekend in the mountains?"),
            NeedsYouItem("a3", "approval", "Allow the new device"), NeedsYouItem("a4", "approval", "Fourth"), NeedsYouItem("a5", "approval", "Fifth"),
        ), degraded = listOf("mail")), loading = false),
    )

    fun uiSparse(): TodayUi = TodayUi.Loaded(
        Today(d(0), "sample", Section(null, "calendar down"), Section(TodayTasks(openCount = 0)), Section(emptyList(), "contacts down"), Section(emptyList()), Section(null)),
        refreshError = "no network",
    )

    fun extrasSparse() = TodayExtras(
        weather = Extra(null, "timeout", loading = false),
        finance = Extra(Finance(total = 980.0, asOf = d(-3)), loading = false),
        health = Extra(Health(), loading = false),
        location = Extra(loading = true),
        notifications = Extra(InboxPage(emptyList()), loading = false),
        needsYou = Extra(loading = false, hidden = true),
    )

    // ── the shared (iOS) screen's backend, same story ──
    fun backend(sparse: Boolean) = object : TodayBackend {
        private val nowT = System.currentTimeMillis() / 1000
        override suspend fun day() = if (sparse) AgendaWidgetDay(date = d(0), errors = listOf("events")) else AgendaWidgetDay(
            date = d(0),
            events = listOf(
                AgendaWidgetEvent("e1", "Team sync", null, false, "10:00", "11:00", nowT + 3600, nowT + 7200),
                AgendaWidgetEvent("e2", "Dentist", "Main Street", false, "16:30", "17:15", nowT + 9000, nowT + 12000),
                AgendaWidgetEvent("e3", "Library day", null, true, null, null, 0, 0),
                AgendaWidgetEvent("e4", "Done", null, false, "07:00", "08:00", nowT - 20000, nowT - 18000),
            ),
            tasks = listOf(AgendaWidgetTask("t1", "Send the invoice", true, null), AgendaWidgetTask("t2", "Water the plants", false, "18:00")),
            tasksMore = 3,
            birthdays = listOf(AgendaWidgetBirthday("b1", "Sam", 41), AgendaWidgetBirthday("b2", "Alex")),
            reminders = listOf(AgendaWidgetReminder("r1", "Call Mom")),
            weather = "Sunny, 18", summary = "A quiet day: one meeting, two tasks.", conversationId = "c1",
        )
        override suspend fun setTaskDone(id: String, done: Boolean) {}
        override suspend fun weather() = if (sparse) null else extras().weather.value
        override suspend fun notifications() = if (sparse) InboxPage(emptyList()) else extras().notifications.value
        override suspend fun journal() = if (sparse) null else (ui() as TodayUi.Loaded).today.journal.value
        override suspend fun finance() = if (sparse) extrasSparse().finance.value else extras().finance.value
        override suspend fun health() = if (sparse) extrasSparse().health.value else extras().health.value
        override suspend fun needsYou() = if (sparse) null else extras().needsYou.value
    }
}
