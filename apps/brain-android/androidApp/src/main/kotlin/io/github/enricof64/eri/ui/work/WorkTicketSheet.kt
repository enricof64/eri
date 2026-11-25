package io.github.enricof64.eri.ui.work

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.ImageDecoder
import android.net.Uri
import android.provider.OpenableColumns
import android.widget.Toast
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.gestures.rememberTransformableState
import androidx.compose.foundation.gestures.transformable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.outlined.Description
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.BrokenImage
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Edit
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.InsertDriveFile
import androidx.compose.material.icons.rounded.PhotoCamera
import androidx.compose.material.icons.rounded.PhotoLibrary
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.OutlinedTextFieldDefaults
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import io.github.enricof64.eri.R
import io.github.enricof64.eri.assist.vision.Jpeg
import io.github.enricof64.eri.assist.vision.PhotoFiles
import io.github.enricof64.eri.shared.assist.vision.ImageSizing
import io.github.enricof64.eri.shared.assist.vision.ImageSource
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.Ticket
import io.github.enricof64.eri.shared.work.TicketAttachment
import io.github.enricof64.eri.shared.work.TicketDraft
import io.github.enricof64.eri.shared.work.WorkRules
import io.github.enricof64.eri.shared.work.WorkflowStatus
import io.github.enricof64.eri.shared.work.EriStatus
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.DataDot
import io.github.enricof64.eri.ui.components.Overline
import io.github.enricof64.eri.ui.components.SkeletonLine
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Radii
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.InputStream
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.brainshell.resources.Res
import io.github.enricof64.eri.brainshell.resources.*

// The ticket, full screen (SPEC §77.2, §84): a top bar with the key and «edit»,
// a compact status selector, tappable fields with inline pickers, the
// description in a card (tap to edit), the attachments (thumbnails, tap for the
// full view, long press to delete), the comments with initials and time, and
// a composer pinned at the bottom with its attach button. A full-screen
// surface instead of a bottom sheet: nothing of the list shows through.

/** A ticket opened from a list, a notification or a deep link. */
@Composable
fun TicketSheet(vm: WorkViewModel, ui: WorkUi, space: Space, ref: String, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    LaunchedEffect(ref) { vm.openTicket(ref) }
    DisposableEffect(ref) { onDispose { TicketFiles.clear(ctx) } }
    var editing by remember { mutableStateOf(false) }
    val t = ui.ticket.data
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false),
    ) {
        Column(Modifier.fillMaxSize().background(c.bg).statusBarsPadding().navigationBarsPadding().imePadding()) {
            TicketTopBar(
                title = t?.let { listOfNotNull(it.key, ui.projects.data?.firstOrNull { p -> p.id == it.project?.id }?.name).joinToString(" · ") }.orEmpty(),
                canEdit = t != null && t.can?.edit != false,
                onClose = onDismiss,
                onEdit = { editing = true },
            )
            HorizontalDivider(thickness = 1.dp, color = c.line)
            when {
                t == null && ui.ticket.error != null -> Text(
                    describeWorkError(ctx, ui.ticket.error), style = BrainType.body, color = c.t1,
                    modifier = Modifier.padding(20.dp),
                )
                t == null -> Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) { SkeletonLine(0.5f); SkeletonLine(0.9f) }
                else -> TicketBody(vm, ui, t, onEdit = { editing = true }, modifier = Modifier.weight(1f))
            }
        }
    }
    if (editing && t != null) TicketEditor(vm, ui, space, ticket = t, projectId = t.project?.id, onDismiss = { editing = false })
}

@Composable
private fun TicketTopBar(title: String, canEdit: Boolean, onClose: () -> Unit, onEdit: () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
        IconButton(onClick = onClose) { Icon(Icons.Rounded.Close, stringResource(Res.string.work_close), tint = c.t1) }
        Text(title, style = BrainType.mono, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (canEdit) IconButton(onClick = onEdit) { Icon(Icons.Rounded.Edit, stringResource(Res.string.work_edit), tint = c.t1) }
    }
}

/** Where the files picked next go: the ticket (sent at once) or the comment being written (sent with it). */
private enum class PickFor { TICKET, COMMENT }

@Composable
private fun TicketBody(vm: WorkViewModel, ui: WorkUi, t: Ticket, onEdit: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val scope = rememberCoroutineScope()
    val pid = t.project?.id
    val wf = pid?.let { ui.workflows[it] } ?: WorkRules.DEFAULT_WORKFLOW
    val ref = t.id.ifBlank { t.key }
    val canEdit = t.can?.edit != false
    val canClose = t.can?.close != false
    val canComment = t.can?.comment != false
    val moved = stringResource(Res.string.work_ticket_moved)
    val updated = stringResource(Res.string.work_ticket_updated)
    val commented = stringResource(Res.string.work_ticket_commented)
    val attached = stringResource(Res.string.work_att_attached)
    val deleted = stringResource(Res.string.work_att_deleted)
    val tooBig = stringResource(Res.string.work_att_too_big)

    val pending = remember(t.id) { mutableStateListOf<PickedFile>() }
    var pickFor by remember { mutableStateOf(PickFor.TICKET) }
    val onPicked: (List<PickedFile>) -> Unit = { files ->
        if (files.isNotEmpty()) {
            if (pickFor == PickFor.COMMENT) pending.addAll(files) else vm.attach(ref, files, attached)
        }
    }
    val picker = rememberFilePicker(onPicked = onPicked, onTooBig = { name -> vm.tell(tooBig.format(name)) })
    var viewing by remember { mutableStateOf<TicketAttachment?>(null) }
    var closing by remember { mutableStateOf<WorkflowStatus?>(null) }
    var toDelete by remember { mutableStateOf<TicketAttachment?>(null) }
    val open: (TicketAttachment) -> Unit = { a ->
        if (a.isImage) viewing = a else scope.launch { openFile(ctx, vm, a) }
    }

    Column(modifier.fillMaxWidth()) {
        Column(
            Modifier.weight(1f).fillMaxWidth().verticalScroll(rememberScrollState()).padding(horizontal = 20.dp, vertical = 14.dp),
            verticalArrangement = Arrangement.spacedBy(14.dp),
        ) {
            Text(t.title, style = BrainType.screenTitle.copy(fontSize = BrainType.screenTitle.fontSize * 0.8f), color = c.t1)
            if (t.trust == "external") Text(stringResource(Res.string.work_ticket_external), style = BrainType.meta, color = c.amber)
            StatusSelector(t, wf, enabled = canEdit, canClose = canClose) { s ->
                // SPEC §85: closing a ticket of a project with a repository offers its PR
                if (s.category == "done" && ui.eri?.repo != null && t.open) closing = s
                else vm.transition(ref, s.id, t.version, moved)
            }
            // SPEC §423.3: an agent asked to close it; the agent never does, the status menu above is the person's
            if (WorkRules.proposedDone(t)) {
                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    MiniChip(stringResource(Res.string.work_proposed_done), dot = c.amber)
                    Text(stringResource(Res.string.work_proposed_done_explain), style = BrainType.meta, color = c.t2)
                    WorkRules.proposedDoneNote(t).takeIf { it.isNotBlank() }?.let { Text(stringResource(Res.string.work_proposed_done_note, it), style = BrainType.meta, color = c.t2) }
                }
            }
            FieldsCard(vm, ui, t, canEdit, onDue = onEdit) { draft -> vm.setField(ref, draft.copy(version = t.version), updated) }
            EriCard(vm, ui, t)
            DescriptionCard(t.body, canEdit, onEdit)
            AttachmentsSection(
                vm, WorkRules.ownFiles(t), canAdd = canEdit, canDelete = canEdit, uploading = ui.uploading,
                onAdd = { pickFor = PickFor.TICKET; picker.choose() }, onOpen = open, onDelete = { toDelete = it },
            )
            Overline(stringResource(Res.string.work_comments) + if (t.comments.isNotEmpty()) " · ${t.comments.size}" else "")
            if (t.comments.isEmpty()) Text(stringResource(Res.string.work_comments_none), style = BrainType.meta, color = c.t3)
            t.comments.forEach { cm ->
                val who = if (WorkRules.isEri(cm.author)) ERI_NAME
                    else ui.members.firstOrNull { it.userId == cm.author }?.displayName ?: cm.author ?: cm.authorExternal?.substringAfter(':')
                CommentRow(who, cm.createdAt, cm.body) {
                    val files = WorkRules.commentFiles(t, cm.id)
                    if (files.isNotEmpty()) AttachmentStrip(vm, files, canDelete = cm.mine || t.can?.delete == true, onOpen = open, onDelete = { toDelete = it })
                }
            }
        }
        if (canComment) {
            HorizontalDivider(thickness = 1.dp, color = c.line)
            Composer(
                pending = pending,
                onAttach = { pickFor = PickFor.COMMENT; picker.choose() },
                onRemove = { pending.remove(it) },
                onSend = { text ->
                    vm.comment(ref, text, commented, pending.toList())
                    pending.clear()
                },
            )
        }
    }
    picker.Menu()
    closing?.let { st ->
        val closedPr = stringResource(Res.string.work_close_pr_done)
        ClosePrDialog(
            suggested = ui.eri?.pr,
            repo = ui.eri?.repo?.let { r -> listOfNotNull(r.owner, r.repo).joinToString("/").ifBlank { r.url } },
            onPr = { pr -> vm.closeWithPr(ref, pr, st.id, closedPr); closing = null },
            onWithout = { vm.transition(ref, st.id, t.version, moved); closing = null },
            onDismiss = { closing = null },
        )
    }
    viewing?.let { a -> ImageViewer(vm, a, onDismiss = { viewing = null }) }
    toDelete?.let { a ->
        AlertDialog(
            onDismissRequest = { toDelete = null },
            title = { Text(stringResource(Res.string.work_att_delete_q, a.name.ifBlank { a.id })) },
            confirmButton = {
                TextButton(onClick = { vm.deleteAttachment(ref, a.id, deleted); toDelete = null }) {
                    Text(stringResource(Res.string.work_att_delete), color = c.rose)
                }
            },
            dismissButton = { TextButton(onClick = { toDelete = null }) { Text(stringResource(Res.string.work_cancel)) } },
        )
    }
}

/** The current status as one chip; a tap opens the workflow as a menu. */
@Composable
private fun StatusSelector(t: Ticket, wf: List<WorkflowStatus>, enabled: Boolean, canClose: Boolean, onPick: (WorkflowStatus) -> Unit) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    val name = statusName(t.status, t.statusCategory, wf)
    val cd = stringResource(Res.string.work_status_cd, name)
    Box {
        Row(
            Modifier.heightIn(min = 44.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape)
                .clickable(enabled = enabled, role = Role.DropdownList) { open = true }
                .semantics { contentDescription = cd }
                .padding(horizontal = 14.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            DataDot(statusColor(t.statusCategory), size = 8.dp)
            Text(name, style = BrainType.label, color = c.t1)
            if (enabled) Icon(Icons.Rounded.ExpandMore, null, tint = c.t2, modifier = Modifier.size(18.dp))
        }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.s1) {
            wf.filter { canClose || it.category !in WorkRules.CLOSED || it.id == t.status }.forEach { s ->
                DropdownMenuItem(
                    text = { Text(statusName(s.id, s.category, wf), style = BrainType.body, color = c.t1,
                        fontWeight = if (s.id == t.status) FontWeight.SemiBold else FontWeight.Normal) },
                    leadingIcon = { DataDot(statusColor(s.category), size = 8.dp) },
                    onClick = { open = false; if (s.id != t.status) onPick(s) },
                )
            }
        }
    }
}

/** Tipo · Priorità · Assegnato a · Scadenza · Obiettivo: each row opens its own picker. */
@Composable
private fun FieldsCard(vm: WorkViewModel, ui: WorkUi, t: Ticket, canEdit: Boolean, onDue: () -> Unit, onChange: (TicketDraft) -> Unit) {
    val c = BrainTheme.colors
    val ref = t.id.ifBlank { t.key }
    val updated = stringResource(Res.string.work_ticket_updated)
    val assignee = if (WorkRules.isEri(t.assignee)) ERI_NAME
        else ui.members.firstOrNull { it.userId == t.assignee }?.displayName ?: t.assignee ?: t.assigneeExternal?.substringAfter(':')
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.tile)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(Radii.tile))) {
        PickerRow(
            stringResource(Res.string.work_f_type), typeName(t.type), canEdit,
            WorkRules.TYPES.map { it to it }, selected = t.type, label = { typeName(it) },
        ) { onChange(TicketDraft(type = it)) }
        HorizontalDivider(Modifier.padding(horizontal = 16.dp), thickness = 1.dp, color = c.line)
        PickerRow(
            stringResource(Res.string.work_f_priority), priorityName(t.priority), canEdit,
            WorkRules.PRIORITIES.map { it to it }, selected = t.priority, label = { priorityName(it) },
        ) { onChange(TicketDraft(priority = it)) }
        HorizontalDivider(Modifier.padding(horizontal = 16.dp), thickness = 1.dp, color = c.line)
        val nobody = stringResource(Res.string.work_unassigned)
        // SPEC §85: ERI next to the people, when it may work on the ticket; picking it prepares a plan
        val eri = if (ui.eri?.available == true || WorkRules.isEri(t.assignee)) listOf(WorkRules.ERI to ERI_NAME) else emptyList()
        val people = listOf("" to nobody) + eri + ui.members.map { it.userId to (it.displayName ?: it.userId) }
        val planning = stringResource(Res.string.work_eri_plan_started)
        PickerRow(
            stringResource(Res.string.work_f_assignee), assignee ?: nobody, canEdit,
            people, selected = t.assignee.orEmpty(), label = { id -> people.firstOrNull { it.first == id }?.second ?: id },
        ) { id ->
            when {
                id.isBlank() -> vm.unassign(ref, t.version, updated)
                WorkRules.isEri(id) -> vm.startEri(ref, plan = true, done = planning)
                else -> onChange(TicketDraft(assignee = id))
            }
        }
        HorizontalDivider(Modifier.padding(horizontal = 16.dp), thickness = 1.dp, color = c.line)
        val due = t.due?.let { dueLabel(it) }
        FieldRow(stringResource(Res.string.work_f_due), due?.first ?: t.due?.take(10) ?: "—", due?.second ?: c.t1, canEdit, onDue)
        // Goal picker (SPEC §106)
        val projectId = t.project?.id
        if (projectId != null) {
            val goalsPart = ui.goals[projectId]
            if (goalsPart != null) {
                HorizontalDivider(Modifier.padding(horizontal = 16.dp), thickness = 1.dp, color = c.line)
                val noGoal = stringResource(Res.string.work_goal_no_goals)
                val goals = goalsPart.data?.goals.orEmpty()
                val goalOptions = listOf("" to noGoal) + goals.map { it.id to it.title }
                val currentGoalTitle = goals.firstOrNull { it.id == t.goalId }?.title ?: noGoal
                LaunchedEffect(projectId) {
                    vm.loadGoals(projectId)
                }
                PickerRow(
                    stringResource(Res.string.work_goal_label), currentGoalTitle, canEdit,
                    goalOptions, selected = t.goalId.orEmpty(),
                    label = { id -> goalOptions.firstOrNull { it.first == id }?.second ?: id },
                ) { goalId ->
                    vm.setTicketGoal(ref, goalId.takeIf { it.isNotBlank() }, t.version, updated)
                }
            }
        }
    }
}

@Composable
private fun FieldRow(name: String, value: String, valueColor: Color, enabled: Boolean, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val cd = stringResource(Res.string.work_field_cd, name, value)
    Row(
        Modifier.fillMaxWidth().heightIn(min = 48.dp)
            .then(if (enabled) Modifier.clickable(role = Role.Button, onClick = onClick).semantics { contentDescription = cd } else Modifier)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(name, style = BrainType.meta, color = c.t3, modifier = Modifier.weight(0.4f))
        Text(value, style = BrainType.bodySmall, color = valueColor, modifier = Modifier.weight(0.6f), maxLines = 1, overflow = TextOverflow.Ellipsis)
        if (enabled) Icon(Icons.Rounded.ExpandMore, null, tint = c.t3, modifier = Modifier.size(18.dp))
    }
}

@Composable
private fun PickerRow(
    name: String,
    value: String,
    enabled: Boolean,
    options: List<Pair<String, String>>,
    selected: String,
    label: @Composable (String) -> String,
    onPick: (String) -> Unit,
) {
    val c = BrainTheme.colors
    var open by remember { mutableStateOf(false) }
    Box {
        FieldRow(name, value, c.t1, enabled) { open = true }
        DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.s1) {
            options.forEach { (id, _) ->
                DropdownMenuItem(
                    text = { Text(label(id), style = BrainType.body, color = c.t1, fontWeight = if (id == selected) FontWeight.SemiBold else FontWeight.Normal) },
                    onClick = { open = false; if (id != selected) onPick(id) },
                )
            }
        }
    }
}

/** ERI's display name in the ticket (assignee, author of its replies). */
private const val ERI_NAME = "ERI"

/** Session states after which ERI is no longer on the ticket (a new start makes sense again). */
private val ERI_ENDED = setOf("finished", "discarded", "denied", "deleted", "error")

/**
 * ERI on the ticket (SPEC §85): «Prepara un piano» (first) and «Fai lavorare ERI»,
 * off with the reason when ERI cannot; once a session is on it, what it is doing,
 * «Apri sessione» (ERI Chat's Code) and, with a proposed plan, «Esegui il piano».
 */
@Composable
private fun EriCard(vm: WorkViewModel, ui: WorkUi, t: Ticket) {
    val e: EriStatus = ui.eri ?: return
    val c = BrainTheme.colors
    val ctx = LocalContext.current
    val ref = t.id.ifBlank { t.key }
    val s = e.session
    val onIt = s != null && s.status !in ERI_ENDED
    if (!onIt && !t.open) return
    val missing = stringResource(Res.string.work_chat_app_missing)
    val planStarted = stringResource(Res.string.work_eri_plan_started)
    val workStarted = stringResource(Res.string.work_eri_work_started)
    val executed = stringResource(Res.string.work_eri_executed)
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.tile)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(Radii.tile))
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(8.dp),
    ) {
        Overline(ERI_NAME)
        if (onIt && s != null) {
            val line = when {
                s.canExecute || s.planState == "proposed" -> R.string.work_eri_plan_ready
                s.sessionMode == "plan" && s.planState in setOf(null, "exploring", "revising") -> R.string.work_eri_planning
                s.working -> R.string.work_eri_working
                else -> R.string.work_eri_idle
            }
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                DataDot(if (s.working) c.lilac else c.t3, size = 8.dp)
                Text(stringResource(line), style = BrainType.bodySmall, color = c.t1)
            }
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                if (s.canExecute) BrainButton(stringResource(Res.string.work_eri_execute), { vm.executePlan(ref, executed) }, enabled = !ui.eriBusy, height = 44.dp)
                val id = s.id
                if (s.canOpen && id != null) {
                    BrainButton(stringResource(Res.string.work_eri_open), {
                        if (!WorkHandoff.code(ctx, vm.spaceId, t.project?.id.orEmpty(), id)) vm.tell(missing)
                    }, filled = !s.canExecute, height = 44.dp)
                }
            }
            return@Column
        }
        if (!e.available) {
            Text(stringResource(eriReason(e.reason)), style = BrainType.meta, color = c.t3)
        } else {
            Text(stringResource(Res.string.work_eri_hint), style = BrainType.meta, color = c.t2)
        }
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            BrainButton(stringResource(Res.string.work_eri_plan), { vm.startEri(ref, plan = true, done = planStarted) },
                enabled = e.available && !ui.eriBusy, height = 44.dp)
            BrainButton(stringResource(Res.string.work_eri_work), { vm.startEri(ref, plan = false, done = workStarted) },
                filled = false, enabled = e.available && !ui.eriBusy, height = 44.dp)
        }
    }
}

private fun eriReason(reason: String?): Int = when (reason) {
    "closed" -> R.string.work_eri_r_closed
    "read_only" -> R.string.work_eri_r_read_only
    "not_configured" -> R.string.work_eri_r_not_configured
    "no_code_permission" -> R.string.work_eri_r_no_code
    "client" -> R.string.work_eri_r_client
    "no_repo" -> R.string.work_eri_r_no_repo
    "no_checkout" -> R.string.work_eri_r_no_checkout
    else -> R.string.work_eri_r_unavailable
}

/** «Fatto» on a project with a repository: link the PR that solves it (the session's is suggested). */
@Composable
private fun ClosePrDialog(suggested: String?, repo: String?, onPr: (String) -> Unit, onWithout: () -> Unit, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf(suggested.orEmpty()) }
    val pr = WorkRules.prInput(text)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.work_close_pr_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.work_close_pr_sub, repo.orEmpty()), style = BrainType.bodySmall, color = c.t2)
                OutlinedTextField(
                    text, { text = it }, singleLine = true, modifier = Modifier.fillMaxWidth(),
                    placeholder = { Text(stringResource(Res.string.work_close_pr_hint), color = c.t3) },
                    isError = text.isNotBlank() && pr == null,
                )
                if (text.isNotBlank() && pr == null) Text(stringResource(Res.string.work_close_pr_bad), style = BrainType.meta, color = c.rose)
            }
        },
        confirmButton = { TextButton(onClick = { pr?.let(onPr) }, enabled = pr != null) { Text(stringResource(Res.string.work_close_pr_ok)) } },
        dismissButton = { TextButton(onClick = onWithout) { Text(stringResource(Res.string.work_close_pr_skip)) } },
    )
}

/** Ticket text as Markdown, like a chat answer (no raw HTML, http(s) links only). */
@Composable
internal fun TicketMarkdown(md: String, modifier: Modifier = Modifier) {
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.work_md_copy_code),
        copied = stringResource(Res.string.work_md_copied),
        code = stringResource(Res.string.work_md_code),
    )
    ChatMarkdown(md, labels, modifier)
}

/** The description in a card; a tap opens the editor (an empty one invites to write). */
@Composable
private fun DescriptionCard(body: String, canEdit: Boolean, onEdit: () -> Unit) {
    val c = BrainTheme.colors
    if (body.isBlank() && !canEdit) return
    Column(
        Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.tile)).background(c.s1).border(1.dp, c.line, RoundedCornerShape(Radii.tile))
            .then(if (canEdit) Modifier.clickable(role = Role.Button, onClick = onEdit) else Modifier)
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Overline(stringResource(Res.string.work_f_body))
        if (body.isBlank()) Text(stringResource(Res.string.work_body_empty), style = BrainType.bodySmall, color = c.t3)
        else TicketMarkdown(body)
    }
}

@Composable
private fun AttachmentsSection(
    vm: WorkViewModel,
    files: List<TicketAttachment>,
    canAdd: Boolean,
    canDelete: Boolean,
    uploading: Int,
    onAdd: () -> Unit,
    onOpen: (TicketAttachment) -> Unit,
    onDelete: (TicketAttachment) -> Unit,
) {
    val c = BrainTheme.colors
    if (files.isEmpty() && !canAdd && uploading == 0) return
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Overline(stringResource(Res.string.work_att_title) + if (files.isNotEmpty()) " · ${files.size}" else "")
        AttachmentStrip(vm, files, canDelete, onOpen, onDelete, onAdd = if (canAdd) onAdd else null)
        if (uploading > 0) {
            Text(stringResource(Res.string.work_att_uploading, uploading), style = BrainType.meta, color = c.t3)
            LinearProgressIndicator(Modifier.fillMaxWidth(), color = c.t1, trackColor = c.s3)
        }
    }
}

/** Thumbnails for images, a tile for any other file, «Aggiungi» at the end. */
@Composable
private fun AttachmentStrip(
    vm: WorkViewModel,
    files: List<TicketAttachment>,
    canDelete: Boolean,
    onOpen: (TicketAttachment) -> Unit,
    onDelete: (TicketAttachment) -> Unit,
    onAdd: (() -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        files.forEach { a ->
            val cd = stringResource(Res.string.work_att_cd, a.name.ifBlank { a.id })
            Box(
                Modifier.size(84.dp).clip(RoundedCornerShape(Radii.iconTile)).background(c.s2).border(1.dp, c.line, RoundedCornerShape(Radii.iconTile))
                    .combinedClickable(
                        role = Role.Image,
                        onClick = { onOpen(a) },
                        onLongClick = if (canDelete) ({ onDelete(a) }) else null,
                    )
                    .semantics { contentDescription = cd },
                contentAlignment = Alignment.Center,
            ) {
                if (a.isImage) RemoteAttachmentImage(vm, a, maxSide = 256, contentScale = ContentScale.Crop, modifier = Modifier.fillMaxSize())
                else Column(Modifier.padding(8.dp), horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(4.dp)) {
                    Icon(Icons.Outlined.Description, null, tint = c.t2, modifier = Modifier.size(22.dp))
                    Text(a.name.ifBlank { a.id }, style = BrainType.meta, color = c.t1, maxLines = 2, overflow = TextOverflow.Ellipsis)
                    Text(WorkRules.size(a.size), style = BrainType.mono, color = c.t3, maxLines = 1)
                }
            }
        }
        if (onAdd != null) {
            Column(
                Modifier.size(84.dp).clip(RoundedCornerShape(Radii.iconTile)).border(1.dp, c.line2, RoundedCornerShape(Radii.iconTile))
                    .clickable(role = Role.Button, onClick = onAdd),
                horizontalAlignment = Alignment.CenterHorizontally,
                verticalArrangement = Arrangement.Center,
            ) {
                Icon(Icons.Rounded.Add, null, tint = c.t2)
                Text(stringResource(Res.string.work_att_add), style = BrainType.meta, color = c.t2)
            }
        }
    }
}

/** An image attachment, fetched as the person and decoded down to [maxSide]. */
@Composable
private fun RemoteAttachmentImage(vm: WorkViewModel, a: TicketAttachment, maxSide: Int, contentScale: ContentScale, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var bmp by remember(a.id, maxSide) { mutableStateOf<ImageBitmap?>(null) }
    var failed by remember(a.id, maxSide) { mutableStateOf(false) }
    LaunchedEffect(a.id, maxSide) {
        try {
            val bytes = vm.attachmentBytes(a)
            bmp = withContext(Dispatchers.Default) { decodeSampled(bytes, maxSide) }
            failed = bmp == null
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            failed = true
        }
    }
    Box(modifier, contentAlignment = Alignment.Center) {
        val b = bmp
        when {
            b != null -> Image(b, null, contentScale = contentScale, modifier = Modifier.fillMaxSize())
            failed -> Icon(Icons.Rounded.BrokenImage, null, tint = c.t3)
            else -> SkeletonLine(0.5f)
        }
    }
}

private fun decodeSampled(bytes: ByteArray, maxSide: Int): ImageBitmap? {
    val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
    BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
    if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null
    val opts = BitmapFactory.Options().apply { inSampleSize = ImageSizing.sampleSize(bounds.outWidth, bounds.outHeight, maxSide) }
    return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)?.asImageBitmap()
}

/** The image full screen: pinch to zoom, drag to move, a tap on ✕ or back to close. */
@Composable
private fun ImageViewer(vm: WorkViewModel, a: TicketAttachment, onDismiss: () -> Unit) {
    var scale by remember { mutableStateOf(1f) }
    var offset by remember { mutableStateOf(androidx.compose.ui.geometry.Offset.Zero) }
    val state = rememberTransformableState { zoom, pan, _ ->
        scale = (scale * zoom).coerceIn(1f, 5f)
        offset = if (scale > 1f) offset + pan else androidx.compose.ui.geometry.Offset.Zero
    }
    Dialog(onDismissRequest = onDismiss, properties = DialogProperties(usePlatformDefaultWidth = false, decorFitsSystemWindows = false)) {
        Box(Modifier.fillMaxSize().background(Color.Black)) {
            RemoteAttachmentImage(
                vm, a, maxSide = 2048, contentScale = ContentScale.Fit,
                modifier = Modifier.fillMaxSize().transformable(state)
                    .graphicsLayer { scaleX = scale; scaleY = scale; translationX = offset.x; translationY = offset.y },
            )
            Row(
                Modifier.fillMaxWidth().statusBarsPadding().padding(6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                IconButton(onClick = onDismiss) { Icon(Icons.Rounded.Close, stringResource(Res.string.work_close), tint = Color.White) }
                Text(a.name, style = BrainType.bodySmall, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            }
        }
    }
}

/** A comment: the author's initials, name and time, the text, then its files. */
@Composable
private fun CommentRow(author: String?, createdAt: String?, body: String, files: @Composable () -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
        Box(
            Modifier.size(32.dp).clip(CircleShape).background(c.s2).border(1.dp, c.line2, CircleShape),
            contentAlignment = Alignment.Center,
        ) {
            Text(WorkRules.initials(author), style = BrainType.label.copy(fontWeight = FontWeight.SemiBold), color = c.t1)
        }
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(author ?: "?", style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = false))
                createdAt?.let { Text(relative(it), style = BrainType.meta, color = c.t3, maxLines = 1) }
            }
            if (body.isNotBlank()) TicketMarkdown(body)
            files()
        }
    }
}

/** Pinned at the bottom: attach, the text, send (off while the text is empty). */
@Composable
private fun Composer(pending: List<PickedFile>, onAttach: () -> Unit, onRemove: (PickedFile) -> Unit, onSend: (String) -> Unit) {
    val c = BrainTheme.colors
    var text by remember { mutableStateOf("") }
    Column(Modifier.fillMaxWidth().background(c.bg).padding(horizontal = 10.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (pending.isNotEmpty()) {
            Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 6.dp), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                pending.forEach { f ->
                    val cd = stringResource(Res.string.work_att_remove, f.name)
                    Row(
                        Modifier.heightIn(min = 32.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                            .clickable(role = Role.Button) { onRemove(f) }.semantics { contentDescription = cd }
                            .padding(start = 10.dp, end = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Icon(Icons.Rounded.AttachFile, null, tint = c.t2, modifier = Modifier.size(14.dp))
                        Text(f.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 160.dp))
                        Icon(Icons.Rounded.Close, null, tint = c.t2, modifier = Modifier.size(14.dp))
                    }
                }
            }
        }
        Row(verticalAlignment = Alignment.Bottom) {
            IconButton(onClick = onAttach) { Icon(Icons.Rounded.AttachFile, stringResource(Res.string.work_attach_cd), tint = c.t2) }
            OutlinedTextField(
                text, { text = it },
                modifier = Modifier.weight(1f).heightIn(min = 48.dp),
                placeholder = { Text(stringResource(Res.string.work_comment_hint), color = c.t3) },
                maxLines = 5,
                shape = RoundedCornerShape(24.dp),
                colors = OutlinedTextFieldDefaults.colors(
                    focusedBorderColor = c.line2, unfocusedBorderColor = c.line,
                    focusedContainerColor = c.s1, unfocusedContainerColor = c.s1,
                ),
            )
            val canSend = text.isNotBlank()
            IconButton(onClick = { onSend(text.trim()); text = "" }, enabled = canSend) {
                Box(
                    Modifier.size(40.dp).clip(CircleShape).background(if (canSend) c.t1 else c.s2),
                    contentAlignment = Alignment.Center,
                ) {
                    Icon(Icons.AutoMirrored.Rounded.Send, stringResource(Res.string.work_send_cd), tint = if (canSend) c.bg else c.t3, modifier = Modifier.size(20.dp))
                }
            }
        }
    }
}

// ── picking files on the phone ───────────────────────────────────────────────

/** The system pickers (photos and screenshots, camera, any file) behind one small menu. */
class FilePicker internal constructor(private val show: () -> Unit, private val menu: @Composable () -> Unit) {
    fun choose() = show()

    @Composable
    fun Menu() = menu()
}

@Composable
fun rememberFilePicker(onPicked: (List<PickedFile>) -> Unit, onTooBig: (String) -> Unit): FilePicker {
    val ctx = LocalContext.current
    val c = BrainTheme.colors
    val scope = rememberCoroutineScope()
    var open by remember { mutableStateOf(false) }
    val picked by rememberUpdatedState(onPicked)
    val refused by rememberUpdatedState(onTooBig)
    fun read(uris: List<Uri>, camera: Boolean = false) = scope.launch {
        val out = mutableListOf<PickedFile>()
        uris.forEachIndexed { i, u ->
            val r = readPicked(ctx, u, "foto-${System.currentTimeMillis()}-$i", camera)
            r.file?.let { out += it }
            if (r.tooBig) refused(r.name ?: u.lastPathSegment.orEmpty())
        }
        if (camera) PhotoFiles.clear(ctx)
        picked(out)
    }
    val gallery = rememberLauncherForActivityResult(ActivityResultContracts.PickMultipleVisualMedia(MAX_PICK)) { uris -> read(uris) }
    val documents = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { uris -> read(uris.take(MAX_PICK)) }
    var shot by remember { mutableStateOf<Uri?>(null) }
    val camera = rememberLauncherForActivityResult(ActivityResultContracts.TakePicture()) { ok ->
        val u = shot
        if (ok && u != null) read(listOf(u), camera = true) else PhotoFiles.clear(ctx)
    }
    val denied = stringResource(Res.string.work_camera_denied)
    val noCamera = stringResource(Res.string.work_camera_none)
    fun takePhoto() {
        val u = PhotoFiles.newUri(ctx).also { shot = it }
        try { camera.launch(u) } catch (_: ActivityNotFoundException) { Toast.makeText(ctx, noCamera, Toast.LENGTH_SHORT).show() }
    }
    val askCamera = rememberLauncherForActivityResult(ActivityResultContracts.RequestPermission()) { ok ->
        if (ok) takePhoto() else Toast.makeText(ctx, denied, Toast.LENGTH_LONG).show()
    }
    return run {
        FilePicker(show = { open = true }) {
            Box {
                DropdownMenu(expanded = open, onDismissRequest = { open = false }, containerColor = c.s1) {
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_gallery), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.PhotoLibrary, null, tint = c.t2) },
                        onClick = { open = false; gallery.launch(PickVisualMediaRequest(ActivityResultContracts.PickVisualMedia.ImageOnly)) },
                    )
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_camera), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.PhotoCamera, null, tint = c.t2) },
                        onClick = {
                            open = false
                            if (ContextCompat.checkSelfPermission(ctx, Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) takePhoto()
                            else askCamera.launch(Manifest.permission.CAMERA)
                        },
                    )
                    DropdownMenuItem(
                        text = { Text(stringResource(Res.string.work_att_file), color = c.t1) },
                        leadingIcon = { Icon(Icons.Rounded.InsertDriveFile, null, tint = c.t2) },
                        onClick = {
                            open = false
                            try { documents.launch(arrayOf("*/*")) } catch (_: ActivityNotFoundException) { }
                        },
                    )
                }
            }
        }
    }
}

private const val MAX_PICK = 10
/** A camera shot is re-encoded: its long side at most this, and no EXIF (no position) leaves the phone. */
private const val CAMERA_MAX_SIDE = 2560

/** What reading a picked file gave: the file, or why not. */
class PickedRead(val file: PickedFile?, val tooBig: Boolean, val name: String?)

/** Reads a content URI off the main thread; never more than the server would take. */
suspend fun readPicked(ctx: Context, uri: Uri, stem: String, camera: Boolean = false): PickedRead = withContext(Dispatchers.IO) {
    val cr = ctx.contentResolver
    var name: String? = null
    var size = -1L
    runCatching {
        cr.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE), null, null, null)?.use { cur ->
            if (cur.moveToFirst()) {
                val ni = cur.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                if (ni >= 0 && !cur.isNull(ni)) name = cur.getString(ni)
                val si = cur.getColumnIndex(OpenableColumns.SIZE)
                if (si >= 0 && !cur.isNull(si)) size = cur.getLong(si)
            }
        }
    }
    if (camera) {
        val jpeg = runCatching {
            val bmp = ImageDecoder.decodeBitmap(ImageDecoder.createSource(cr, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val fit = ImageSizing.fit(info.size.width, info.size.height, CAMERA_MAX_SIDE)
                decoder.setTargetSize(fit.width, fit.height)
            }
            try { Jpeg.encode(bmp, ImageSource.CAMERA, maxLongSide = CAMERA_MAX_SIDE, quality = 85).jpeg } finally { bmp.recycle() }
        }.getOrNull() ?: return@withContext PickedRead(null, false, name)
        if (jpeg.size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
        return@withContext PickedRead(PickedFile(WorkRules.fileName(null, "image/jpeg", stem), "image/jpeg", jpeg), false, name)
    }
    if (size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
    val mime = cr.getType(uri) ?: "application/octet-stream"
    val bytes = runCatching { cr.openInputStream(uri)?.use { readCapped(it, WorkRules.MAX_FILE_BYTES + 1) } }.getOrNull()
        ?: return@withContext PickedRead(null, false, name)
    if (bytes.size > WorkRules.MAX_FILE_BYTES) return@withContext PickedRead(null, true, name)
    if (bytes.isEmpty()) return@withContext PickedRead(null, false, name)
    PickedRead(PickedFile(WorkRules.fileName(name, mime, stem), mime, bytes), false, name)
}

private fun readCapped(input: InputStream, limit: Long): ByteArray {
    val out = ByteArrayOutputStream()
    val buf = ByteArray(64 * 1024)
    var total = 0L
    while (total < limit) {
        val n = input.read(buf, 0, minOf(buf.size.toLong(), limit - total).toInt())
        if (n < 0) break
        out.write(buf, 0, n)
        total += n
    }
    return out.toByteArray()
}

// ── opening a file in another app ────────────────────────────────────────────

/** Copies of files opened elsewhere, in the cache only, gone when the ticket closes. */
object TicketFiles {
    private const val DIR = "ticket-files"

    fun clear(ctx: Context) {
        File(ctx.cacheDir, DIR).listFiles()?.forEach { it.delete() }
    }

    fun write(ctx: Context, name: String, bytes: ByteArray): Uri {
        val dir = File(ctx.cacheDir, DIR).apply { mkdirs() }
        val f = File(dir, WorkRules.fileName(name, null, "file"))
        f.writeBytes(bytes)
        return FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", f)
    }
}

private suspend fun openFile(ctx: Context, vm: WorkViewModel, a: TicketAttachment) {
    try {
        val bytes = vm.attachmentBytes(a)
        val uri = withContext(Dispatchers.IO) { TicketFiles.write(ctx, a.name.ifBlank { a.id }, bytes) }
        val intent = Intent(Intent.ACTION_VIEW).setDataAndType(uri, a.mime.ifBlank { "application/octet-stream" })
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        try {
            ctx.startActivity(intent)
        } catch (_: ActivityNotFoundException) {
            vm.tell(ctx.getString(R.string.work_att_open_none))
        }
    } catch (e: CancellationException) {
        throw e
    } catch (e: Exception) {
        vm.tell(describeWorkError(ctx, e))
    }
}

/** For the create sheet: the files chosen so far, with «Aggiungi» and a way to drop one. */
@Composable
fun PendingFiles(files: List<PickedFile>, onAdd: () -> Unit, onRemove: (PickedFile) -> Unit) {
    val c = BrainTheme.colors
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Overline(stringResource(Res.string.work_att_title))
        Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(6.dp), verticalAlignment = Alignment.CenterVertically) {
            files.forEach { f ->
                val cd = stringResource(Res.string.work_att_remove, f.name)
                Row(
                    Modifier.heightIn(min = 36.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                        .clickable(role = Role.Button) { onRemove(f) }.semantics { contentDescription = cd }
                        .padding(start = 10.dp, end = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Icon(Icons.Rounded.AttachFile, null, tint = c.t2, modifier = Modifier.size(14.dp))
                    Text(f.name, style = BrainType.label, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.widthIn(max = 160.dp))
                    Spacer(Modifier.width(2.dp))
                    Icon(Icons.Rounded.Close, null, tint = c.t2, modifier = Modifier.size(14.dp))
                }
            }
            Row(
                Modifier.heightIn(min = 36.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape)
                    .clickable(role = Role.Button, onClick = onAdd).padding(horizontal = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Icon(Icons.Rounded.Add, null, tint = c.t2, modifier = Modifier.size(16.dp))
                Text(stringResource(Res.string.work_att_add), style = BrainType.label, color = c.t1)
            }
        }
        Spacer(Modifier.height(2.dp))
    }
}
