package io.github.enricof64.eri.ui.today

import io.github.enricof64.eri.ui.AppText
import io.github.enricof64.eri.R
import androidx.compose.ui.res.pluralStringResource
import androidx.compose.ui.res.stringResource
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.staggeredgrid.LazyVerticalStaggeredGrid
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridCells
import androidx.compose.foundation.lazy.staggeredgrid.StaggeredGridItemSpan
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Cake
import androidx.compose.material.icons.rounded.ErrorOutline
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.LockPerson
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.layout.layout
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.ui.TodayExtras
import io.github.enricof64.eri.ui.TodayUi
import io.github.enricof64.eri.ui.TodayViewModel
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.components.TimeOfDayGreeting
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import org.jetbrains.compose.resources.stringResource
import org.jetbrains.compose.resources.pluralStringResource
import io.github.enricof64.eri.today.resources.Res as TodayRes
import io.github.enricof64.eri.today.resources.*

/**
 * «Oggi» (redesign v1): halo del momento della giornata, data, saluto col nome
 * in gradiente, chip di vetro; poi le card nell'ordine del design (Agenda,
 * Task, Meteo, Notifiche, Patrimonio, Salute, Diario) e le nostre in più
 * (Persone, Posizione). Una colonna sul telefono, due o tre sui pieghevoli aperti.
 * [topBar] scorre col contenuto, sopra lo stesso halo.
 */
@Composable
fun TodayScreen(
    vm: TodayViewModel, displayName: String?, modifier: Modifier = Modifier,
    /** A «Needs you» row was tapped: ERI (approvals and questions are answered there). */
    onOpenNeedsYou: (io.github.enricof64.eri.shared.needsyou.NeedsYouItem) -> Unit = ::openNeedsYou,
    topBar: @Composable () -> Unit = {},
) {
    val ui by vm.state.collectAsStateWithLifecycle()
    val extras by vm.extras.collectAsStateWithLifecycle()
    val done by vm.doneTasks.collectAsStateWithLifecycle()
    val unread by io.github.enricof64.eri.inbox.Inbox.unread.collectAsStateWithLifecycle()
    val taskError by vm.taskError.collectAsStateWithLifecycle()
    val ctx = androidx.compose.ui.platform.LocalContext.current
    val res = androidx.compose.ui.platform.LocalResources.current
    androidx.compose.runtime.LaunchedEffect(taskError) {
        taskError?.let { android.widget.Toast.makeText(ctx, res.getString(R.string.today_task_not_updated, it), android.widget.Toast.LENGTH_LONG).show(); vm.consumeTaskError() }
    }
    TodayContent(ui, extras, unread, done, displayName, onRefresh = vm::refresh, onToggleTask = vm::toggleTask, modifier = modifier, topBar = topBar, onOpenNeedsYou = onOpenNeedsYou)
}

/** The screen from plain state (also used by the debug design gallery with sample data). */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun TodayContent(
    ui: TodayUi,
    extras: TodayExtras,
    unread: Int,
    done: Set<String>,
    displayName: String?,
    onRefresh: () -> Unit,
    onToggleTask: (BrainTask) -> Unit,
    modifier: Modifier = Modifier,
    topBar: @Composable () -> Unit = {},
    tod: TimeOfDay = remember { TimeOfDay.now() },
    onOpenNeedsYou: (io.github.enricof64.eri.shared.needsyou.NeedsYouItem) -> Unit = ::openNeedsYou,
) {
    AnimatedContent(
        targetState = ui,
        contentKey = { it::class },
        transitionSpec = { fadeIn() togetherWith fadeOut() },
        modifier = modifier,
        label = "today",
    ) { state ->
        when (state) {
            is TodayUi.Loading -> Column(Modifier.fillMaxSize()) {
                Box(Modifier.fillMaxWidth().todHalo(tod)) {
                    Column { topBar(); Header(null, displayName, null, null, tod) }
                }
                TodaySkeleton()
            }
            is TodayUi.Failed -> Column(Modifier.fillMaxSize()) {
                topBar()
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    ErrorState(
                        state.title, state.message,
                        icon = if (state.title == AppText.s(R.string.today_access_denied)) Icons.Rounded.LockPerson else Icons.Rounded.ErrorOutline,
                        onAction = onRefresh,
                        modifier = Modifier.widthIn(max = 480.dp),
                    )
                }
            }
            is TodayUi.Loaded -> PullToRefreshBox(
                isRefreshing = state.refreshing,
                onRefresh = onRefresh,
                modifier = Modifier.fillMaxSize(),
            ) { TodayGrid(state.today, displayName, state.refreshError, extras, unread, done, onToggleTask, topBar, tod, onOpenNeedsYou) }
        }
    }
}

@Composable
private fun TodayGrid(
    today: Today,
    displayName: String?,
    refreshError: String?,
    extras: TodayExtras,
    unread: Int,
    done: Set<String>,
    onToggleTask: (BrainTask) -> Unit,
    topBar: @Composable () -> Unit,
    tod: TimeOfDay,
    onOpenNeedsYou: (io.github.enricof64.eri.shared.needsyou.NeedsYouItem) -> Unit,
) {
    LazyVerticalStaggeredGrid(
        columns = StaggeredGridCells.Adaptive(340.dp),
        contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = 28.dp),
        verticalItemSpacing = Space.cardGap,
        horizontalArrangement = Arrangement.spacedBy(Space.cardGap),
        modifier = Modifier.fillMaxSize(),
    ) {
        item(span = StaggeredGridItemSpan.FullLine, key = "header") {
            // the halo spills out of the header (behind the top bar and the first card)
            Column(Modifier.bleed(Space.margin).todHalo(tod)) {
                topBar()
                Header(today, displayName, refreshError, extras.weather.value, tod)
            }
        }
        // the one card of what waits for the person: right under the greeting, absent when empty, off or not offered
        extras.needsYou.value?.takeIf { !extras.needsYou.hidden && io.github.enricof64.eri.shared.needsyou.NeedsYouRules.shown(it) }
            ?.let { n -> item(key = "needs-you") { NeedsYouHomeCard(n, onOpenNeedsYou) } }
        item(key = "agenda") { AgendaCard(today.events) }
        item(key = "tasks") { TasksCard(today.tasks, done, onToggleTask) }
        item(key = "weather") { WeatherCard(extras.weather) }
        if (!extras.notifications.hidden && extras.notifications.value?.results?.isEmpty() != true) {
            item(key = "notifications") { NotificationsHomeCard(extras.notifications, unread) }
        }
        if (today.birthdays.failed || today.reminders.failed ||
            !today.birthdays.value.isNullOrEmpty() || !today.reminders.value.isNullOrEmpty()
        ) item(key = "people") { PeopleCard(today.birthdays, today.reminders) }
        if (!extras.finance.hidden) item(key = "finance") { FinanceSnapshotCard(extras.finance) }
        if (!extras.health.hidden) item(key = "health") { HealthSnapshotCard(extras.health) }
        item(key = "journal") { JournalCard(today.journal) }
        if (!extras.location.hidden && extras.location.value?.found != false) item(key = "location") { LocationCard(extras.location) }
    }
}

/** Two radial blurs behind the header: tod1 at 26 %, tod2 at 16 % (README «Oggi · Halo»). */
@Composable
private fun Modifier.todHalo(tod: TimeOfDay): Modifier {
    val (c1, c2) = tod.colors(BrainTheme.colors)
    return drawBehind {
        val d = density
        // prototype: 420×340 at (−80, −120) and 340×300 at (right −120, −60), closest-side radial
        val r1 = 170f * d
        val p1 = Offset(-80f * d + 210f * d, -120f * d + 170f * d)
        drawCircle(Brush.radialGradient(listOf(c1.copy(alpha = 0.26f), Color.Transparent), center = p1, radius = r1 * 1.15f), radius = r1 * 1.15f, center = p1)
        val r2 = 150f * d
        val p2 = Offset(size.width + 120f * d - 170f * d, -60f * d + 150f * d)
        drawCircle(Brush.radialGradient(listOf(c2.copy(alpha = 0.16f), Color.Transparent), center = p2, radius = r2 * 1.15f), radius = r2 * 1.15f, center = p2)
    }
}

@Composable
private fun Header(today: Today?, displayName: String?, refreshError: String?, weather: io.github.enricof64.eri.shared.model.Weather?, tod: TimeOfDay) {
    val c = BrainTheme.colors
    Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 26.dp, bottom = 18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(ItFormat.longDate(today?.date).uppercase(), style = BrainType.overline, color = c.t2)
        TimeOfDayGreeting(
            tod, displayName,
            greeting = stringResource(
                when (tod) {
                    io.github.enricof64.eri.ui.theme.TimeOfDay.MATTINA -> R.string.greeting_morning
                    io.github.enricof64.eri.ui.theme.TimeOfDay.POMERIGGIO -> R.string.greeting_afternoon
                    io.github.enricof64.eri.ui.theme.TimeOfDay.SERA -> R.string.greeting_evening
                    io.github.enricof64.eri.ui.theme.TimeOfDay.NOTTE -> R.string.greeting_night
                },
            ),
        )
        if (today != null) FlowRow(
            Modifier.padding(top = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            weather?.current?.temp?.let { t ->
                GlassChip(weatherIcon(weather.current.code, weather.current.isDay), "${Math.round(t)}° · ${weather.current.text.lowercase()}")
            }
            val events = today.events.value?.count { ItFormat.isToday(it.start) } ?: 0
            GlassChip(Icons.Rounded.Event, pluralStringResource(TodayRes.plurals.today_events_chip, events, events))
            today.tasks.value?.let { t ->
                GlassChip(Icons.Rounded.TaskAlt, pluralStringResource(TodayRes.plurals.today_tasks_open, t.openCount, t.openCount))
                if (t.overdue.isNotEmpty()) GlassChip(Icons.Rounded.ErrorOutline, stringResource(TodayRes.string.today_overdue, t.overdue.size), dot = c.rose)
            }
            val bd = today.birthdays.value.orEmpty().size
            if (bd > 0) GlassChip(Icons.Rounded.Cake, pluralStringResource(TodayRes.plurals.today_birthdays_chip, bd, bd))
        }
        if (refreshError != null) {
            Text(stringResource(R.string.today_refresh_failed, refreshError), style = BrainType.meta, color = c.rose)
        }
    }
}

/** Glass chip over the halo: 30 high, glass bg, `line` border, 12.5 t2. */
@Composable
private fun GlassChip(icon: ImageVector, text: String, dot: Color? = null) {
    val c = BrainTheme.colors
    Row(
        Modifier.height(30.dp).clip(CircleShape).background(c.glass, CircleShape).border(1.dp, c.line, CircleShape)
            .padding(horizontal = 11.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        if (dot != null) Box(Modifier.size(6.dp).background(dot, CircleShape))
        Icon(icon, null, tint = c.t2, modifier = Modifier.size(16.dp))
        Text(text, style = BrainType.label, color = c.t2, maxLines = 1)
    }
}

@Composable
private fun TodaySkeleton() {
    Column(Modifier.fillMaxSize().padding(horizontal = Space.margin), verticalArrangement = Arrangement.spacedBy(Space.cardGap)) {
        repeat(3) {
            BrainCard {
                SkeletonLine(0.4f, height = 16.dp)
                Spacer(Modifier.height(12.dp))
                SkeletonLine(0.9f)
                Spacer(Modifier.height(8.dp))
                SkeletonLine(0.7f)
            }
        }
    }
}

/** Lets a full-width item ignore the grid's side padding by [h] on each side (the halo and header bleed to the edges). */
private fun Modifier.bleed(h: androidx.compose.ui.unit.Dp): Modifier = layout { m, c ->
    val extra = (h * 2).roundToPx()
    val max = if (c.hasBoundedWidth) c.maxWidth + extra else c.maxWidth
    val p = m.measure(c.copy(minWidth = (c.minWidth + extra).coerceAtMost(max), maxWidth = max))
    layout((p.width - extra).coerceAtLeast(0), p.height) { p.place(-extra / 2, 0) }
}
