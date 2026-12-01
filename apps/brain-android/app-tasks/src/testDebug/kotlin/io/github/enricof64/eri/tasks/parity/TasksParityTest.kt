// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.parity

import io.github.enricof64.eri.tasks.screens.PlanCard
import io.github.enricof64.eri.tasks.screens.MemberAvatars
import io.github.enricof64.eri.tasks.screens.attributionLine
import io.github.enricof64.eri.tasks.screens.RoundCheck
import io.github.enricof64.eri.tasks.screens.SquareCheck
import io.github.enricof64.eri.tasks.screens.listDot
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
import io.github.enricof64.eri.tasks.domain.Dues
import kotlinx.datetime.toKotlinLocalDate
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.toKotlinTimeZone
import io.github.enricof64.eri.tasks.screens.TasksDrawer
import io.github.enricof64.eri.tasks.screens.SyncDot
import io.github.enricof64.eri.tasks.screens.ShoppingContent
import io.github.enricof64.eri.tasks.screens.WorkListScreen
import io.github.enricof64.eri.tasks.screens.NewListDialog
import io.github.enricof64.eri.tasks.screens.EditListDialog
import io.github.enricof64.eri.tasks.screens.DeleteListDialog
import io.github.enricof64.eri.tasks.screens.PlanPhase
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.Text
import io.github.enricof64.eri.tasks.screens.QuickAddBar
import io.github.enricof64.eri.tasks.screens.QuickTarget
import io.github.enricof64.eri.tasks.screens.TaskListActions
import io.github.enricof64.eri.tasks.screens.TaskListScreen
import io.github.enricof64.eri.tasks.screens.TaskSheet
import io.github.enricof64.eri.tasks.ui.TasksUi
import io.github.enricof64.eri.tasks.screens.homeSubtitle
import io.github.enricof64.eri.tasks.screens.PermissionHint
import io.github.enricof64.eri.tasks.screens.TaskEditorContent
import io.github.enricof64.eri.tasks.screens.TaskSettingsContent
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

    private fun shoot(state: String, screen: Boolean = false, content: @Composable () -> Unit) {
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                // a Surface like every MainActivity (it sets the default content colour)
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) { content() }
            }
        }
        if (screen) Parity.shootScreen(rule, "tasks", state, lang, dark) else Parity.shoot(rule, "tasks", state, lang, dark)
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
        TaskSheet(t, emptyList(), Fx.lists.first { it.id == t.listId }, sheetToday(), sheetZone(), sheetLate(t),
            onDismiss = {}, onToggle = {}, onAddSub = {}, onSnooze = {}, onEdit = {}, splitting = false, onSplit = {}, me = null)
    }

    // ---- states added for SPEC 509 (before/after of the screens that move to :core:tasks) ----

    @Test fun drawer() = shoot("drawer") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            TasksDrawer(Fx.ui(BoardView.Today), "ERI Task", true, 4, false, true, "Synced with Nextcloud", SyncDot.OK,
                {}, {}, {}, {}, {}, {}, workCount = 3, work = false, onWork = {})
        }
    }

    @Test fun drawerShopping() = shoot("drawer-shopping") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            TasksDrawer(Fx.ui(BoardView.InList("home")), "ERI Task", true, 0, true, false, "Offline", SyncDot.OFFLINE,
                {}, {}, {}, {}, {}, {}, workCount = null, work = false, onWork = {})
        }
    }

    @Test fun shopping() = shoot("shopping") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) { ShoppingContent(Fx.shop, true, {}, {}, {}, {}, {}, {}) }
    }

    @Test fun shoppingOffline() = shoot("shopping-offline") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) { ShoppingContent(Fx.shop.copy(pending = 2), false, {}, {}, {}, {}, {}, {}) }
    }

    @Test fun work() = shoot("work") { WorkListScreen(Fx.work, null, {}) }
    @Test fun workError() = shoot("work-error") { WorkListScreen(null, "timeout", {}, errorColor = BrainTheme.colors.t2) }

    @Test fun listNew() = shoot("list-new", screen = true) { NewListDialog(null) { _, _ -> } }
    @Test fun listEdit() = shoot("list-edit", screen = true) { EditListDialog(null, Fx.lists[1].copy(color = "#43A047")) {} }
    @Test fun listDelete() = shoot("list-delete", screen = true) { DeleteListDialog(null, Fx.lists[1], 3) {} }

    @OptIn(ExperimentalMaterial3Api::class)
    @Test fun sheet() = shoot("sheet", screen = true) {
        val t = Fx.tasks.first { it.fields.title == "Plan the weekend trip" }
        val subs = Fx.tasks.filter { it.fields.parentUid == "trip" }
        TaskSheet(t, subs, Fx.lists.first { it.id == t.listId }, sheetToday(), sheetZone(), sheetLate(t),
            onDismiss = {}, onToggle = {}, onAddSub = {}, onSnooze = {}, onEdit = {}, splitting = false, onSplit = {}, me = null)
    }

    @Test fun planCard() = shoot("plan") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            Column {
                PlanCard(PlanState(), 1, 4, "ERI", {}, {}, {})
                PlanCard(PlanState(phase = PlanPhase.DONE, plan = Fx.plan), 1, 4, "ERI", {}, {}, {})
                PlanCard(PlanState(phase = PlanPhase.ERROR, error = "offline"), 1, 4, "ERI", {}, {}, {})
            }
        }
    }

    @Test fun rows() = shoot("rows") {
        Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
            Column {
                Text("Shared", color = BrainTheme.colors.t1)
                MemberAvatars(Fx.shared.members, "me")
                Text(attributionLine(Fx.tasks[0], Fx.shared, "me") ?: "-", color = BrainTheme.colors.t1)
                RoundCheck(true, null); SquareCheck(true); SquareCheck(false)
            }
        }
    }

    // ---- states added for SPEC 512 (before/after of the editor and the settings moving to :core:tasks) ----

    @Test fun taskEditor() = shoot("task-editor") {
        val t = Fx.tasks.first { it.fields.title == "Call the dentist" }
            .let { it.copy(fields = it.fields.copy(notes = "Ask for the appointment before 5 pm.", priority = 2, rrule = "FREQ=WEEKLY")) }
        val subs = listOf(Fx.tasks.first { it.fields.title == "Book the train" })
        TaskEditorContent(t, subs, Fx.lists, null, onClose = {}, onEdit = { _, _ -> }, onToggle = {}, onDelete = {}, onAddSub = {},
            reminderHints = { PermissionHint(stringResource(R.string.reminder_notif_off)) {} })
    }

    @Test fun taskEditorShared() = shoot("task-editor-shared") {
        val t = LocalTask("sx", "sh", "sxu", TaskFields("Buy detergent", due = Fx.today.plusDays(1).toString(), priority = 3, assignedTo = "u2",
            createdBy = "u2", labels = listOf("home", "shop"), reminders = listOf(Reminder(beforeMin = 0), Reminder(beforeMin = 1440))))
        TaskEditorContent(t, emptyList(), Fx.lists + Fx.shared, "me", onClose = {}, onEdit = { _, _ -> }, onToggle = {}, onDelete = {}, onAddSub = {},
            reminderHints = { PermissionHint(stringResource(R.string.reminder_exact_off)) {} })
    }

    @Test fun taskEditorReadonly() = shoot("task-editor-readonly") {
        val ro = LocalList("ro", "Subscribed", readonly = true)
        val t = LocalTask("rx", "ro", "rxu", TaskFields("Read the minutes", due = Fx.today.minusDays(1).toString(), done = true))
        TaskEditorContent(t, emptyList(), Fx.lists + ro, null, onClose = {}, onEdit = { _, _ -> }, onToggle = {}, onDelete = {}, onAddSub = {})
    }

    // ---- SPEC 517: the whole home (real container, real store), before/after of `TasksHome` moving to :core:tasks ----

    @Test fun homeReal() {
        val app = Fx.container()
        val store = app.tasksFor("p1").store
        kotlinx.coroutines.runBlocking { store.setLists(Fx.lists); Fx.tasks.forEach { store.insert(it) } }
        val vm = io.github.enricof64.eri.tasks.ui.TasksViewModel(store, app.tasksFor("p1").actions)
        val account = io.github.enricof64.eri.ui.account.AccountViewModel(app.accounts, app.logoutHooks)
        rule.mainClock.autoAdvance = false
        rule.setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                androidx.compose.material3.Surface(Modifier.fillMaxSize(), color = BrainTheme.colors.bg) {
                    io.github.enricof64.eri.tasks.ui.TasksHome(
                        app, io.github.enricof64.eri.shared.profile.Profile("p1", "Test", serverUrl = "https://eri.invalid"), vm, account, "ERI",
                        kotlinx.coroutines.flow.MutableStateFlow(null), {}, kotlinx.coroutines.flow.MutableStateFlow(null), {},
                        kotlinx.coroutines.flow.MutableStateFlow(null), {},
                    )
                }
            }
        }
        // the view model loads on the main looper and the store answers from a worker thread: pump the looper (not the Compose clock,
        // whose sync loop would run for ever) until the rows are there
        var tries = 0
        while (vm.ui.value.rows.isEmpty() && tries++ < 200) {
            org.robolectric.shadows.ShadowLooper.idleMainLooper()
            Thread.sleep(25)
        }
        org.junit.Assert.assertTrue("the home never loaded its rows", vm.ui.value.rows.isNotEmpty())
        Parity.shoot(rule, "tasks", "home-real", lang, dark)
    }

    /** The words of the Today screen come from the shared `homeSubtitle`; they must read exactly as Android's `EEEE d MMMM` did. */
    @Test fun homeTextMatchesJava() {
        var got = ""
        var want = ""
        shoot("home-text") {
            val ui = Fx.ui(BoardView.Today)
            val locale = androidx.compose.ui.platform.LocalConfiguration.current.locales[0] ?: Locale.ROOT
            val day = Fx.today.format(DateTimeFormatter.ofPattern("EEEE d MMMM", locale)).replaceFirstChar { it.titlecase(locale) }
            want = stringResource(R.string.today_subtitle, day, ui.progress.first, ui.progress.second)
            got = homeSubtitle(ui)
            Text(got, color = BrainTheme.colors.t1)
        }
        org.junit.Assert.assertEquals(want, got)
    }

    @Test fun settings() = shoot("settings") {
        TaskSettingsContent(
            profileKey = "p", api = { null }, refresh = {}, syncNow = {}, online = true,
            status = io.github.enricof64.eri.tasks.sync.SyncStatus(lastSyncAt = System.currentTimeMillis() - 5 * 60_000, pending = 2),
            lists = Fx.lists + Fx.shared, hidden = setOf("work"), me = "me", pushEnabled = false, onSetHidden = { _, _ -> }, onBack = {},
            relativeAgo = { "5 minutes ago" },
            themePicker = { Text("Theme", color = BrainTheme.colors.t1) }, notifications = { Text("Notifications", color = BrainTheme.colors.t1) },
            notifyChannels = { Text("Channels", color = BrainTheme.colors.t1) }, reminders = { Text("Reminders", color = BrainTheme.colors.t1) },
            account = { Text("Account", color = BrainTheme.colors.t1) },
        )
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
        QuickAddBar(draft, q, target, io.github.enricof64.eri.tasks.screens.homeQuickHint(), OrbMode.IDLE, {}, {}, {}, null, Modifier.align(Alignment.BottomCenter))
    }
}

/** Mirror of the iOS `TaskFixture` (invented data), anchored to the real clock like the iOS one. */
private object Fx {
    fun container() = io.github.enricof64.eri.tasks.TasksContainer(androidx.test.core.app.ApplicationProvider.getApplicationContext())

    val plan = io.github.enricof64.eri.tasks.data.DayPlan(
        date = "2026-01-01", text = "Start with the plumber, then the bill. The slides can wait for Thursday.", overdue = 1, today = 4,
        items = listOf(
            io.github.enricof64.eri.tasks.data.PlanItem(ref = "a", id = "l1", title = "Call the plumber", list = "Inbox", priority = 3, overdueDays = 2, at = "09:30", note = "before noon"),
            io.github.enricof64.eri.tasks.data.PlanItem(ref = "b", id = "l2", title = "Pay the electricity bill", list = "Inbox", priority = 2, at = "11:00"),
            io.github.enricof64.eri.tasks.data.PlanItem(ref = "c", id = "l3", title = "Water the plants", list = "Home"),
        ),
    )

    val shared = LocalList("sh", "Household", shared = true, sharedOut = true, owner = "Anna", notify = true, members = listOf(
        io.github.enricof64.eri.tasks.data.Member("me", "Me", "ME", owner = true, write = true),
        io.github.enricof64.eri.tasks.data.Member("u2", "Anna Rossi", "AR", write = true),
        io.github.enricof64.eri.tasks.data.Member("u3", "Bob", "B", write = true, pending = true),
    ))

    val shop: io.github.enricof64.eri.tasks.ui.ShoppingUi = run {
        fun item(id: String, text: String, label: String?, checked: Boolean = false, recipe: String? = null, local: Boolean = false) =
            io.github.enricof64.eri.tasks.data.ShopItem(id, text, checked = checked,
                label = label?.let { io.github.enricof64.eri.tasks.data.ShopLabel(it, it) },
                recipes = recipe?.let { listOf(io.github.enricof64.eri.tasks.data.ShopRecipe("r", it, it, "https://example.org/$it")) } ?: emptyList())
        val fruit = io.github.enricof64.eri.tasks.data.ShopGroup("fruit", "Fruit and vegetables", null, false,
            listOf(item("1", "Tomatoes", "fruit", recipe = "Pasta"), item("2", "Basil", "fruit"), item("3", "Lemons", "fruit", checked = true)))
        val dairy = io.github.enricof64.eri.tasks.data.ShopGroup("dairy", "Dairy", null, false, listOf(item("4", "Milk", "dairy"), item("5", "Parmesan", "dairy", recipe = "Pasta")))
        val other = io.github.enricof64.eri.tasks.data.ShopGroup(io.github.enricof64.eri.tasks.data.Shopping.NO_LABEL, null, null, false, listOf(item("6", "Dish soap", null)))
        io.github.enricof64.eri.tasks.ui.ShoppingUi(
            available = true, lists = listOf(io.github.enricof64.eri.tasks.data.ShopListRef("a", "Weekly", 5), io.github.enricof64.eri.tasks.data.ShopListRef("b", "Party", 2)),
            listId = "a", listName = "Weekly", groups = listOf(fruit, dairy, other), aisles = listOf(fruit, dairy, other), toBuy = 5, checkedCount = 1, loaded = true,
        )
    }

    val work = io.github.enricof64.eri.tasks.data.WorkTasks(enabled = true, available = true, items = listOf(
        io.github.enricof64.eri.tasks.data.WorkTask(id = "t1", key = "ERI-12", title = "Review the release notes", status = "In progress", statusCategory = "indeterminate",
            priority = "high", due = "2026-01-02", dueSoon = true, project = io.github.enricof64.eri.tasks.data.WorkTaskProject("p", "ERI", "eri", "ERI"),
            space = io.github.enricof64.eri.tasks.data.WorkTaskSpace("s", "Studio"), deepLink = "brain://work/tickets/tk_00000000000000000000000000"),
        io.github.enricof64.eri.tasks.data.WorkTask(id = "t2", key = "ERI-15", title = "Fix the sync badge", status = "To do", statusCategory = "new", priority = "none"),
    ))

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
            if (time != null) Dues.atWire(date.toKotlinLocalDate(), kotlinx.datetime.LocalTime.parse(time), zone.toKotlinTimeZone()) else date.toString()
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

private fun sheetZone() = kotlinx.datetime.TimeZone.currentSystemDefault()
private fun sheetToday() = io.github.enricof64.eri.tasks.screens.systemToday()
private fun sheetLate(t: io.github.enricof64.eri.tasks.data.LocalTask) =
    io.github.enricof64.eri.tasks.domain.TaskBoard.lateDays(t, kotlin.time.Clock.System.now(), sheetZone())
