// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketDraft
import io.github.enricof64.eri.shared.work.TicketDraftRules
import io.github.enricof64.eri.shared.work.TicketDraftSnapshot
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.BrainCard
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.components.BrainSegmented
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space as Gap
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

/** The default name of a status (the server's custom names win when known). */
@Composable
fun statusName(status: String, category: String, workflow: List<io.github.enricof64.eri.shared.work.WorkflowStatus>? = null): String {
    workflow?.firstOrNull { it.id == status }?.name?.takeIf { it.isNotBlank() && workflow !== WorkRules.DEFAULT_WORKFLOW }?.let { return it }
    return stringResource(
        when (status.ifBlank { category }) {
            "backlog" -> Res.string.work_st_backlog
            "todo", "unstarted" -> Res.string.work_st_todo
            "in_progress", "started" -> Res.string.work_st_in_progress
            "in_review", "review" -> Res.string.work_st_in_review
            "done" -> Res.string.work_st_done
            "cancelled" -> Res.string.work_st_cancelled
            else -> when (category) {
                "started" -> Res.string.work_st_in_progress
                "review" -> Res.string.work_st_in_review
                "done" -> Res.string.work_st_done
                "cancelled" -> Res.string.work_st_cancelled
                "backlog" -> Res.string.work_st_backlog
                else -> Res.string.work_st_todo
            }
        },
    )
}

@Composable
private fun categoryName(cat: String): String = statusName("", cat)

/**
 * «Nuovo ticket» in the space's accent (SPEC §84): a pill FAB over the list's
 * bottom-right corner. The grey full-width button it replaces read as disabled.
 */
@Composable
fun NewTicketFab(space: Space, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val tint = workTint(space)
    val label = stringResource(Res.string.work_new_ticket)
    Row(
        modifier.heightIn(min = 52.dp).shadow(6.dp, CircleShape).clip(CircleShape).background(tint)
            .clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = label }
            .padding(horizontal = 18.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        // the accent is light in the dark theme and deep in the light one: text in the opposite ink
        val ink = if (BrainTheme.colors.isDark) BrainTheme.colors.bg else Color.White
        Icon(Icons.Rounded.Add, null, tint = ink, modifier = Modifier.size(20.dp))
        Text(label, style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = ink)
    }
}

/** Ticket (mockup): Miei · Tutti i progetti · Board, and «Nuovo ticket». */
@Composable
fun WorkTickets(
    vm: WorkViewModel, ui: WorkUi, space: Space, onTicket: (String) -> Unit,
    /** SPEC §131: the view model of a project's space (a new ticket is filed there); [vm] with one space. */
    vmFor: (String) -> WorkViewModel = { vm },
    refreshAll: () -> Unit = vm::refreshAllOpen,
) {
    val c = BrainTheme.colors
    var view by rememberSaveable { mutableStateOf(0) }
    var creating by remember { mutableStateOf(false) }
    LaunchedEffect(space.id) { if (ui.allOpen.data == null) refreshAll() }
    val names = ui.projects.data.orEmpty().associate { it.id to it.name }
    Box(Modifier.fillMaxSize()) {
    Column(Modifier.fillMaxSize()) {
        BrainSegmented(
            listOf(stringResource(Res.string.work_tickets_mine), stringResource(Res.string.work_tickets_all), stringResource(Res.string.work_tickets_board)),
            view, { view = it }, Modifier.padding(horizontal = Gap.margin, vertical = 6.dp).heightIn(min = 44.dp),
        )
        if (view == 2) {
            Board(ui.allOpen.data, ui.allOpen.error, header = {}, footer = { Spacer(Modifier.height(FAB_CLEARANCE)) }, onTicket = onTicket, projectNames = names)
        } else {
            val part = if (view == 0) ui.mine else ui.allOpen
            LazyColumn(
                Modifier.fillMaxSize(),
                contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 6.dp, bottom = Gap.xxl),
                verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
            ) {
                item {
                    BrainCard {
                        val list = part.data
                        when {
                            list == null && part.error != null -> Text(describeWorkError(part.error), style = BrainType.bodySmall, color = c.t2)
                            list == null -> { SkeletonLine(0.9f); Spacer(Modifier.height(8.dp)); SkeletonLine(0.6f) }
                            list.isEmpty() -> Text(stringResource(if (view == 0) Res.string.work_assigned_none else Res.string.work_tickets_none), style = BrainType.bodySmall, color = c.t2)
                            else -> list.sortedWith(compareBy<Ticket> { it.due ?: "9999" }.thenByDescending { it.updatedAt.orEmpty() }).forEach { t ->
                                TicketRow(t, listOfNotNull(t.key, names[t.project?.id], statusName(t.status, t.statusCategory)).joinToString(" · ")) { onTicket(t.id.ifBlank { t.key }) }
                            }
                        }
                    }
                }
                if (view == 0) item { Text(stringResource(Res.string.work_tickets_in_task), style = BrainType.meta, color = c.t3) }
                item { Spacer(Modifier.height(FAB_CLEARANCE)) }
            }
        }
    }
    NewTicketFab(space, { creating = true }, Modifier.align(Alignment.BottomEnd).padding(end = Gap.margin, bottom = 14.dp))
    }
    if (creating) TicketEditor(vm, ui, space, ticket = null, projectId = null, onDismiss = { creating = false }, vmFor = vmFor)
}

/** Room under a list so its last row is not under the FAB. */
internal val FAB_CLEARANCE = 72.dp

/** Open tickets by board column (In corso · Da fare · In revisione · Backlog). */
@Composable
fun Board(
    tickets: List<Ticket>?,
    error: Throwable?,
    header: @Composable () -> Unit,
    footer: @Composable () -> Unit,
    onTicket: (String) -> Unit,
    projectNames: Map<String, String> = emptyMap(),
) {
    val c = BrainTheme.colors
    LazyColumn(
        Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = Gap.margin, end = Gap.margin, top = 6.dp, bottom = Gap.xxl),
        verticalArrangement = Arrangement.spacedBy(Gap.cardGap),
    ) {
        item { header() }
        when {
            tickets == null && error != null -> item { Text(describeWorkError(error), style = BrainType.bodySmall, color = c.t2) }
            tickets == null -> item { BrainCard { SkeletonLine(0.8f) } }
            else -> WorkRules.board(tickets).forEach { (cat, list) ->
                if (list.isEmpty() && cat == "backlog") return@forEach
                item(key = cat) {
                    BrainCard {
                        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            DataDot(statusColor(cat), size = 8.dp)
                            Overline(categoryName(cat), Modifier.weight(1f))
                            Text(list.size.toString(), style = BrainType.mono, color = c.t3)
                        }
                        Spacer(Modifier.height(6.dp))
                        if (list.isEmpty()) Text("—", style = BrainType.meta, color = c.t3)
                        list.forEach { t ->
                            TicketRow(t, listOfNotNull(t.key, projectNames[t.project?.id]).joinToString(" · ")) { onTicket(t.id.ifBlank { t.key }) }
                        }
                    }
                }
            }
        }
        item { footer() }
    }
}

@Composable
internal fun typeName(t: String): String = stringResource(
    when (t) { "bug" -> Res.string.work_type_bug; "feature" -> Res.string.work_type_feature; "chore" -> Res.string.work_type_chore; "question" -> Res.string.work_type_question; else -> Res.string.work_type_task },
)

@Composable
internal fun priorityName(p: String): String = stringResource(
    when (p) { "low" -> Res.string.work_prio_low; "medium" -> Res.string.work_prio_medium; "high" -> Res.string.work_prio_high; "urgent" -> Res.string.work_prio_urgent; else -> Res.string.work_prio_none },
)

/**
 * Create (with the project to file it in) or edit (versioned: the version read
 * goes with the PATCH, a stale one is refused and the newest ticket reloaded).
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun TicketEditor(
    vm: WorkViewModel, ui: WorkUi, space: Space, ticket: Ticket?, projectId: String?, onDismiss: () -> Unit,
    /** The view model of the chosen project's space (SPEC §131); [vm] inside one space. */
    vmFor: (String) -> WorkViewModel = { vm },
) {
    val c = BrainTheme.colors
    val projects = ui.projects.data.orEmpty()
    var pid by rememberSaveable { mutableStateOf(projectId ?: projects.firstOrNull()?.id) }
    var title by rememberSaveable { mutableStateOf(ticket?.title.orEmpty()) }
    var body by rememberSaveable { mutableStateOf(ticket?.body.orEmpty()) }
    var type by rememberSaveable { mutableStateOf(ticket?.type ?: "task") }
    var prio by rememberSaveable { mutableStateOf(ticket?.priority ?: "none") }
    var toMe by rememberSaveable { mutableStateOf(ticket == null) }
    var due by rememberSaveable { mutableStateOf(ticket?.due?.take(10).orEmpty()) }
    var preview by rememberSaveable { mutableStateOf(false) }
    // one key per sheet: a retried «Crea» returns the first ticket instead of a second one
    val idem = rememberSaveable { "app-" + newIdempotencyKey() }
    val created = stringResource(Res.string.work_ticket_created)
    val saved = stringResource(Res.string.work_ticket_saved)
    val savedAt by rememberUpdatedState(ui.saved)
    val opened = remember { ui.saved }

    // ticket #46: a draft of the create form, kept on the device across an
    // accidental dismiss (back, outside tap, ✕) and offered back on reopen.
    // Not for the editor (an existing ticket is already saved server-side).
    val host = LocalWorkHost.current
    val draftKey = remember(space.id, projectId) { TicketDraftRules.key(space.id, projectId) }
    val draftStore = remember(vm) { host.ticketDrafts(vm.profileId) }
    val existingDraft = remember(draftKey) { if (ticket == null) draftStore.load(draftKey) else null }
    var draftPending by remember(draftKey) { mutableStateOf(existingDraft != null) }
    // true once the draft should no longer be written: created, or «Nuovo» explicitly discarded it
    var draftSettled by remember(draftKey) { mutableStateOf(false) }
    if (draftPending && existingDraft != null) {
        AlertDialog(
            onDismissRequest = { draftPending = false },
            title = { Text(stringResource(Res.string.work_draft_found)) },
            confirmButton = {
                TextButton(onClick = {
                    val d = existingDraft
                    title = d.title
                    body = d.body
                    if (d.type in WorkRules.TYPES) type = d.type
                    if (d.priority in WorkRules.PRIORITIES) prio = d.priority
                    toMe = d.assignToMe
                    due = d.due
                    if (projectId == null) d.projectId?.takeIf { p -> projects.any { it.id == p } }?.let { pid = it }
                    draftPending = false
                }) { Text(stringResource(Res.string.work_draft_resume)) }
            },
            dismissButton = {
                TextButton(onClick = { draftStore.clear(draftKey); draftSettled = true; draftPending = false }) { Text(stringResource(Res.string.work_draft_discard)) }
            },
        )
    }
    LaunchedEffect(savedAt) {
        if (savedAt != opened) {
            if (ticket == null) { draftStore.clear(draftKey); draftSettled = true }
            onDismiss()
        }
    }
    // persisted once the resume/new choice is made (or there was nothing to choose)
    LaunchedEffect(title, body, type, prio, toMe, due, pid, draftPending, draftSettled) {
        if (ticket == null && !draftPending && !draftSettled) {
            delay(300)
            draftStore.save(draftKey, TicketDraftSnapshot(pid, title, body, type, prio, toMe, due))
        }
    }
    // a dismiss (back, outside tap, ✕) can land inside the debounce window above: flush immediately
    val flushSnapshot by rememberUpdatedState(TicketDraftSnapshot(pid, title, body, type, prio, toMe, due))
    val flushGuard by rememberUpdatedState(ticket == null && !draftPending && !draftSettled)
    DisposableEffect(draftKey) {
        onDispose { if (flushGuard) draftStore.save(draftKey, flushSnapshot) }
    }
    val dueOk = due.isBlank() || Regex("^\\d{4}-\\d{2}-\\d{2}$").matches(due)
    // SPEC §84: files chosen while creating go up right after the ticket exists
    val files = remember { mutableStateListOf<PickedFile>() }
    val tooBig = stringResource(Res.string.work_att_too_big)
    val picker = host.rememberFilePicker(onPicked = { files.addAll(it) }, onTooBig = { vm.tell(tooBig.replace("%1\$s", it)) })
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true), containerColor = c.bg) {
        Column(
            Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp).padding(bottom = 24.dp).navigationBarsPadding(),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Text(stringResource(if (ticket == null) Res.string.work_new_ticket else Res.string.work_edit_ticket), style = BrainType.cardTitle, color = c.t1)
            if (ticket == null) {
                Overline(stringResource(Res.string.work_f_project))
                if (projects.isEmpty()) Text(stringResource(Res.string.work_projects_none), style = BrainType.meta, color = c.t3)
                Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    projects.forEach { p -> BrainChip(p.name, p.id == pid, { pid = p.id }, Modifier.heightIn(min = 44.dp).padding(vertical = 6.dp)) }
                }
            }
            OutlinedTextField(title, { title = it.take(200) }, Modifier.fillMaxWidth(), singleLine = true, label = { Text(stringResource(Res.string.work_f_title)) })
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                TextButton(onClick = { preview = false }, Modifier.weight(1f)) {
                    Text(stringResource(Res.string.work_md_write), fontWeight = if (!preview) FontWeight.SemiBold else FontWeight.Normal)
                }
                TextButton(onClick = { preview = true }, Modifier.weight(1f)) {
                    Text(stringResource(Res.string.work_md_preview), fontWeight = if (preview) FontWeight.SemiBold else FontWeight.Normal)
                }
            }
            if (!preview) {
                OutlinedTextField(body, { body = it }, Modifier.fillMaxWidth(), minLines = 3, label = { Text(stringResource(Res.string.work_f_body)) })
            } else {
                if (body.isBlank()) Text(stringResource(Res.string.work_md_preview_empty), style = BrainType.bodySmall, color = c.t3) else TicketMarkdown(body, Modifier.fillMaxWidth())
            }
            Overline(stringResource(Res.string.work_f_type))
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                WorkRules.TYPES.forEach { x -> BrainChip(typeName(x), x == type, { type = x }, Modifier.heightIn(min = 44.dp).padding(vertical = 6.dp)) }
            }
            Overline(stringResource(Res.string.work_f_priority))
            Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                WorkRules.PRIORITIES.forEach { x -> BrainChip(priorityName(x), x == prio, { prio = x }, Modifier.heightIn(min = 44.dp).padding(vertical = 6.dp)) }
            }
            if (ticket == null) BrainChip(stringResource(Res.string.work_assign_me), toMe, { toMe = !toMe }, Modifier.heightIn(min = 44.dp).padding(vertical = 6.dp))
            OutlinedTextField(due, { due = it.take(10) }, Modifier.fillMaxWidth(), singleLine = true, isError = !dueOk,
                label = { Text(stringResource(Res.string.work_f_due_hint)) })
            if (ticket == null) {
                if (picker != null) {
                    PendingFiles(files, onAdd = { picker.choose() }, onRemove = { files.remove(it) })
                    picker.Menu()
                }
            }
            BrainButton(
                stringResource(if (ticket == null) Res.string.work_create else Res.string.work_save),
                {
                    val p = pid
                    if (ticket == null && p != null) {
                        vmFor(p).create(p, TicketDraft(title = title.trim(), body = body.ifBlank { null }, type = type, priority = prio,
                            assignee = if (toMe) "me" else null, due = due.ifBlank { null }), idem, created, files.toList())
                    } else if (ticket != null) {
                        vm.update(ticket.id.ifBlank { ticket.key }, TicketDraft(
                            title = title.trim().takeIf { it != ticket.title },
                            body = body.takeIf { it != ticket.body },
                            type = type.takeIf { it != ticket.type },
                            priority = prio.takeIf { it != ticket.priority },
                            due = due.takeIf { it != ticket.due?.take(10).orEmpty() }?.ifBlank { null },
                            version = ticket.version,
                        ), saved)
                    }
                },
                enabled = title.isNotBlank() && dueOk && (ticket != null || pid != null),
                height = 44.dp, modifier = Modifier.fillMaxWidth(),
            )
        }
    }
}

/** One key per «Nuovo ticket» sheet: a retried «Crea» returns the first ticket instead of a second one. */
@OptIn(kotlin.uuid.ExperimentalUuidApi::class)
private fun newIdempotencyKey(): String = kotlin.uuid.Uuid.random().toString()
