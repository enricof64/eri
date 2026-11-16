package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.clickable
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.CloudOff
import androidx.compose.material.icons.rounded.LockPerson
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.pulltorefresh.PullToRefreshBox
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainListRow
import io.github.enricof64.eri.ui.components.BrainSearchField
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.components.ErrorState
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource

/** The frame of a section: its title (as on Android: screen title, 30 sp), then [content] under it. */
@Composable
private fun SectionFrame(title: String, modifier: Modifier = Modifier, trailing: @Composable () -> Unit = {}, content: @Composable () -> Unit) {
    Column(modifier.fillMaxSize()) {
        Row(Modifier.fillMaxWidth().padding(start = 20.dp, end = 12.dp, top = 4.dp, bottom = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(title, style = BrainType.screenTitle, color = BrainTheme.colors.t1, modifier = Modifier.weight(1f))
            trailing()
        }
        Box(Modifier.weight(1f).fillMaxWidth()) { content() }
    }
}

/** Loading / failed / loaded around a list; [onRefresh] is the pull-to-refresh. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun <T> LoadBox(load: Load<T>, onRefresh: () -> Unit, content: @Composable (T) -> Unit) {
    when (load) {
        is Load.Loading -> Column(Modifier.padding(horizontal = 20.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            repeat(5) { SkeletonLine(if (it % 2 == 0) 0.9f else 0.7f, height = 16.dp) }
        }
        is Load.Failed -> ErrorState(
            title = stringResource(if (load.auth) Res.string.sec_error_auth_title else Res.string.sec_error_title),
            message = errorMessage(load.kind),
            icon = if (load.auth) Icons.Rounded.LockPerson else Icons.Rounded.CloudOff,
            actionLabel = stringResource(Res.string.sec_retry),
            onAction = onRefresh,
        )
        is Load.Loaded -> PullToRefreshBox(isRefreshing = load.refreshing, onRefresh = onRefresh, modifier = Modifier.fillMaxSize()) {
            content(load.value)
        }
    }
}

@Composable
private fun EmptyText(text: String) =
    Text(text, style = BrainType.bodySmall, color = BrainTheme.colors.t3, modifier = Modifier.padding(horizontal = 24.dp, vertical = 12.dp))

/** «Mon 16 Nov» from `YYYY-MM-DD`; the date itself when it does not parse. */
@Composable
fun shortDate(iso: String): String {
    val p = SectionDates.parts(iso) ?: return iso
    val wd = stringArrayResource(Res.array.sec_weekdays_short)
    val mo = stringArrayResource(Res.array.sec_months_short)
    return stringResource(Res.string.sec_short_date, wd[p.weekday], p.day, mo[p.month - 1])
}

// ── Notifiche ───────────────────────────────────────────────────────────────

@Composable
fun NotificationsSection(loader: Loader<List<InboxNotification>>, onOpen: (InboxNotification) -> Unit, onMarkAll: () -> Unit, unread: Int) {
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(
        stringResource(Res.string.sec_notifications_title),
        trailing = { if (unread > 0) TextButton(onClick = onMarkAll) { Text(stringResource(Res.string.sec_mark_all_read)) } },
    ) {
        LoadBox(load, loader::refresh) { items ->
            if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_notifications_empty))
            else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                items(items, key = { it.id }) { n -> NotificationRow(n) { onOpen(n) } }
            }
        }
    }
}

@Composable
private fun NotificationRow(n: InboxNotification, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val dot = when (n.kind) {
        InboxCategory.ALERT, InboxCategory.APPROVAL -> c.rose
        InboxCategory.BRIEFING -> c.amber
        InboxCategory.REMINDER -> c.lilac
        InboxCategory.MESSAGE -> c.aqua
        InboxCategory.JOB -> c.t3
    }
    val day = shortDate(SectionDates.utcDate(n.createdAt.toLong()))
    BrainListRow(
        title = n.title.ifBlank { n.body.take(60) },
        meta = listOfNotNull(day, n.body.takeIf { n.title.isNotBlank() && it.isNotBlank() }).joinToString(" · "),
        leading = { DataDot(if (n.read) c.line2 else dot, size = 9.dp) },
        onClick = onClick,
    )
}

// ── Memorie ─────────────────────────────────────────────────────────────────

/** [search] runs a new query (the list reloads); the field waits 400 ms after the last key. */
@Composable
fun MemoriesSection(loader: Loader<List<MemoryItem>>, onQuery: (String) -> Unit) {
    val load by loader.state.collectAsState()
    var q by remember { mutableStateOf("") }
    // the first load is the empty query below (an effect on Unit as well would load twice)
    LaunchedEffect(q) {
        if (q.isNotBlank()) delay(400)
        onQuery(q.trim())
    }
    SectionFrame(stringResource(Res.string.sec_memories_title)) {
        Column(Modifier.fillMaxSize()) {
            BrainSearchField(q, { q = it }, stringResource(Res.string.sec_memories_search), Modifier.padding(horizontal = 16.dp).padding(bottom = 8.dp))
            Box(Modifier.weight(1f)) {
                LoadBox(load, loader::refresh) { items ->
                    if (items.isEmpty()) EmptyText(stringResource(Res.string.sec_memories_empty))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = Space.xxl)) {
                        items(items, key = { it.id }) { m ->
                            val c = BrainTheme.colors
                            val date = (m.updatedAt ?: m.createdAt)?.take(10)?.let { shortDate(it) }
                            BrainListRow(
                                title = m.memory,
                                meta = listOfNotNull(m.category, date).joinToString(" · ").ifBlank { null },
                                leading = { DataDot(c.t3) },
                            )
                        }
                    }
                }
            }
        }
    }
}

// ── Agenda ──────────────────────────────────────────────────────────────────

/** The next days, grouped by day, empty days left out (Android's week/month grids are the later step). */
@Composable
fun AgendaSection(loader: Loader<List<CalendarEvent>>, today: String) {
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(stringResource(Res.string.sec_agenda_title)) {
        LoadBox(load, loader::refresh) { events ->
            val days = events.sortedWith(compareBy({ it.start.take(10) }, { !it.allDay }, { it.start })).groupBy { it.start.take(10) }
            if (days.isEmpty()) EmptyText(stringResource(Res.string.sec_agenda_empty))
            else LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = Space.xxl),
                verticalArrangement = Arrangement.spacedBy(Space.cardGap),
            ) {
                items(days.entries.toList(), key = { it.key }) { (day, list) ->
                    BrainCard {
                        Overline((if (day == today) stringResource(Res.string.sec_today) + " · " else "") + shortDate(day), color = BrainTheme.colors.t2)
                        list.forEach { e -> EventRow(e) }
                    }
                }
            }
        }
    }
}

@Composable
private fun EventRow(e: CalendarEvent) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.Top) {
        Text(
            if (e.allDay) stringResource(Res.string.sec_all_day) else SectionDates.time(e.start) ?: "",
            style = BrainType.mono, color = c.t2, modifier = Modifier.padding(top = 2.dp).then(Modifier.height(18.dp)),
        )
        Column(Modifier.weight(1f)) {
            Text(e.summary.ifBlank { stringResource(Res.string.sec_untitled) }, style = BrainType.body, color = c.t1)
            e.location?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.meta, color = c.t3, maxLines = 1) }
        }
    }
}

// ── Diario ──────────────────────────────────────────────────────────────────

@Composable
fun JournalSection(loader: Loader<List<JournalEntry>>) {
    val load by loader.state.collectAsState()
    LaunchedEffect(loader) { loader.refresh() }
    SectionFrame(stringResource(Res.string.sec_journal_title)) {
        LoadBox(load, loader::refresh) { entries ->
            if (entries.isEmpty()) EmptyText(stringResource(Res.string.sec_journal_empty))
            else LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = Space.margin, end = Space.margin, bottom = Space.xxl),
                verticalArrangement = Arrangement.spacedBy(Space.cardGap),
            ) {
                items(entries, key = { it.id }) { e ->
                    val c = BrainTheme.colors
                    BrainCard {
                        e.metadata?.date?.let { Overline(shortDate(it.take(10)), color = c.t2) }
                        Text(e.metadata?.analysis?.summary?.takeIf { it.isNotBlank() } ?: e.memory, style = BrainType.body, color = c.t1, modifier = Modifier.padding(top = 6.dp))
                        e.metadata?.analysis?.mood?.takeIf { it.isNotBlank() }?.let {
                            Text(it, style = BrainType.meta, color = c.lilac, modifier = Modifier.padding(top = 6.dp))
                        }
                    }
                }
            }
        }
    }
}
