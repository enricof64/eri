// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks.debug

import io.github.enricof64.eri.tasks.screens.ShoppingContent
import io.github.enricof64.eri.tasks.screens.PlanCard
import io.github.enricof64.eri.tasks.screens.listDot
import io.github.enricof64.eri.tasks.screens.PlanPhase
import io.github.enricof64.eri.tasks.screens.PlanState
import android.graphics.Color as AndroidColor
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.width
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.rememberDrawerState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.RectangleShape
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.DayPlan
import io.github.enricof64.eri.tasks.data.LocalList
import io.github.enricof64.eri.tasks.data.LocalTask
import io.github.enricof64.eri.tasks.data.Member
import io.github.enricof64.eri.tasks.data.PlanItem
import io.github.enricof64.eri.tasks.data.ShopItem
import io.github.enricof64.eri.tasks.data.ShopLabel
import io.github.enricof64.eri.tasks.data.Shopping
import io.github.enricof64.eri.tasks.data.TaskFields
import io.github.enricof64.eri.tasks.domain.Dues
import kotlinx.datetime.toKotlinLocalDate
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.TaskBoard
import kotlinx.datetime.toKotlinTimeZone
import io.github.enricof64.eri.tasks.screens.QuickAddBar
import io.github.enricof64.eri.tasks.screens.QuickTarget
import io.github.enricof64.eri.tasks.ui.ShoppingUi
import io.github.enricof64.eri.tasks.screens.SyncDot
import io.github.enricof64.eri.tasks.screens.TaskListActions
import io.github.enricof64.eri.tasks.screens.TaskListScreen
import io.github.enricof64.eri.tasks.screens.TaskSheet
import io.github.enricof64.eri.tasks.screens.TasksDrawer
import io.github.enricof64.eri.tasks.ui.TasksUi
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.ThemeMode
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime

/**
 * DEBUG ONLY — ERI Task's redesigned screens with fictional data, for
 * emulator screenshots (no profile, no server):
 *
 *   adb shell am start -n io.github.enricof64.eri.tasks.debug/io.github.enricof64.eri.tasks.debug.TasksGalleryActivity \
 *       --es theme dark|light --es screen today|plan|thinking|upcoming|inbox|list|spesa|sheet|split|drawer|quick|empty
 *
 * The texts are Italian, as in the handoff (the phone's language does not matter).
 */
class TasksGalleryActivity : ComponentActivity() {
    /** Italian, like the handoff. */
    override fun attachBaseContext(newBase: android.content.Context) {
        val locale = java.util.Locale.ITALY
        java.util.Locale.setDefault(locale)
        val cfg = android.content.res.Configuration(newBase.resources.configuration).apply { setLocale(locale) }
        super.attachBaseContext(newBase.createConfigurationContext(cfg))
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        val dark = intent.getStringExtra("theme") != "light"
        val bar = if (dark) SystemBarStyle.dark(AndroidColor.TRANSPARENT) else SystemBarStyle.light(AndroidColor.TRANSPARENT, AndroidColor.TRANSPARENT)
        enableEdgeToEdge(statusBarStyle = bar, navigationBarStyle = bar)
        super.onCreate(savedInstanceState)
        val screen = intent.getStringExtra("screen") ?: "today"
        setContent {
            BrainTheme(if (dark) ThemeMode.DARK else ThemeMode.LIGHT) {
                Box(Modifier.fillMaxSize().background(BrainTheme.colors.bg)) { Gallery(screen) }
            }
        }
    }
}

private val zone: ZoneId = ZoneId.systemDefault()

/** Fictional lists and tasks (the handoff's mock, people and places invented). */
private object Sample {
    val now: ZonedDateTime = ZonedDateTime.now(zone).withHour(9).withMinute(12)
    val today: LocalDate = now.toLocalDate()
    val nowK = kotlin.time.Instant.fromEpochMilliseconds(now.toInstant().toEpochMilli())
    val tz = zone.toKotlinTimeZone()
    val lists = listOf(
        LocalList("personali", "Personali"),
        LocalList("task", "Task"),
        LocalList("famiglia", "Famiglia", shared = false, sharedOut = true,
            members = listOf(Member("alice", "Alice", "A", owner = true, write = true), Member("bob", "Bob", "B", write = true))),
        LocalList("family", "Family Calendar"),
        LocalList("promemoria", "Promemoria"),
    )

    private var n = 0
    private fun t(title: String, list: String, day: Long?, time: String? = null, prio: Int = 0, done: Boolean = false,
                  parent: String? = null, uid: String? = null): LocalTask {
        n++
        val due = day?.let { d ->
            val date = today.plusDays(d)
            if (time != null) Dues.atWire(date.toKotlinLocalDate(), kotlinx.datetime.LocalTime.parse(time), zone.toKotlinTimeZone()) else date.toString()
        }
        return LocalTask("t$n", list, uid ?: "uid$n", TaskFields(title, due = due, priority = prio, done = done, parentUid = parent),
            remoteId = "r$n", ref = "a1b2c$n")
    }

    val tasks: List<LocalTask> = listOf(
        t("Chiamare il commercialista per l'F24", "personali", 0, "10:00", prio = 3),
        t("Provare il foreground service per il sync", "task", 0, prio = 2, uid = "fg"),
        t("Leggere la documentazione di WorkManager", "task", null, parent = "fg", done = true),
        t("Aggiungere la notifica persistente", "task", null, parent = "fg"),
        t("Test con l'app in background", "task", null, parent = "fg"),
        t("Ritirare il pacco", "personali", 0, "18:30"),
        t("Rispondere a Bob per la cena", "famiglia", 0, done = true),
        t("Controllare la tassa sui rifiuti", "family", 1, prio = 3),
        t("Prenotare il dentista", "famiglia", 2, "09:00"),
        t("Review dello sprint", "task", 2, "11:00"),
        t("Rinnovare l'assicurazione auto", "promemoria", 5),
        t("Pagare la bolletta della luce", "personali", -2, prio = 3),
        t("Restituire il libro a Carol", "personali", -1),
        t("Idee regalo di compleanno", "personali", null),
        t("Sistemare il backup", "task", null),
    )

    fun ui(view: BoardView): TasksUi = TasksUi(
        view = view, lists = lists, defaultListId = "personali", loaded = true, me = "alice",
        rows = TaskBoard.rows(view, tasks, "personali", nowK, tz, "alice", doneToday = true, emptyDays = true, nestDated = false),
        counts = TaskBoard.counts(tasks, "personali", nowK, tz, "alice"),
        progress = TaskBoard.todayProgress(tasks, emptySet(), nowK, tz, "alice"),
        fresh = setOf("t6"), backend = "caldav",
    )

    private fun label(id: String, name: String, pos: Int) = ShopLabel(id, name, position = pos)
    private val fv = label("fv", "Frutta e verdura", 1)
    private val frigo = label("frigo", "Frigo", 2)
    private val forno = label("forno", "Forno", 3)
    private val disp = label("disp", "Dispensa", 4)
    private val casa = label("casa", "Casa", 5)
    val shop = listOf(
        ShopItem("1", "Latte", label = frigo), ShopItem("2", "Yogurt greco", label = frigo, checked = true),
        ShopItem("3", "Mozzarella", label = frigo), ShopItem("4", "Mele", label = fv), ShopItem("5", "Zucchine", label = fv),
        ShopItem("6", "Basilico", label = fv, checked = true), ShopItem("7", "Pane", label = forno),
        ShopItem("8", "Pasta", label = disp), ShopItem("9", "Caffè", label = disp), ShopItem("10", "Detersivo piatti", label = casa),
        ShopItem("11", "Pile AA"),
    )
    val shopUi = ShoppingUi(available = true, groups = Shopping.group(shop), aisles = Shopping.aisles(shop),
        toBuy = shop.count { !it.checked }, checkedCount = shop.count { it.checked }, loaded = true, listName = "Spesa")
}

private val noop = TaskListActions({}, {}, {}, { _, _ -> })

private val samplePlan = DayPlan(
    date = Sample.today.toString(), source = "llm",
    text = "Prima la bolletta della luce (scaduta, 5 minuti), poi alle 10 il commercialista. Il foreground service va nel " +
        "buco 14–16, il pacco alle 18:30 tornando a casa.",
    items = listOf(
        PlanItem(ref = "a1b2c12", title = "Pagare la bolletta della luce", overdueDays = 2, note = "5 min"),
        PlanItem(ref = "a1b2c1", title = "Chiamare il commercialista per l'F24", at = "10:00"),
        PlanItem(ref = "a1b2c2", title = "Provare il foreground service per il sync", at = "14:00", note = "nel buco 14–16"),
        PlanItem(ref = "a1b2c6", title = "Ritirare il pacco", at = "18:30"),
    ),
)

@Composable
private fun ListScreen(view: BoardView, title: String, subtitle: String, progress: Float? = null, draft: String = "",
                       plan: PlanState? = null) {
    val ui = Sample.ui(view)
    Box(Modifier.fillMaxSize()) {
        val counts = ui.counts
        TaskListScreen(ui, title, subtitle, progress, null, false, "", {}, {}, {}, noop,
            header = plan?.let { p -> { item { PlanCard(p, counts["overdue"] ?: 0, (counts["today"] ?: 0) - (counts["overdue"] ?: 0), "ERI", {}, {}, {}) } } })
        val q = if (draft.isBlank()) null else NaturalQuickAdd.parse(draft, Sample.nowK, Sample.tz, Sample.lists.map { it.name })
        val target = q?.let { qa -> Sample.lists.firstOrNull { NaturalQuickAdd.fold(it.name) == NaturalQuickAdd.fold(qa.listName ?: "Personali") } }
        QuickAddBar(draft, q, target?.let { QuickTarget(it.name, listDot(it)) }, "Aggiungi… «chiamare Anna domani alle 18»",
            OrbMode.IDLE, {}, {}, {}, null, Modifier.align(Alignment.BottomCenter))
    }
}

@Composable
private fun TodayScreen(draft: String = "", plan: PlanState? = PlanState()) {
    val (d, n) = Sample.ui(BoardView.Today).progress
    val day = Sample.today.format(java.time.format.DateTimeFormatter.ofPattern("EEEE d MMMM", java.util.Locale.ITALY))
        .replaceFirstChar { it.titlecase() }
    ListScreen(BoardView.Today, "Oggi", "$day · $d di $n fatti", if (n > 0) d.toFloat() / n else 0f, draft, plan)
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun Gallery(screen: String) {
    when (screen) {
        "upcoming" -> ListScreen(BoardView.Upcoming, "Prossimi", "5 task")
        "inbox" -> ListScreen(BoardView.Inbox, "In arrivo", "2 task")
        "list" -> ListScreen(BoardView.InList("task"), "Task", "4 task")
        "empty" -> Box(Modifier.fillMaxSize()) {
            TaskListScreen(TasksUi(view = BoardView.Overdue, loaded = true), "Scaduti", "0 task", null, null, false, "", {}, {}, {}, noop)
            QuickAddBar("", null, null, "Aggiungi… «chiamare Anna domani alle 18»", OrbMode.IDLE, {}, {}, {}, null,
                Modifier.align(Alignment.BottomCenter))
        }
        "quick" -> TodayScreen(draft = "pagare affitto domani alle 9 #famiglia !")
        "spesa" -> Box(Modifier.fillMaxSize()) {
            ShoppingContent(Sample.shopUi, true, {}, {}, {}, {}, {}, {})
            QuickAddBar("", null, null, "Aggiungi alla spesa…", OrbMode.IDLE, {}, {}, {}, null, Modifier.align(Alignment.BottomCenter))
        }
        "plan" -> TodayScreen(plan = PlanState(PlanPhase.DONE, samplePlan))
        "thinking" -> TodayScreen(plan = PlanState(PlanPhase.THINKING))
        "sheet", "split" -> {
            TodayScreen()
            val t = Sample.tasks.first { it.uid == "fg" }
            TaskSheet(t, Sample.tasks.filter { it.fields.parentUid == "fg" }, Sample.lists.first { it.id == t.listId }, sheetToday(), sheetZone(), sheetLate(t),
                onDismiss = {}, onToggle = {}, onAddSub = {}, onSnooze = {}, onEdit = {}, splitting = screen == "split", onSplit = {}, me = "alice")
        }
        "drawer" -> {
            val st = rememberDrawerState(DrawerValue.Open)
            ModalNavigationDrawer(
                drawerState = st, scrimColor = Color.Black.copy(alpha = 0.45f),
                drawerContent = {
                    ModalDrawerSheet(drawerContainerColor = BrainTheme.colors.bg, drawerShape = RectangleShape,
                        windowInsets = WindowInsets(0), modifier = Modifier.width(296.dp)) {
                        TasksDrawer(Sample.ui(BoardView.Today), "ERI Task", true, Sample.shopUi.toBuy, false, true,
                            "Sincronizzato con Nextcloud · 2 min fa", SyncDot.OK, {}, {}, {}, {}, {}, {})
                    }
                },
            ) { TodayScreen() }
        }
        else -> TodayScreen()
    }
}

private fun sheetZone() = kotlinx.datetime.TimeZone.currentSystemDefault()
private fun sheetToday() = io.github.enricof64.eri.tasks.screens.systemToday()
private fun sheetLate(t: io.github.enricof64.eri.tasks.data.LocalTask) =
    io.github.enricof64.eri.tasks.domain.TaskBoard.lateDays(t, kotlin.time.Clock.System.now(), sheetZone())
