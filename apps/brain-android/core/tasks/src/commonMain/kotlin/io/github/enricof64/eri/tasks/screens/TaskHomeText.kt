// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.tasks.screens

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.tasks.domain.BoardRow
import io.github.enricof64.eri.tasks.domain.BoardView
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import io.github.enricof64.eri.tasks.domain.ParsedQuickAdd
import io.github.enricof64.eri.tasks.resources.Res
import io.github.enricof64.eri.tasks.resources.*
import io.github.enricof64.eri.tasks.sync.SyncStatus
import io.github.enricof64.eri.tasks.ui.TasksUi
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource

// The words of the phone's task screen (Android's `TasksHome`): the title and subtitle of a view, the line of the quick add
// target, the banner under the title and the sync line of the drawer. Pure text over [TasksUi]; the host only supplies
// what is the phone's (the relative time).

/** The placeholder of the quick-add line. */
@Composable
fun homeQuickHint(): String = stringResource(Res.string.quick_hint)

@Composable
fun homeTitle(ui: TasksUi): String = when (val v = ui.view) {
    BoardView.Inbox -> stringResource(Res.string.view_inbox)
    BoardView.Today -> stringResource(Res.string.view_today)
    BoardView.Upcoming -> stringResource(Res.string.view_upcoming)
    BoardView.Overdue -> stringResource(Res.string.view_overdue)
    BoardView.Completed -> stringResource(Res.string.view_completed)
    BoardView.Assigned -> stringResource(Res.string.view_assigned)
    is BoardView.InList -> ui.lists.firstOrNull { it.id == v.listId }?.name ?: stringResource(Res.string.list)
    is BoardView.Label -> "#" + v.name
    is BoardView.Search -> stringResource(Res.string.search)
}

/** «Tuesday 14 October · 2 of 6 done» on Today; «N tasks» elsewhere (+ who a shared list is shared with). */
@Composable
fun homeSubtitle(ui: TasksUi): String {
    val n = ui.rows.count { it is BoardRow.Item && !it.task.fields.done }
    return when (val v = ui.view) {
        BoardView.Today -> stringResource(Res.string.today_subtitle, longDate(systemToday()), ui.progress.first, ui.progress.second)
        is BoardView.InList -> {
            val l = ui.lists.firstOrNull { it.id == v.listId }
            val others = l?.members?.filter { it.userId == null || it.userId != ui.me }?.map { it.displayName }.orEmpty()
            val base = pluralStringResource(Res.plurals.task_count, n, n)
            when {
                l == null -> base
                l.isShared && others.isNotEmpty() -> base + " · " + stringResource(Res.string.shared_with_names, others.joinToString(", "))
                l.shared && l.owner != null -> base + " · " + stringResource(Res.string.shared_by, l.owner!!)
                else -> base
            }
        }
        BoardView.Completed -> pluralStringResource(Res.plurals.task_count, ui.rows.count { it is BoardRow.Item }, ui.rows.count { it is BoardRow.Item })
        else -> pluralStringResource(Res.plurals.task_count, n, n)
    }
}

/** The list a quick-added task goes to: the one written (#list), the list on screen, else the default one. */
@Composable
fun homeQuickTarget(ui: TasksUi, q: ParsedQuickAdd?): QuickTarget? {
    if (q == null) return null
    val l = q.listName?.let { n -> ui.lists.firstOrNull { NaturalQuickAdd.fold(it.name) == NaturalQuickAdd.fold(n) } }
        ?: (ui.view as? BoardView.InList)?.let { v -> ui.lists.firstOrNull { it.id == v.listId } }
        ?: ui.lists.firstOrNull { it.id == ui.defaultListId }
        ?: return null
    return QuickTarget(l.name, listDot(l))
}

@Composable
fun homeBanner(status: SyncStatus, online: Boolean): String? = when {
    status.error == "tasks.not_configured" -> stringResource(Res.string.not_configured_banner)
    !online || status.offline -> stringResource(Res.string.offline_banner)
    else -> null
}

/** «Synced with Nextcloud · 2 min ago», «Offline · 3 to send»... [relativeAgo] formats the last sync (epoch ms) the phone's way. */
@Composable
fun homeSyncLine(status: SyncStatus, online: Boolean, backend: String?, relativeAgo: (Long) -> String): String {
    // an unknown store (a backend registered later) shows its own slug, not "Nextcloud"
    val store = when {
        backend.isNullOrBlank() || backend == "caldav" -> stringResource(Res.string.sync_store_nextcloud)
        backend.startsWith("vikunja") -> stringResource(Res.string.sync_store_vikunja)
        else -> backend.replaceFirstChar { it.uppercase() }
    }
    val ago = status.lastSyncAt?.let(relativeAgo)
    return when {
        status.error == "tasks.not_configured" -> stringResource(Res.string.sync_not_linked)
        !online || status.offline -> if (status.pending > 0) stringResource(Res.string.sync_offline_pending, status.pending)
            else stringResource(Res.string.sync_offline)
        status.error != null -> stringResource(Res.string.sync_error_short)
        ago != null -> stringResource(Res.string.sync_ok_ago, store, ago)
        else -> stringResource(Res.string.sync_ok, store)
    }
}
