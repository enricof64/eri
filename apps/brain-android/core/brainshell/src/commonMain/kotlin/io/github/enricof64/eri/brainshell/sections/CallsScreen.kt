// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.CallMade
import androidx.compose.material.icons.automirrored.rounded.CallReceived
import androidx.compose.material.icons.automirrored.rounded.Notes
import androidx.compose.material.icons.rounded.Call
import androidx.compose.material.icons.rounded.Event
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import io.github.enricof64.eri.brainshell.nav.AppSection
import io.github.enricof64.eri.brainshell.nav.SectionNav
import io.github.enricof64.eri.brainshell.resources.*
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.today.errorMessage
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

// Chiamate: the summaries of the phone calls (Android's screen, SPEC 604).

/** How a status reads on the list and in the detail. */
@Composable
private fun statusLabel(s: String): String = when (s) {
    "queued" -> stringResource(Res.string.cl_st_queued)
    "processing" -> stringResource(Res.string.cl_st_processing)
    "done" -> stringResource(Res.string.cl_st_done)
    "empty" -> stringResource(Res.string.cl_st_empty)
    "excluded" -> stringResource(Res.string.cl_st_excluded)
    "failed" -> stringResource(Res.string.cl_st_failed)
    "undone" -> stringResource(Res.string.cl_st_undone)
    else -> s
}

/** «today · 09:12 · 5 min»: the day and the time as the host reads them ([dayLabel], [timeLabel]), the length of the call. */
@Composable
private fun whenLabel(c: CallRecord, dayLabel: ((String?) -> String)?, timeLabel: ((String) -> String)?): String {
    val d = c.startedAt ?: return ""
    val time = timeLabel?.invoke(d) ?: SectionDates.time(d).orEmpty()
    val day = dayLabel?.invoke(d) ?: shortDate(d.take(10))
    val secs = c.durationS
    val length = secs?.let { s -> " · " + if (s >= 60) stringResource(Res.string.cl_minutes, (s / 60).toInt()) else stringResource(Res.string.cl_seconds, s.toInt()) }
    return day + (if (time.isNotBlank()) " · $time" else "") + (length ?: "")
}

/**
 * Chiamate. [importStatus] = what the phone says about its import of the recordings and the button «Scan now» (Android only; null = no
 * import on this platform, nothing is drawn). [dayLabel] / [timeLabel] = how a date and a time read (Android: «today», «3 days ago», the
 * device's clock); without them, the short date of the sections and `HH:mm`. [onOpenContact] = what «Open contact» does on this platform (null = no such button: the host has no
 * Contatti to go to); the link of a notification (`brain://calls/<id>`) comes through [SectionNav].
 */
@Composable
fun CallsScreen(
    controller: CallsController,
    importStatus: (@Composable (scanning: Boolean, onScan: () -> Unit) -> Unit)? = null,
    dayLabel: ((String?) -> String)? = null,
    timeLabel: ((String) -> String)? = null,
    onOpenContact: ((id: String, name: String?) -> Unit)? = null,
) {
    val ui by controller.state.collectAsStateWithLifecycle()
    LaunchedEffect(controller) { controller.start() }
    val notice = ui.notice
    val failed = (notice as? CallNotice.Failed)?.let { errorMessage(it.kind) }
    SnackMessage(
        when (notice) {
            null -> null
            CallNotice.Undone -> stringResource(Res.string.cl_undone)
            CallNotice.Deleted -> stringResource(Res.string.cl_deleted)
            CallNotice.TaskCreated -> stringResource(Res.string.cl_task_created)
            is CallNotice.Scan -> notice.text
            is CallNotice.Failed -> failed.orEmpty()
        },
        controller::noticeShown,
    )
    // brain://calls/<id> (the «Call saved» notification)
    val navArg by SectionNav.arg.collectAsStateWithLifecycle()
    LaunchedEffect(navArg) {
        val r = navArg ?: return@LaunchedEffect
        if (r.section == AppSection.CHIAMATE) {
            r.callId?.let { controller.open(it) }
            SectionNav.consumeArg(r)
        }
    }
    ListDetail(
        hasSelection = ui.selected != null,
        onCloseDetail = { controller.open(null) },
        list = { _ ->
            Column(Modifier.fillMaxSize()) {
                SectionHeader(stringResource(Res.string.sec_calls_title), stringResource(Res.string.cl_subtitle)) {
                    IconButton(onClick = { controller.reload() }) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.cl_refresh)) }
                }
                importStatus?.invoke(ui.scanning, controller::scanNow)
                KnowledgeBox(ui.list, onRetry = { controller.reload() }, refreshable = true) { list, _ ->
                    if (list.isEmpty()) EmptyHint(Icons.Rounded.Call, stringResource(Res.string.cl_none))
                    else LazyColumn(Modifier.fillMaxSize(), contentPadding = ListBottomPadding) {
                        items(list, key = { it.id }) { c -> CallRow(c, c.id == ui.selected?.id, dayLabel, timeLabel) { controller.open(c.id, c) } }
                    }
                }
            }
        },
        detail = { wide -> ui.selected?.let { CallDetailPane(it, ui, wide, controller, dayLabel, timeLabel, onOpenContact) } },
        emptyDetail = { EmptyHint(Icons.Rounded.Call, stringResource(Res.string.cl_pick)) },
    )
}

@Composable
private fun CallRow(c: CallRecord, selected: Boolean, dayLabel: ((String?) -> String)?, timeLabel: ((String) -> String)?, onClick: () -> Unit) {
    DirectoryRow(
        callLabel(c), selected, onClick,
        leading = {
            LeadingTile(
                if (c.isOutgoing) Icons.AutoMirrored.Rounded.CallMade else Icons.AutoMirrored.Rounded.CallReceived,
                tint = if (c.status == "failed") BrainTheme.colors.rose else BrainTheme.colors.t2,
            )
        },
        meta = whenLabel(c, dayLabel, timeLabel),
        body = c.summary?.summary ?: c.error,
        trailing = { Tag(statusLabel(c.status), if (c.status == "done") BrainTheme.colors.aqua else BrainTheme.colors.t3) },
    )
}

/** Who it was: the contact's name, else the number, else «Unknown number» (the model's label said it in Italian only). */
@Composable
private fun callLabel(c: CallRecord): String =
    c.contactName?.takeIf { it.isNotBlank() } ?: c.e164 ?: c.number ?: stringResource(Res.string.cl_unknown_number)

@Composable
private fun CallDetailPane(
    sel: CallRecord, ui: CallsUi, wide: Boolean, controller: CallsController,
    dayLabel: ((String?) -> String)?, timeLabel: ((String) -> String)?, onOpenContact: ((String, String?) -> Unit)?,
) {
    var confirmDelete by remember { mutableStateOf(false) }
    val day: @Composable (String) -> String = { d -> dayLabel?.invoke(d) ?: shortDate(d.take(10)) }
    Column(Modifier.fillMaxSize()) {
        if (ui.missing) {
            DetailTopBar(stringResource(Res.string.cl_not_found_title), wide, onBack = { controller.open(null) })
            EmptyHint(Icons.Rounded.Call, stringResource(Res.string.cl_not_found))
            return@Column
        }
        DetailTopBar(callLabel(sel), wide, onBack = { controller.open(null) })
        KnowledgeBox(ui.detail ?: Load.Loading, onRetry = { controller.open(sel.id) }) { c, _ ->
            Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.gutter), verticalArrangement = Arrangement.spacedBy(Space.lg)) {
                Column {
                    Text(
                        stringResource(if (c.isNote) Res.string.cl_note else if (c.isOutgoing) Res.string.cl_outgoing else Res.string.cl_incoming) + " · " + statusLabel(c.status),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(listOfNotNull(c.e164 ?: c.number, whenLabel(c, dayLabel, timeLabel)).joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    c.error?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.rose) }
                    c.saved?.let { sv ->
                        val monica = stringResource(Res.string.cl_where_monica)
                        val journal = stringResource(Res.string.cl_where_journal)
                        val where = listOfNotNull(if (sv.monicaActivity) monica else null, if (sv.journal) journal else null)
                        if (where.isNotEmpty()) Text(
                            stringResource(Res.string.cl_saved_in, where.joinToString(" " + stringResource(Res.string.cl_and) + " ")),
                            style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.aqua,
                        )
                    }
                }
                Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    c.contactId?.takeIf { it.isNotBlank() && onOpenContact != null }?.let { id ->
                        OutlinedButton(onClick = { onOpenContact?.invoke(id, c.contactName) }) { Text(stringResource(Res.string.cl_open_contact)) }
                    }
                    if (controller.canChange) {
                        if (c.canUndo) OutlinedButton(onClick = { controller.undo(c) }, enabled = !ui.busy) { Text(stringResource(Res.string.cl_undo)) }
                        TextButton(onClick = { confirmDelete = true }, enabled = !ui.busy) { Text(stringResource(Res.string.action_delete)) }
                    }
                }
                c.summary?.let { sm ->
                    sm.summary?.let { SectionCard(stringResource(Res.string.cl_summary), Icons.AutoMirrored.Rounded.Notes, BrainTheme.colors.amber) { Text(it, style = MaterialTheme.typography.bodyLarge) } }
                    if (sm.topics.isNotEmpty()) Text(sm.topics.joinToString(" · "), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.lilac)
                    if (sm.commitments.isNotEmpty() || sm.followUps.isNotEmpty()) SectionCard(stringResource(Res.string.cl_commitments), Icons.Rounded.TaskAlt, BrainTheme.colors.aqua) {
                        sm.commitments.forEach { MetaLine(listOfNotNull(it.who, it.due?.let { d -> day(d) }).joinToString(" · ").ifBlank { "—" }, it.what) }
                        sm.followUps.forEach { MetaLine(stringResource(Res.string.cl_to_do), it) }
                    }
                    if (sm.dates.isNotEmpty() || sm.amounts.isNotEmpty()) SectionCard(stringResource(Res.string.cl_dates_amounts), Icons.Rounded.Event, BrainTheme.colors.lilac) {
                        sm.dates.forEach { MetaLine(it.date ?: "", it.what) }
                        sm.amounts.forEach { MetaLine(it.amount ?: "", it.what) }
                    }
                    if (sm.tasks.isNotEmpty()) SectionCard(stringResource(Res.string.cl_tasks), Icons.Rounded.TaskAlt, BrainTheme.colors.rose) {
                        sm.tasks.forEach { t ->
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(t.title, style = MaterialTheme.typography.bodyMedium)
                                    t.due?.let { Text(day(it), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant) }
                                }
                                val done = (c.id + "/" + t.title) in ui.createdTasks
                                if (controller.canChange) TextButton(onClick = { controller.createTask(c, t.title, t.due) }, enabled = !done) {
                                    Text(stringResource(if (done) Res.string.cl_task_done else Res.string.cl_task_create))
                                }
                            }
                        }
                    }
                }
                c.transcript?.takeIf { it.isNotBlank() }?.let { tr ->
                    var open by rememberSaveable(c.id) { mutableStateOf(false) }
                    SectionCard(stringResource(Res.string.cl_transcript), Icons.AutoMirrored.Rounded.Notes, BrainTheme.colors.t2, trailing = {
                        TextButton(onClick = { open = !open }) { Text(stringResource(if (open) Res.string.cl_hide else Res.string.cl_show)) }
                    }) {
                        Text(if (open) tr else tr.take(240) + if (tr.length > 240) "…" else "", style = MaterialTheme.typography.bodyMedium)
                    }
                }
                if (c.audioDeleted == true) Text(stringResource(Res.string.cl_audio_deleted), style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.height(Space.xxl))
            }
        }
    }
    if (confirmDelete) ConfirmDialog(
        stringResource(Res.string.cl_delete_title), stringResource(Res.string.cl_delete_text),
        stringResource(Res.string.action_delete), onConfirm = { confirmDelete = false; controller.delete(sel) }, onDismiss = { confirmDelete = false }, destructive = true,
    )
}
