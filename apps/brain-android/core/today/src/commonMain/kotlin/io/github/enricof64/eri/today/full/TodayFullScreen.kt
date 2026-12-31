// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.today.full

import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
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
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.layout
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.needsyou.NeedsYouItem
import io.github.enricof64.eri.shared.needsyou.NeedsYouRules
import io.github.enricof64.eri.today.NeedsYouCard
import io.github.enricof64.eri.today.TodayDayFormats
import io.github.enricof64.eri.today.FinanceSnapshotCard
import io.github.enricof64.eri.today.HealthSnapshotCard
import io.github.enricof64.eri.today.JournalCard
import io.github.enricof64.eri.today.LocationCard
import io.github.enricof64.eri.today.NotificationsHomeCard
import io.github.enricof64.eri.today.WeatherCard
import io.github.enricof64.eri.today.resources.*
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.components.TimeOfDayGreeting
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import io.github.enricof64.eri.ui.theme.TimeOfDay
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import kotlin.math.roundToInt

/** Where a card of Oggi leads; the host maps it to its own navigation (Android: `AppSection`). */
enum class TodayLink { CALENDAR, TASKS, NOTIFICATIONS, PEOPLE, FINANCE, HEALTH, JOURNAL, LOCATION }

/**
 * «Oggi» (redesign v1) for Android: halo of the time of day, date, greeting with the name in gradient, glass chips; then the
 * cards in the order of the design (Agenda, Tasks, Weather, Notifications, Net worth, Health, Journal) and ours on top
 * (People, Location). One column on a phone, two or three on an unfolded foldable. [topBar] scrolls with the content, over
 * the same halo. The state comes from [TodayFullController]; this function is the screen from plain state (the host also
 * uses it for its design gallery).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TodayFullScreen(
    ui: TodayUi,
    extras: TodayExtras,
    unread: Int,
    done: Set<String>,
    displayName: String?,
    formats: TodayDayFormats,
    onRefresh: () -> Unit,
    onToggleTask: (BrainTask) -> Unit,
    onOpen: (TodayLink) -> Unit,
    onOpenNeedsYou: (NeedsYouItem) -> Unit,
    modifier: Modifier = Modifier,
    topBar: @Composable () -> Unit = {},
    tod: TimeOfDay = remember { TimeOfDay.now() },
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
                    Column { topBar(); Header(null, displayName, null, null, tod, formats) }
                }
                TodaySkeleton()
            }
            is TodayUi.Failed -> Column(Modifier.fillMaxSize()) {
                topBar()
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    ErrorState(
                        stringResource(if (state.auth) Res.string.today_error_auth_title else Res.string.today_error_title), state.message,
                        icon = if (state.auth) Icons.Rounded.LockPerson else Icons.Rounded.ErrorOutline,
                        actionLabel = stringResource(Res.string.today_error_retry),
                        onAction = onRefresh,
                        modifier = Modifier.widthIn(max = 480.dp),
                    )
                }
            }
            is TodayUi.Loaded -> PullToRefreshBox(
                isRefreshing = state.refreshing,
                onRefresh = onRefresh,
                modifier = Modifier.fillMaxSize(),
            ) { TodayGrid(state.today, displayName, state.refreshError, extras, unread, done, onToggleTask, onOpen, topBar, tod, onOpenNeedsYou, formats) }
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
    onOpen: (TodayLink) -> Unit,
    topBar: @Composable () -> Unit,
    tod: TimeOfDay,
    onOpenNeedsYou: (NeedsYouItem) -> Unit,
    formats: TodayDayFormats,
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
                Header(today, displayName, refreshError, extras.weather.value, tod, formats)
            }
        }
        // the one card of what waits for the person: right under the greeting, absent when empty, off or not offered
        extras.needsYou.value?.takeIf { !extras.needsYou.hidden && NeedsYouRules.shown(it) }
            ?.let { n -> item(key = "needs-you") { NeedsYouCard(n, onOpenNeedsYou) } }
        item(key = "agenda") { AgendaSectionCard(today.events, formats) { onOpen(TodayLink.CALENDAR) } }
        item(key = "tasks") { TasksSectionCard(today.tasks, done, onToggleTask, formats) { onOpen(TodayLink.TASKS) } }
        item(key = "weather") { WeatherCard(extras.weather, formats) }
        if (!extras.notifications.hidden && extras.notifications.value?.results?.isEmpty() != true) {
            item(key = "notifications") { NotificationsHomeCard(extras.notifications, unread) { onOpen(TodayLink.NOTIFICATIONS) } }
        }
        if (today.birthdays.failed || today.reminders.failed ||
            !today.birthdays.value.isNullOrEmpty() || !today.reminders.value.isNullOrEmpty()
        ) item(key = "people") { PeopleSectionCard(today.birthdays, today.reminders, formats) { onOpen(TodayLink.PEOPLE) } }
        if (!extras.finance.hidden) item(key = "finance") { FinanceSnapshotCard(extras.finance, { onOpen(TodayLink.FINANCE) }, formats) }
        if (!extras.health.hidden) item(key = "health") { HealthSnapshotCard(extras.health, { onOpen(TodayLink.HEALTH) }, formats) }
        item(key = "journal") {
            JournalCard(today.journal.value, { onOpen(TodayLink.JOURNAL) }, error = today.journal.error, chevron = false, formats = formats)
        }
        if (!extras.location.hidden && extras.location.value?.found != false) item(key = "location") { LocationCard(extras.location) { onOpen(TodayLink.LOCATION) } }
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

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun Header(today: Today?, displayName: String?, refreshError: String?, weather: Weather?, tod: TimeOfDay, formats: TodayDayFormats) {
    val c = BrainTheme.colors
    Column(Modifier.padding(start = 20.dp, end = 20.dp, top = 26.dp, bottom = 18.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(formats.longDate(today?.date).uppercase(), style = BrainType.overline, color = c.t2)
        TimeOfDayGreeting(
            tod, displayName,
            greeting = stringResource(
                when (tod) {
                    TimeOfDay.MATTINA -> Res.string.today_greeting_morning
                    TimeOfDay.POMERIGGIO -> Res.string.today_greeting_afternoon
                    TimeOfDay.SERA -> Res.string.today_greeting_evening
                    TimeOfDay.NOTTE -> Res.string.today_greeting_night
                },
            ),
        )
        if (today != null) FlowRow(
            Modifier.padding(top = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            weather?.current?.temp?.let { t ->
                GlassChip(io.github.enricof64.eri.today.weatherIcon(weather.current.code, weather.current.isDay), "${t.roundToInt()}° · ${weather.current.text.lowercase()}")
            }
            val events = today.events.value?.count { formats.isToday(it.start) } ?: 0
            GlassChip(Icons.Rounded.Event, pluralStringResource(Res.plurals.today_events_chip, events, events))
            today.tasks.value?.let { t ->
                GlassChip(Icons.Rounded.TaskAlt, pluralStringResource(Res.plurals.today_tasks_open, t.openCount, t.openCount))
                if (t.overdue.isNotEmpty()) GlassChip(Icons.Rounded.ErrorOutline, stringResource(Res.string.today_overdue, t.overdue.size), dot = c.rose)
            }
            val bd = today.birthdays.value.orEmpty().size
            if (bd > 0) GlassChip(Icons.Rounded.Cake, pluralStringResource(Res.plurals.today_birthdays_chip, bd, bd))
        }
        if (refreshError != null) {
            Text(stringResource(Res.string.today_refresh_failed, refreshError), style = BrainType.meta, color = c.rose)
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
private fun Modifier.bleed(h: Dp): Modifier = layout { m, c ->
    val extra = (h * 2).roundToPx()
    val max = if (c.hasBoundedWidth) c.maxWidth + extra else c.maxWidth
    val p = m.measure(c.copy(minWidth = (c.minWidth + extra).coerceAtMost(max), maxWidth = max))
    layout((p.width - extra).coerceAtLeast(0), p.height) { p.place(-extra / 2, 0) }
}
