// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AssistChip
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.tasks.data.ProjectChoice
import io.github.enricof64.eri.tasks.data.WorkTaskRules
import io.github.enricof64.eri.tasks.domain.ItemDue
import io.github.enricof64.eri.tasks.domain.ItemKind
import io.github.enricof64.eri.tasks.domain.ItemWho
import io.github.enricof64.eri.tasks.domain.Dues
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.ui.ItemsUi
import io.github.enricof64.eri.tasks.ui.TicketSource
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.datetime.TimeZone
import org.jetbrains.compose.resources.stringResource

/** What the phone does with the filters and the taps of «All». */
class ItemsActions(
    val onKind: (ItemKind?) -> Unit,
    val onProject: (String?) -> Unit,
    val onDue: (ItemDue) -> Unit,
    val onWho: (ItemWho) -> Unit,
    val onClear: () -> Unit,
    /** A task: its local detail (works offline). */
    val onOpenTask: (localId: String) -> Unit,
)

/**
 * «All» (Tutto): the person's tasks and tickets in ONE list, a type chip on each row (Task / Ticket), filters by type, project,
 * date and assignee. Tasks come from the phone and work offline; tickets need the network and show the last answer marked
 * «not updated». A ticket opens in ERI Brain (the `brain://work/…` link); nothing is copied into a personal list.
 */
@OptIn(ExperimentalLayoutApi::class)
@Composable
fun ItemsScreen(ui: ItemsUi, online: Boolean, relativeAgo: (Long) -> String, onMenu: () -> Unit, actions: ItemsActions,
                zone: TimeZone = TimeZone.currentSystemDefault()) {
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    val today = io.github.enricof64.eri.tasks.domain.TaskBoard.today(kotlin.time.Clock.System.now(), zone)
    Column(Modifier.fillMaxSize().background(c.bg)) {
        TaskTopBar(onMenu)
        ScreenHeading(stringResource(Res.string.items_title), stringResource(Res.string.items_subtitle))
        FilterBar(ui, actions)
        val note = when {
            ui.tickets == TicketSource.Cached ->
                stringResource(Res.string.items_tickets_cached, ui.ticketsAt?.let(relativeAgo).orEmpty())
            ui.tickets == TicketSource.None && ui.loaded && !ui.loading && ui.filter.kind != ItemKind.Task ->
                if (online) null else stringResource(Res.string.items_tickets_none)
            ui.partial -> stringResource(Res.string.items_partial)
            else -> null
        }
        if (note != null) Banner(note)
        LazyColumn(contentPadding = PaddingValues(horizontal = 14.dp, vertical = 6.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            if (ui.rows.isEmpty() && ui.loaded) item {
                Text(stringResource(if (ui.filter.active) Res.string.items_empty_filtered else Res.string.items_empty),
                    style = BrainType.bodySmall, color = c.t2, modifier = Modifier.padding(8.dp))
            }
            items(ui.rows, key = { it.id }) { r ->
                val link = if (r.kind == ItemKind.Ticket) WorkTaskRules.safeLink(r.link) else null
                val cd = if (r.kind == ItemKind.Ticket) stringResource(Res.string.items_open_ticket_cd, r.key.orEmpty(), r.title)
                else stringResource(Res.string.items_open_task_cd, r.title)
                Row(
                    Modifier.fillMaxWidth().heightIn(min = 56.dp).clip(RoundedCornerShape(Radii.row))
                        .clickable(enabled = r.localId != null || link != null, role = Role.Button) {
                            if (r.localId != null) actions.onOpenTask(r.localId) else link?.let { runCatching { uri.openUri(it) } }
                        }
                        .semantics { contentDescription = cd }
                        .padding(horizontal = 10.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    // a ticket wears the Work tint (lilac), a task its own (aqua): the type is readable at a glance and by name
                    TypeChip(r.kind)
                    Column(Modifier.weight(1f)) {
                        Text(r.title, style = BrainType.body, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                        val meta = listOfNotNull(r.key, r.projectName).joinToString(" · ")
                        if (meta.isNotBlank()) Text(meta, style = BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    r.due?.let { d ->
                        val v = Dues.parse(d, zone)
                        Text(v?.let { dueText(it, today) } ?: d.take(10), style = BrainType.mono, color = if (r.overdue) c.rose else c.t3)
                    }
                }
            }
        }
    }
}

@Composable
private fun TypeChip(kind: ItemKind) {
    val c = BrainTheme.colors
    val ticket = kind == ItemKind.Ticket
    MetaChip(stringResource(if (ticket) Res.string.item_type_ticket else Res.string.item_type_task), null, if (ticket) c.lilac else c.aqua, dot = true)
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun FilterBar(ui: ItemsUi, a: ItemsActions) {
    val f = ui.filter
    FlowRow(Modifier.fillMaxWidth().padding(horizontal = 14.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
        verticalArrangement = Arrangement.spacedBy(0.dp)) {
        FilterChip(selected = f.kind == null, onClick = { a.onKind(null) }, label = { Text(stringResource(Res.string.items_filter_all_types)) })
        FilterChip(selected = f.kind == ItemKind.Task, onClick = { a.onKind(ItemKind.Task) }, label = { Text(stringResource(Res.string.item_type_task)) })
        FilterChip(selected = f.kind == ItemKind.Ticket, onClick = { a.onKind(ItemKind.Ticket) }, label = { Text(stringResource(Res.string.item_type_ticket)) })
        MenuChip(
            current = ui.projects.firstOrNull { it.id == f.projectId }?.name ?: if (f.projectId != null) stringResource(Res.string.project_unknown)
            else stringResource(Res.string.items_filter_all_projects),
            active = f.projectId != null,
            options = listOf<Pair<String?, String>>(null to stringResource(Res.string.items_filter_all_projects)) +
                ui.projects.map { p: ProjectChoice -> p.id to p.label },
            onPick = a.onProject,
        )
        val dueLabels = listOf(ItemDue.Any to stringResource(Res.string.items_filter_any_due), ItemDue.Overdue to stringResource(Res.string.items_filter_due_overdue),
            ItemDue.Today to stringResource(Res.string.items_filter_due_today), ItemDue.Week to stringResource(Res.string.items_filter_due_week),
            ItemDue.None to stringResource(Res.string.items_filter_due_none))
        MenuChip(dueLabels.first { it.first == f.due }.second, f.due != ItemDue.Any, dueLabels, a.onDue)
        val whoLabels = listOf(ItemWho.Anyone to stringResource(Res.string.items_filter_anyone), ItemWho.Me to stringResource(Res.string.items_filter_me),
            ItemWho.Unassigned to stringResource(Res.string.items_filter_unassigned))
        MenuChip(whoLabels.first { it.first == f.who }.second, f.who != ItemWho.Anyone, whoLabels, a.onWho)
        if (f.active) TextButton(onClick = a.onClear) { Text(stringResource(Res.string.items_filter_clear)) }
    }
}

/** A chip that opens a menu of [options] (value to label); [active] = a filter is set. */
@Composable
private fun <T> MenuChip(current: String, active: Boolean, options: List<Pair<T, String>>, onPick: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        if (active) FilterChip(selected = true, onClick = { open = true }, label = { Text(current, maxLines = 1) })
        else AssistChip(onClick = { open = true }, label = { Text(current, maxLines = 1) })
        DropdownMenu(expanded = open, onDismissRequest = { open = false }) {
            options.forEach { (v, label) -> DropdownMenuItem(text = { Text(label) }, onClick = { open = false; onPick(v) }) }
        }
    }
}
