package io.github.enricof64.eri.tasks.parity

import io.github.enricof64.eri.tasks.screens.PlanState
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.test.junit4.createComposeRule
import io.github.enricof64.eri.tasks.R
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Reminder
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.Due
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.toKotlinTimeZone
import io.github.enricof64.eri.tasks.ui.PlanCard
import io.github.enricof64.eri.tasks.ui.QuickAddBar
import io.github.enricof64.eri.tasks.ui.QuickTarget
import io.github.enricof64.eri.tasks.ui.TaskListActions
import io.github.enricof64.eri.tasks.ui.TaskListScreen
import io.github.enricof64.eri.tasks.ui.TaskSheet
import io.github.enricof64.eri.tasks.ui.TasksUi
import io.github.enricof64.eri.tasks.ui.listDot
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.ParameterizedRobolectricTestRunner
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import java.time.LocalDate
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/**
 * ERI Task, real Android screens (TaskListScreen, QuickAddBar, TaskSheet) on the SAME invented data the iOS app seeds with
 * `-eriDevFixture` (mirror of `app-ios-task/.../TaskFixture.kt`: that file is iosMain-reachable only, so it is copied here;
 * keep them in step). Titles and subtitle are built like `TasksHome` does, from the app's string resources.
 */
@RunWith(ParameterizedRobolectricTestRunner::class)
@GraphicsMode(GraphicsMode.Mode.NATIVE)
@Config(sdk = [34], application = android.app.Application::class, qualifiers = "w402dp-h874dp-xxhdpi")
class TasksParityTest(private val lang: String, private val dark: Boolean) {
    companion object {
        @JvmStatic @ParameterizedRobolectricTestRunner.Parameters(name = "{0}-dark={1}")
        fun params() = Parity.variants
    }

    val rule = createComposeRule()
    @get:Rule val chain: org.junit.rules.RuleChain = org.junit.rules.RuleChain.outerRule(Parity.env(lang, dark)).around(rule)

    private fun shoot(state: String, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                // a Surface like every MainActivity (it sets the default content colour)
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { content() }
            }
        }
        Parity.shoot(rule, "tasks", state, lang, dark)
    }

    @Test fun today() = shoot("today") { Screen(BoardView.Today) }
    @Test fun upcoming() = shoot("upcoming") { Screen(BoardView.Upcoming) }
    @Test fun inbox() = shoot("inbox") { Screen(BoardView.Inbox) }
    @Test fun done() = shoot("done") { Screen(BoardView.Completed) }
    @Test fun quickAdd() = shoot("quick-add") { Screen(BoardView.Today, draft = "buy milk tomorrow") }

    @OptIn(ExperimentalMaterial3Api::class)
    @Test fun editor() = shoot("editor") {
        Screen(BoardView.Today)
        val t = Fx.tasks.first { it.fields.title == "Call the dentist" }
        TaskSheet(t, emptyList(), Fx.lists.first { it.id == t.listId }, null,
            onDismiss = {}, onToggle = {}, onAddSub = {}, onSnooze = {}, onEdit = {}, splitting = false, onSplit = {})
    }
}

private val noop = TaskListActions({}, {}, {}, { _, _ -> })

@Composable
private fun Screen(view: BoardView, draft: String = "") {
    val ui = Fx.ui(view)
    val title = when (view) {
        BoardView.Inbox -> stringResource(R.string.view_inbox)
        BoardView.Today -> stringResource(R.string.view_today)
        BoardView.Upcoming -> stringResource(R.string.view_upcoming)
        BoardView.Completed -> stringResource(R.string.view_completed)
        else -> ""
    }
    // as TasksHome.viewSubtitle: open tasks, except Completed which counts every row
    val n = ui.rows.count { it is io.github.enricof64.eri.tasks.domain.BoardRow.Item && (view == BoardView.Completed || !it.task.fields.done) }
    val locale = androidx.compose.ui.platform.LocalConfiguration.current.locales[0] ?: Locale.ROOT
    val subtitle = if (view == BoardView.Today) {
        val day = Fx.today.format(DateTimeFormatter.ofPattern("EEEE d MMMM", locale)).replaceFirstChar { it.titlecase(locale) }
        stringResource(R.string.today_subtitle, day, ui.progress.first, ui.progress.second)
    } else pluralStringResource(R.plurals.task_count, n, n)
    val (d, tot) = ui.progress
    Box(Modifier.fillMaxSize()) {
        TaskListScreen(ui, title, subtitle, if (view == BoardView.Today && tot > 0) d.toFloat() / tot else null, null, false, "",
            {}, {}, {}, noop,
            header = if (view != BoardView.Today) null else {
                { item { PlanCard(PlanState(), ui.counts["overdue"] ?: 0, (ui.counts["today"] ?: 0) - (ui.counts["overdue"] ?: 0), "ERI", {}, {}, {}) } }
            })
        val q = if (draft.isBlank()) null else NaturalQuickAdd.parse(draft, Fx.nowK, Fx.tz, Fx.lists.map { it.name })
        val target = Fx.lists.first { it.id == "inbox" }.let { QuickTarget(it.name, listDot(it)) }.takeIf { q != null }
        QuickAddBar(draft, q, target, stringResource(R.string.quick_hint), OrbMode.IDLE, {}, {}, {}, null, Modifier.align(Alignment.BottomCenter))
    }
}

/** Mirror of the iOS `TaskFixture` (invented data), anchored to the real clock like the iOS one. */
private object Fx {
    val zone: ZoneId = ZoneId.systemDefault()
    val now: ZonedDateTime = ZonedDateTime.now(zone).withHour(9).withMinute(12)
    val nowK = kotlin.time.Instant.fromEpochMilliseconds(now.toInstant().toEpochMilli())
    val tz = zone.toKotlinTimeZone()
    val today: LocalDate = now.toLocalDate()
    val lists = listOf(LocalList("inbox", "Inbox"), LocalList("home", "Home"), LocalList("work", "Studio"))
    private var n = 0
    private fun put(list: String, title: String, day: Long? = null, time: String? = null, prio: Int = 0, done: Boolean = false,
                    parent: String? = null, uid: String? = null, rrule: String? = null, labels: List<String> = emptyList(),
                    reminders: List<Reminder> = emptyList(), completedDay: Long? = null): LocalTask {
        n++
        val due = day?.let { d ->
            val date = today.plusDays(d)
            if (time != null) Due.At(date.atTime(LocalTime.parse(time)).atZone(zone)).wire() else date.toString()
        }
        return LocalTask("l$n", list, uid ?: "u$n",
            TaskFields(title, due = due, priority = prio, done = done, parentUid = parent, rrule = rrule, labels = labels, reminders = reminders,
                completedAt = completedDay?.let { today.plusDays(it).toString() }),
            remoteId = "r$n", ref = "a1b2c$n")
    }

    val tasks: List<LocalTask> = listOf(
        put("inbox", "Call the plumber", -2, prio = 3),
        put("inbox", "Pay the electricity bill", 0, prio = 2),
        put("home", "Water the plants", 0, rrule = "FREQ=WEEKLY;BYDAY=MO,TH"),
        put("home", "Plan the weekend trip", 0, uid = "trip"),
        put("home", "Book the train", 0, parent = "trip"),
        put("home", "Pack the bags", 0, parent = "trip", done = true),
        put("work", "Prepare the quarterly slides", 2, prio = 1),
        put("work", "Review the budget draft", 5),
        put("inbox", "Renew the library card"),
        put("home", "Call the dentist", 1, "15:00", labels = listOf("health"), reminders = listOf(Reminder(beforeMin = 30))),
        put("inbox", "Order new running shoes", done = true, completedDay = -1),
    )

    fun ui(view: BoardView): TasksUi = TasksUi(
        view = view, lists = lists, defaultListId = "inbox", loaded = true, me = null,
        rows = TaskBoard.rows(view, tasks, "inbox", nowK, tz, null, doneToday = true, emptyDays = true, nestDated = false),
        counts = TaskBoard.counts(tasks, "inbox", nowK, tz, null),
        progress = TaskBoard.todayProgress(tasks, emptySet(), nowK, tz, null),
        backend = "caldav",
    )
}
