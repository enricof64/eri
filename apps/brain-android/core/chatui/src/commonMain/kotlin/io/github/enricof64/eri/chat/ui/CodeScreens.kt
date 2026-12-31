// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import io.github.enricof64.eri.ui.theme.assistantLabel
import io.github.enricof64.eri.chatui.code.CliDeleteDialog
import io.github.enricof64.eri.chatui.code.CliSessionRow
import io.github.enricof64.eri.chatui.code.CliTranscript
import io.github.enricof64.eri.chat.code.CodeStrip
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.codecli_delete
import io.github.enricof64.eri.chatui.resources.codecli_title
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import androidx.compose.animation.animateContentSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListScope
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Computer
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.AddBox
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Code
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Lock
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Terminal
import androidx.compose.material.icons.rounded.Difference
import androidx.compose.material.icons.rounded.Folder
import androidx.compose.material.icons.rounded.Checklist
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.code.CodeAccess
import io.github.enricof64.eri.chat.code.CodeApprovalUi
import io.github.enricof64.eri.chat.code.CodeApprovals
import io.github.enricof64.eri.chat.code.CodeMode
import io.github.enricof64.eri.chat.code.CodeSessionSource
import io.github.enricof64.eri.chat.code.CodeSourceKind
import io.github.enricof64.eri.chat.code.NewSessionStep
import io.github.enricof64.eri.shared.history.CodeModelInfo
import io.github.enricof64.eri.shared.history.NewProjectFormError
import io.github.enricof64.eri.shared.history.NewProjectFormLogic
import io.github.enricof64.eri.shared.history.NewProjectKind
import io.github.enricof64.eri.shared.history.NewProjectPhase
import io.github.enricof64.eri.shared.history.NewProjectUi
import io.github.enricof64.eri.shared.model.IntegrationsUi
import io.github.enricof64.eri.chat.code.CodeNotice
import io.github.enricof64.eri.chat.code.CodePage
import io.github.enricof64.eri.chat.code.CodeReducer
import io.github.enricof64.eri.chat.code.CodeTab
import io.github.enricof64.eri.chat.code.CodeText
import io.github.enricof64.eri.chat.code.CodeTurn
import io.github.enricof64.eri.chat.code.CodeViewModel
import io.github.enricof64.eri.chat.code.DiffFile
import io.github.enricof64.eri.chat.code.DiffKind
import io.github.enricof64.eri.chat.code.DiffState
import io.github.enricof64.eri.chat.code.NewSessionForm
import io.github.enricof64.eri.chat.code.OpenSession
import io.github.enricof64.eri.chat.code.TerminalOut
import io.github.enricof64.eri.shared.history.CodeCapabilities
import io.github.enricof64.eri.shared.history.CodeSession
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.ui.theme.BrainColors
import io.github.enricof64.eri.ui.theme.Space
import androidx.compose.material.icons.rounded.CreateNewFolder
import androidx.compose.material.icons.rounded.Download
import androidx.compose.material.icons.rounded.ConfirmationNumber
import androidx.compose.material.icons.rounded.Groups
import androidx.compose.foundation.shape.RoundedCornerShape
import org.jetbrains.compose.resources.StringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.automirrored.rounded.Send
import androidx.compose.material.icons.rounded.AttachFile
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Description
import androidx.compose.material.icons.rounded.Stop
import androidx.compose.material3.SecondaryTabRow
import androidx.compose.material3.Tab
import androidx.compose.runtime.getValue
import androidx.compose.runtime.setValue
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.input.KeyboardCapitalization
import io.github.enricof64.eri.shared.assist.voice.DictationPhase
import io.github.enricof64.eri.shared.assist.voice.DictationSession
import io.github.enricof64.eri.chat.code.CodeAttachment
import io.github.enricof64.eri.chat.code.PendingFile
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive

/**
 * «Code» (SPEC §25), Claude-Code-like: the sessions, a new session, one session
 * live (step timeline, terminal, approvals, follow-ups), its changes and how it
 * ends. Owner only: other profiles see one sentence.
 */
@Composable
fun CodePage(
    vm: CodeViewModel,
    onClose: () -> Unit,
    modifier: Modifier = Modifier,
    /** A session of the list: it opens in the chat view (SPEC §91), like any conversation. */
    onOpenSession: (CodeSession) -> Unit = { s -> vm.open(s.id, s) },
    /** #30: a project of a work space in the one project list: Code opens there (its space). */
    onOpenWorkProject: (spaceId: String, projectId: String) -> Unit = { _, _ -> },
) {
    val host = currentCodeHost()
    val st by host.collect(vm.state)
    LaunchedEffect(vm) { vm.refresh() }
    // the toasts are the chat's (ChatHome collects vm.notices once, also for the open session)
    host.BackHandler(enabled = st.page == CodePage.NEW) { vm.home() }
    host.BackHandler(enabled = st.cli != null) { vm.closeCli() }
    host.BackHandler(enabled = st.machinesOpen && st.cli == null) { vm.closeMachines() }
    Column(modifier.fillMaxSize().background(BrainTheme.colors.bg)) {
        when {
            st.access == CodeAccess.FORBIDDEN || st.access == CodeAccess.NOT_CONFIGURED -> {
                PageTopBar(stringResource(Res.string.nav_code), onClose)
                CodeMessage(Icons.Rounded.Lock, stringResource(
                    if (st.access == CodeAccess.FORBIDDEN) Res.string.code_forbidden else Res.string.code_not_configured))
            }
            st.cli != null -> CodeCliScreen(st.cli!!, vm)
            st.machinesOpen -> CodeMachinesScreen(st.machines, vm)
            st.newProject != null -> NewProjectScreen(st.newProject!!, vm)
            st.page == CodePage.NEW && st.form != null -> NewSessionScreen(st.form!!, vm, onOpenWorkProject)
            else -> CodeHome(st.sessions, st.loading, st.error, vm, onClose, onOpenSession, hasMachines = st.machines.isNotEmpty())
        }
    }
}

/** SPEC §771: the machines that offer remote control, with «Scollega». */
@Composable
private fun CodeMachinesScreen(machines: List<io.github.enricof64.eri.shared.history.RemoteMachine>, vm: CodeViewModel) {
    Column(Modifier.fillMaxSize()) {
        PageTopBar(stringResource(Res.string.codecli_machines_title), vm::closeMachines, subtitle = stringResource(Res.string.codecli_machines_sub))
        io.github.enricof64.eri.chatui.code.CliMachinesList(machines, onDisconnect = vm::disconnectMachine, modifier = Modifier.weight(1f))
    }
}

/** SPEC §495: a mirrored terminal session, read only: the shared transcript, polled only while this screen is in front. */
@Composable
private fun CodeCliScreen(view: io.github.enricof64.eri.chatui.code.CliView, vm: CodeViewModel) {
    currentCodeHost().WhileStarted(view.session.id, attach = vm::attachCli, detach = vm::detachCli)
    var asking by androidx.compose.runtime.remember { androidx.compose.runtime.mutableStateOf(false) }
    Column(Modifier.fillMaxSize()) {
        PageTopBar(view.session.title?.ifBlank { null } ?: view.session.path ?: view.session.id.take(8), vm::closeCli,
            subtitle = org.jetbrains.compose.resources.stringResource(Res.string.codecli_title)) {
            ChatIconButton(Icons.Rounded.DeleteOutline, org.jetbrains.compose.resources.stringResource(Res.string.codecli_delete),
                { asking = true })
        }
        CliTranscript(view, onRetry = vm::retryCli, modifier = Modifier.weight(1f))
        // SPEC §771: nothing here unless the server offers remote control for this session's machine
        io.github.enricof64.eri.chatui.code.CliRemoteBar(
            view.remote, onSend = vm::cliSend, onStop = vm::cliStop, onMode = vm::cliSetMode, onAnswer = vm::cliAnswer,
            onDisconnect = { view.remote.machine?.id?.let(vm::disconnectMachine) }, onTick = vm::tickCli,
        )
    }
    if (asking) CliDeleteDialog(onConfirm = { asking = false; vm.deleteCli() }, onDismiss = { asking = false })
}

@Composable
fun codeNoticeTexts(): (CodeNotice) -> String {
    val kept = stringResource(Res.string.code_notice_kept)
    val discarded = stringResource(Res.string.code_notice_discarded)
    val pr = stringResource(Res.string.code_notice_pr)
    val approved = stringResource(Res.string.code_notice_approved)
    val denied = stringResource(Res.string.code_notice_denied)
    val notFound = stringResource(Res.string.code_notice_not_found)
    val loadTimeout = stringResource(Res.string.code_notice_load_timeout)
    val modeNames = io.github.enricof64.eri.chat.code.CodeMode.ALL.associateWith { codeModeLabel(it) }
    val modeText = stringResource(Res.string.code_notice_mode, "%s")
    val planApproved = stringResource(Res.string.code_notice_plan_approved)
    val planRevising = stringResource(Res.string.code_notice_plan_revising)
    val planRejected = stringResource(Res.string.code_notice_plan_rejected)
    val compactBusy = stringResource(Res.string.code_compact_busy)
    val compactEmpty = stringResource(Res.string.code_compact_empty)
    val compactRefused = stringResource(Res.string.code_compact_refused, "%s")
    val hostRequested = stringResource(Res.string.code_host_access_requested)
    val fullAutoPending = stringResource(Res.string.code_full_auto_approval_pending)
    val fullAutoUnavailable = stringResource(Res.string.code_full_auto_unavailable, "%s")
    val riskyActionText = stringResource(Res.string.code_risky_action_notice, "%s")
    val directExecSpace = stringResource(Res.string.code_direct_exec_space)
    val directExecRunning = stringResource(Res.string.code_direct_exec_running)
    val budgetMin = stringResource(Res.string.code_budget_warn_min, "\u0001")
    val budgetCalls = stringResource(Res.string.code_budget_warn_calls, "\u0001")
    val mergeRequested = stringResource(Res.string.code_merge_requested)
    val forksDone = stringResource(Res.string.code_forks_done, "\u0001", "\u0002", "\u0003")
    return { n ->
        when (n) {
            is CodeNotice.Error -> n.text
            CodeNotice.Kept -> kept
            CodeNotice.Discarded -> discarded
            CodeNotice.PrRequested -> pr
            CodeNotice.Approved -> approved
            is CodeNotice.BudgetWarning -> if (n.minutes != null) budgetMin.replace("\u0001", n.minutes.toString())
                else budgetCalls.replace("\u0001", (n.calls ?: 0).toString())
            CodeNotice.MergeRequested -> mergeRequested
            CodeNotice.Denied -> denied
            CodeNotice.NotFound -> notFound
            CodeNotice.LoadTimeout -> loadTimeout
            is CodeNotice.ModeChanged -> modeText.replace("%s", modeNames[n.mode] ?: n.mode)
            CodeNotice.FullAutoApprovalPending -> fullAutoPending
            is CodeNotice.FullAutoUnavailable -> fullAutoUnavailable.replace("%s", n.reason)
            is CodeNotice.RiskyAction -> riskyActionText.replace("%s", n.what)
            CodeNotice.PlanApproved -> planApproved
            CodeNotice.PlanRevising -> planRevising
            CodeNotice.PlanRejected -> planRejected
            is CodeNotice.CompactRefused -> when (n.code) {
                "session.busy" -> compactBusy
                "compact.empty" -> compactEmpty
                else -> compactRefused.replace("%s", n.code)
            }
            CodeNotice.HostAccessRequested -> hostRequested
            is CodeNotice.ForksCleaned -> forksDone.replace("\u0001", n.removed.toString()).replace("\u0002", n.skipped.toString()).replace("\u0003", n.errors.toString())
            CodeNotice.DirectExecSpace -> directExecSpace
            CodeNotice.DirectExecRunning -> directExecRunning
        }
    }
}

@Composable
private fun CodeMessage(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String) {
    Column(Modifier.fillMaxSize().padding(Space.xl), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center) {
        Box(Modifier.size(64.dp).clip(RoundedCornerShape(Radii.tile)).background(BrainTheme.colors.s2), contentAlignment = Alignment.Center) {
            Icon(icon, null, Modifier.size(30.dp), tint = BrainTheme.colors.t1)
        }
        Spacer(Modifier.height(Space.lg))
        Text(text, style = MaterialTheme.typography.bodyLarge, textAlign = TextAlign.Center,
            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.widthIn(max = 420.dp))
    }
}

// ── home ────────────────────────────────────────────────────────────────────

@Composable
private fun CodeHome(sessions: List<CodeSession>, loading: Boolean, error: String?, vm: CodeViewModel, onClose: () -> Unit,
                     onOpenSession: (CodeSession) -> Unit, hasMachines: Boolean = false) {
    PageTopBar(stringResource(Res.string.nav_code), onClose, subtitle = stringResource(Res.string.code_home_sub)) {
        // SPEC §771: only when the server offers remote control and knows a machine
        if (hasMachines) ChatIconButton(Icons.Rounded.Computer, stringResource(Res.string.codecli_machines_open), vm::openMachines)
        ChatIconButton(Icons.Rounded.Refresh, stringResource(Res.string.code_refresh), vm::refresh)
    }
    Box(Modifier.fillMaxSize()) {
        when {
            sessions.isEmpty() && loading -> Loading()
            sessions.isEmpty() && error != null -> CodeMessage(Icons.Rounded.Code, error)
            sessions.isEmpty() -> CodeMessage(Icons.Rounded.Code, stringResource(Res.string.code_empty))
            else -> LazyColumn(Modifier.fillMaxSize(), contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 100.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp)) {
                CodeStrip.of(sessions)?.let { v -> item("strip") { AgentsStrip(v, onOpenSession) } }
                item("h") { PageOverlineInList(stringResource(Res.string.code_sessions)) }
                items(sessions, key = { it.id }) { s ->
                    // SPEC §495: the `eri` CLI's mirrored sessions open in their own read-only viewer, never in the chat view
                    if (s.isCli) CliSessionRow(s, onOpen = { vm.openCli(s) }) else SessionRow(s) { onOpenSession(s) }
                }
            }
        }
        // the sticky primary action at the bottom (handoff «Apri sessione»)
        StickyAction(stringResource(Res.string.code_new_session), Icons.Rounded.Add, { vm.newSession() }, Modifier.align(Alignment.BottomCenter))
    }
}

/** «Agents at work»: who runs, queues or waits for you, one compact row each; a tap opens the session. */
@Composable
private fun AgentsStrip(v: CodeStrip.View, onOpen: (CodeSession) -> Unit) {
    val c = BrainTheme.colors
    val counts = listOfNotNull(
        v.running.takeIf { it > 0 }?.let { stringResource(Res.string.code_strip_running, it) },
        v.waiting.takeIf { it > 0 }?.let { stringResource(Res.string.code_strip_waiting, it) },
        v.queued.takeIf { it > 0 }?.let { stringResource(Res.string.code_strip_queued, it) },
    ).joinToString(" · ")
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        PageOverlineInList(stringResource(Res.string.code_strip_title))
        Text(counts, style = MaterialTheme.typography.bodySmall, color = c.t2, modifier = Modifier.padding(start = 4.dp))
        v.tiles.forEach { SessionRow(it) { onOpen(it) } }
        if (v.more > 0) Text(stringResource(Res.string.code_strip_more, v.more), style = MaterialTheme.typography.bodySmall, color = c.t3,
            modifier = Modifier.padding(start = 4.dp))
    }
}

/** A filled 50 dp pill at the bottom of the page over a fade to bg. */
@Composable
private fun StickyAction(label: String, icon: androidx.compose.ui.graphics.vector.ImageVector, onClick: () -> Unit, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    Box(
        modifier.fillMaxWidth()
            .background(androidx.compose.ui.graphics.Brush.verticalGradient(0f to c.bg.copy(alpha = 0f), 0.3f to c.bg))
            .padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 20.dp),
    ) {
        io.github.enricof64.eri.ui.components.BrainButton(label, onClick = onClick, icon = icon, height = 50.dp, modifier = Modifier.fillMaxWidth())
    }
}

@Composable
private fun PageOverlineInList(text: String) {
    io.github.enricof64.eri.ui.components.Overline(text, Modifier.padding(start = 4.dp, top = 4.dp, bottom = 2.dp))
}

@Composable
private fun SessionRow(s: CodeSession, onOpen: () -> Unit) {
    val now = remember { kotlin.time.Clock.System.now().toEpochMilliseconds() }
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.tile)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).clickable(onClick = onOpen)
        .padding(horizontal = 16.dp, vertical = 14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            Text(s.title?.ifBlank { null } ?: s.path ?: s.id.take(8), style = io.github.enricof64.eri.ui.theme.BrainType.cardTitle, color = c.t1,
                maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (s.paid) PaidBadge()
            StatusChip(s.status)
        }
        val queue = s.queue?.takeIf { s.status == CodeStatus.QUEUED && it.position > 0 }
            ?.let { q -> stringResource(Res.string.code_queue_pos, q.position, maxOf(q.length, q.position)) }
        val bits = listOfNotNull(queue, s.path, s.branch, s.cost?.let { moneyText(it.amount, it.currency) },
            agoText(CodeText.ago(s.updated, now)))
        Text(bits.joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.t3,
            maxLines = 1, overflow = TextOverflow.Ellipsis)
    }
}

@Composable
private fun agoText(seconds: Int): String = when {
    seconds < 60 -> stringResource(Res.string.code_ago_now)
    seconds < 3600 -> stringResource(Res.string.code_ago_min, seconds / 60)
    seconds < 86400 -> stringResource(Res.string.code_ago_h, seconds / 3600)
    else -> stringResource(Res.string.code_ago_d, seconds / 86400)
}

/** The session's state: an s2 Mono tag; the colour is data (running aqua, waiting amber, idle lilac, error rose). */
@Composable
private fun StatusChip(status: String) {
    val c = BrainTheme.colors
    val (label, fg) = when (status) {
        CodeStatus.RUNNING, CodeStatus.STARTING -> Res.string.code_status_running to c.aqua
        CodeStatus.QUEUED -> Res.string.code_status_queued to c.aqua
        CodeStatus.WAITING_APPROVAL, CodeStatus.PENDING_APPROVAL -> Res.string.code_status_waiting to c.amber
        CodeStatus.IDLE -> Res.string.code_status_idle to c.lilac
        CodeStatus.FINISHED -> Res.string.code_status_done to c.t2
        CodeStatus.DISCARDED -> Res.string.code_status_discarded to c.t2
        CodeStatus.DENIED -> Res.string.code_status_denied to c.rose
        CodeStatus.ERROR -> Res.string.code_status_error to c.rose
        else -> Res.string.code_status_idle to c.t2
    }
    Text(stringResource(label), style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11, lineHeight = 18.sp), color = fg, maxLines = 1,
        modifier = Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(c.s2).padding(horizontal = 6.dp))
}

// ── new session ─────────────────────────────────────────────────────────────

/**
 * «Nuova sessione», Claude Code style (SPEC §28.5): 1) the project, 2) where its
 * code comes from (local folder, refreshed from GitHub/Forgejo, a fresh clone, a
 * new project) with the settings folded under it — then the session opens EMPTY
 * with the environment ready, and the first message is written inside it.
 */
@Composable
private fun NewSessionScreen(f: NewSessionForm, vm: CodeViewModel, onOpenWorkProject: (String, String) -> Unit) {
    val onSource = f.step == NewSessionStep.SOURCE
    PageTopBar(stringResource(if (onSource) Res.string.code_pick_source else Res.string.code_pick_project),
        if (onSource) vm::backToProjects else vm::home)
    if (f.loading) {
        Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { CircularProgressIndicator() }
        return
    }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.sm)
        .widthIn(max = 720.dp)) {
        f.error?.let { ErrorBox(it) }
        // SPEC §147: «Manda a ERI Code» — which artifact goes with the session, and pick the project
        if (f.artifactId != null) {
            Text(stringResource(Res.string.code_artifact_sent, f.artifactTitle.ifBlank { f.artifactId.orEmpty() }) +
                (if (f.pickProject && !onSource) " " + stringResource(Res.string.code_artifact_pick_project) else ""),
                style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = BrainTheme.colors.t2,
                modifier = Modifier.padding(start = 4.dp, bottom = 10.dp))
        }
        if (!onSource) ProjectStep(f, vm, onOpenWorkProject) else {
            SourceStep(f, vm)
            if (f.work) WorkVisibilityRow(f.private) { p -> vm.editForm { it.copy(private = p) } }
        }
        Spacer(Modifier.height(Space.xl))
    }
    if (f.confirmAuto) AutoConfirmDialog(onConfirm = vm::confirmAuto, onDismiss = vm::cancelAuto)
}

/**
 * Step 1 (redesign v1): search, the server's projects as a radio list (name in
 * Mono, tags git · branch / modifiche (amber) / grafo (lilac) / GitHub /
 * Forgejo), «Altro» (clone, new project), and a sticky «Apri sessione su
 * {repo}» once one is picked (then the source and settings, step 2).
 */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ProjectStep(f: NewSessionForm, vm: CodeViewModel, onOpenWorkProject: (String, String) -> Unit) {
    val c = BrainTheme.colors
    var query by remember { mutableStateOf("") }
    var picked by remember { mutableStateOf<String?>(null) }
    Text(stringResource(Res.string.code_pick_project_help), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t2,
        modifier = Modifier.padding(start = 4.dp, bottom = 10.dp))
    io.github.enricof64.eri.ui.components.BrainSearchField(query, { query = it }, stringResource(Res.string.code_search_project))
    Spacer(Modifier.height(10.dp))

    // Show work projects section if unified catalog has projects
    if (f.unified.isNotEmpty()) {
        io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.code_work_projects), Modifier.padding(start = 4.dp, bottom = 8.dp))
        RowsCard {
            f.unified.forEachIndexed { i, proj ->
                Row(Modifier.fillMaxWidth().clickable { proj.space?.id?.let { sid -> onOpenWorkProject(sid, proj.id) } }.padding(vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text("${proj.name} · ${proj.space?.name ?: ""}", style = io.github.enricof64.eri.ui.theme.BrainType.body, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Text(org.jetbrains.compose.resources.pluralStringResource(Res.plurals.code_work_project_folders, proj.folders.size, proj.folders.size),
                            style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    Icon(Icons.Rounded.ChevronRight, null, Modifier.size(20.dp), tint = c.t2)
                }
                if (i < f.unified.lastIndex) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
            }
        }
        Spacer(Modifier.height(12.dp))
    }

    val list = f.projects.filter { query.isBlank() || it.path.contains(query.trim(), ignoreCase = true) }
    if (f.projects.isEmpty() && f.unified.isEmpty()) Text(stringResource(Res.string.code_no_projects), style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall, color = c.t2)
    if (list.isNotEmpty()) {
        if (f.unified.isNotEmpty()) {
            io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.code_unlinked_folders), Modifier.padding(start = 4.dp, top = 8.dp, bottom = 8.dp))
        }
        RowsCard {
            list.forEachIndexed { i, p ->
                val sel = picked == p.path
                Row(
                    Modifier.fillMaxWidth().selectable(selected = sel, role = Role.RadioButton) { picked = p.path }.padding(vertical = 11.dp),
                    verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    Radio(sel)
                    Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        Text(p.path, style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s14, lineHeight = 17.sp), color = c.t1,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(4.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                            if (p.git) Tag("git · " + (p.branch ?: "?"), c.t2) else Tag(stringResource(Res.string.code_project_folder), c.t3)
                            if (p.dirty == true) Tag(stringResource(Res.string.code_tag_dirty), c.amber)
                            if (p.badges?.graph == true) Tag(stringResource(Res.string.code_badge_graph), c.lilac)
                            if (p.badges?.github == true) Tag("GitHub", c.t2)
                            if (p.badges?.forgejo == true) Tag("Forgejo", c.t2)
                            p.project?.name?.takeIf { it.isNotBlank() }?.let { Tag(it, c.lilac) }
                        }
                    }
                }
                // SPEC §86: a main project's local forks, folded under «N fork attivi»
                if (p.forks > 0) ForkBox(p.path, p.forks, f.forks[p.path], vm)
                if (i < list.lastIndex) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
            }
        }
    }
    io.github.enricof64.eri.ui.components.Overline(stringResource(Res.string.code_other_sources), Modifier.padding(start = 4.dp, top = 18.dp, bottom = 8.dp))
    RowsCard {
        // SPEC §55.2: in a work space a session clones a project's PRIMARY (no free clone, no new project)
        val other: List<Triple<androidx.compose.ui.graphics.vector.ImageVector, Pair<String, String>, () -> Unit>> = if (f.work) {
            f.clonable.map { sp ->
                Triple(Icons.Rounded.Download, stringResource(Res.string.code_work_clone, sp.name.ifBlank { sp.slug ?: sp.id }) to
                    (sp.primary ?: stringResource(Res.string.code_source_clone_help))) { vm.pickWorkClone(sp.id) }
            }
        } else listOfNotNull(
            Triple(Icons.Rounded.AddBox, stringResource(Res.string.new_project_button) to stringResource(Res.string.new_project_title), vm::openNewProject),
            if (f.connections.isNotEmpty()) Triple(Icons.Rounded.Download,
                stringResource(Res.string.code_source_clone) to stringResource(Res.string.code_source_clone_help), vm::pickClone) else null,
            Triple(Icons.Rounded.CreateNewFolder, stringResource(Res.string.code_mode_new) to stringResource(Res.string.code_mode_new_help), vm::pickNewProject),
        )
        if (other.isEmpty()) Text(stringResource(Res.string.code_work_nothing_to_clone), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3,
            modifier = Modifier.padding(vertical = 12.dp))
        other.forEachIndexed { i, (icon, texts, go) ->
            Row(Modifier.fillMaxWidth().clickable { go() }.padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Icon(icon, null, Modifier.size(20.dp), tint = c.t2)
                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(3.dp)) {
                    Text(texts.first, style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontSize = BrainFontSize.s14_5, fontWeight = FontWeight.Medium), color = c.t1)
                    Text(texts.second, style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
            }
            if (i < other.lastIndex) Box(Modifier.fillMaxWidth().height(1.dp).background(c.line))
        }
    }
    val p = picked
    if (p != null) {
        Spacer(Modifier.height(16.dp))
        io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.code_open_session_on, p.substringAfterLast('/')),
            onClick = { vm.pickProject(p) }, icon = Icons.Rounded.Terminal, height = 50.dp, modifier = Modifier.fillMaxWidth())
    }
}

/**
 * SPEC §86: the «N fork attivi» chip of a main project; open, its forks (branch,
 * age, ahead/behind, clean or not, PR, state) with «Pulisci» on the merged,
 * clean ones and «Pulisci i fork uniti». The server applies the safe rules.
 */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun ForkBox(path: String, count: Int, panel: io.github.enricof64.eri.chat.code.ForkPanel?, vm: CodeViewModel) {
    val c = BrainTheme.colors
    var confirm by remember { mutableStateOf<Pair<String?, Int>?>(null) }
    Column(Modifier.fillMaxWidth().padding(start = 32.dp, bottom = 10.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        Text(org.jetbrains.compose.resources.pluralStringResource(Res.plurals.code_forks_chip, count, count),
            style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11_5), color = c.lilac,
            modifier = Modifier.clip(CircleShape).border(1.dp, c.lilac, CircleShape)
                .clickable(role = Role.Button) { vm.toggleForks(path) }.padding(horizontal = 10.dp, vertical = 3.dp))
        if (panel?.open != true) return@Column
        when {
            panel.loading -> CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
            panel.error != null -> Text(panel.error.orEmpty(), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.rose)
            else -> {
                val rows = io.github.enricof64.eri.shared.history.CodeForks.sorted(panel.data?.forks.orEmpty())
                if (rows.isEmpty()) Text(stringResource(Res.string.code_forks_none), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3)
                else Text(stringResource(Res.string.code_forks_summary,
                    io.github.enricof64.eri.shared.history.CodeForks.count(rows, "merged"), io.github.enricof64.eri.shared.history.CodeForks.count(rows, "active"),
                    io.github.enricof64.eri.shared.history.CodeForks.count(rows, "abandoned")), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3)
                rows.forEach { fk -> ForkRow(fk, canClean = !panel.busy) { confirm = fk.path to 1 } }
                val n = io.github.enricof64.eri.shared.history.CodeForks.cleanable(rows).size
                if (n > 0) OutlinedButton(onClick = { confirm = null to n }, enabled = !panel.busy) {
                    Text(org.jetbrains.compose.resources.pluralStringResource(Res.plurals.code_forks_clean_all, n, n))
                }
            }
        }
    }
    confirm?.let { (fork, n) ->
        AlertDialog(
            onDismissRequest = { confirm = null },
            title = { Text(stringResource(Res.string.code_forks_confirm_title)) },
            text = { Text(org.jetbrains.compose.resources.pluralStringResource(Res.plurals.code_forks_confirm, n, n)) },
            confirmButton = { TextButton(onClick = { confirm = null; vm.cleanForks(path, fork) }) { Text(stringResource(Res.string.code_fork_clean_one)) } },
            dismissButton = { TextButton(onClick = { confirm = null }) { Text(stringResource(Res.string.cancel)) } },
        )
    }
}

/** One fork: name, state tag, then branch · age · ↑↓ · clean/dirty · PR; «Pulisci» when it may go. */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
internal fun ForkRow(fk: io.github.enricof64.eri.shared.history.CodeFork, canClean: Boolean, onClean: () -> Unit) {
    val c = BrainTheme.colors
    val host = currentCodeHost()
    val tone = when (fk.state) { "merged" -> c.aqua; "abandoned" -> c.amber; else -> c.t2 }
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.iconTile)).border(1.dp, c.line, RoundedCornerShape(Radii.iconTile)).padding(10.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp)) {
        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
            Text(fk.name.ifBlank { fk.path }, style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s13), color = c.t1)
            Tag(stringResource(when (fk.state) {
                "merged" -> Res.string.code_fork_state_merged
                "abandoned" -> Res.string.code_fork_state_abandoned
                else -> Res.string.code_fork_state_active
            }), tone)
            if (fk.kind == "clone") Tag(stringResource(Res.string.code_fork_clone), c.t3)
        }
        val now = kotlin.time.Clock.System.now().epochSeconds
        val parts = listOfNotNull(
            fk.branch ?: fk.head?.let { "@$it" },
            io.github.enricof64.eri.shared.history.CodeForks.ageDays(fk, now)?.let { stringResource(Res.string.code_fork_days, it.toInt()) },
            io.github.enricof64.eri.shared.history.CodeForks.aheadBehind(fk),
            when (fk.dirty) { true -> stringResource(Res.string.code_fork_dirty); false -> stringResource(Res.string.code_fork_clean); else -> null },
            fk.pr?.takeIf { it.number > 0 }?.let { pr ->
                stringResource(when (pr.state) { "merged" -> Res.string.code_fork_pr_merged; "closed" -> Res.string.code_fork_pr_closed; else -> Res.string.code_fork_pr_open }, pr.number)
            },
        )
        Text(parts.joinToString(" · "), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = if (fk.dirty == true) c.amber else c.t3)
        val kept = io.github.enricof64.eri.shared.history.CodeForks.keptBecause(fk)
        if (fk.state == "merged" && kept.isNotEmpty()) Text(stringResource(Res.string.code_fork_kept, kept.joinToString(", ")),
            style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.amber)
        fk.pr?.url?.takeIf { it.startsWith("https://") }?.let { url ->
            Text(url.substringAfter("://"), style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.lilac, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.clickable { host.openUrl(url) })
        }
        if (canClean && fk.cleanable) TextButton(onClick = onClean) { Text(stringResource(Res.string.code_fork_clean_one)) }
    }
}

/** Work sessions (SPEC §55.3): shared with the project by default, or private to its author. */
@Composable
private fun WorkVisibilityRow(private: Boolean, onChange: (Boolean) -> Unit) {
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().padding(top = 16.dp, start = 4.dp, end = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(stringResource(Res.string.code_work_private), style = io.github.enricof64.eri.ui.theme.BrainType.bodySmall.copy(fontWeight = FontWeight.Medium), color = c.t1)
            Text(stringResource(if (private) Res.string.code_work_private_hint else Res.string.code_work_shared_hint),
                style = io.github.enricof64.eri.ui.theme.BrainType.meta, color = c.t3)
        }
        io.github.enricof64.eri.ui.components.BrainSwitch(private, onChange)
    }
}

/** Rows in one card: s1, radius 22, 1 px line, padding 4×14. */
@Composable
private fun RowsCard(content: @Composable androidx.compose.foundation.layout.ColumnScope.() -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.card)
    Column(Modifier.fillMaxWidth().clip(shape).background(c.s1).border(1.dp, c.line, shape).padding(horizontal = 14.dp, vertical = 4.dp), content = content)
}

/** A Mono tag on s2 (radius 5, 18 high), its text in [fg] (data colour when it means something). */
@Composable
private fun Tag(text: String, fg: androidx.compose.ui.graphics.Color) {
    Text(text, style = io.github.enricof64.eri.ui.theme.BrainType.mono.copy(fontSize = BrainFontSize.s11, lineHeight = 18.sp), color = fg, maxLines = 1,
        modifier = Modifier.height(18.dp).clip(RoundedCornerShape(5.dp)).background(BrainTheme.colors.s2).padding(horizontal = 6.dp))
}

/** Step 2: where the code comes from, the folded settings, «Apri sessione». */
@Composable
private fun SourceStep(f: NewSessionForm, vm: CodeViewModel) {
    when (f.mode) {
        CodeSessionSource.NEW -> {
            Section(stringResource(Res.string.code_mode_new))
            OutlinedTextField(
                value = f.slug, onValueChange = { v -> vm.editForm { it.copy(slug = CodeText.slug(v).ifEmpty { v.lowercase().take(63) }) } },
                label = { Text(stringResource(Res.string.code_slug)) }, singleLine = true,
                supportingText = { Text(stringResource(Res.string.code_slug_help)) },
                isError = f.slug.isNotEmpty() && !CodeText.validSlug(f.slug),
                modifier = Modifier.fillMaxWidth(),
            )
        }
        CodeSessionSource.CLONE -> {
            Section(stringResource(Res.string.code_source_clone))
            f.connections.forEach { c ->
                val name = forgeName(c.provider)
                ChoiceRow(f.cloneConnection == c.id, c.label.ifBlank { name }, listOfNotNull(name, c.login, c.webUrl).joinToString(" · ")) {
                    vm.editForm { it.copy(cloneConnection = c.id) }
                }
            }
            Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.padding(top = Space.sm)) {
                OutlinedTextField(value = f.cloneOwner, onValueChange = { v -> vm.editForm { it.copy(cloneOwner = v.trim()) } },
                    label = { Text(stringResource(Res.string.code_clone_owner)) }, singleLine = true, modifier = Modifier.weight(1f))
                OutlinedTextField(value = f.cloneRepo, onValueChange = { v -> vm.editForm { it.copy(cloneRepo = v.trim()) } },
                    label = { Text(stringResource(Res.string.code_clone_repo)) }, singleLine = true, modifier = Modifier.weight(1f))
            }
        }
        else -> {
            val p = f.selectedProject
            Text(f.project.orEmpty(), style = MaterialTheme.typography.titleMedium, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                modifier = Modifier.padding(top = Space.xs))
            Section(stringResource(Res.string.code_source))
            if (p?.git == false) {
                ChoiceRow(true, stringResource(Res.string.code_mode_direct), stringResource(Res.string.code_mode_direct_help)) {}
            } else {
                ChoiceRow(f.source == CodeSourceKind.LOCAL, stringResource(Res.string.code_source_local, p?.branch ?: "HEAD"),
                    stringResource(Res.string.code_source_local_help)) { vm.pickSource(CodeSourceKind.LOCAL) }
                f.remoteTargets.forEach { t ->
                    ChoiceRow(f.source == CodeSourceKind.REMOTE && f.remoteConnection == t.connectionId,
                        stringResource(Res.string.code_source_remote, forgeName(t.provider), "${t.owner}/${t.repo}"),
                        stringResource(Res.string.code_source_remote_help)) { vm.pickSource(CodeSourceKind.REMOTE, t.connectionId) }
                }
                ChoiceRow(f.source == CodeSourceKind.DIRECT, stringResource(Res.string.code_mode_direct),
                    stringResource(Res.string.code_mode_direct_help)) { vm.pickSource(CodeSourceKind.DIRECT) }
            }
        }
    }

    // the settings, folded: the defaults are fine to start
    Row(Modifier.fillMaxWidth().padding(top = Space.md).clickable { vm.toggleSettings() }.padding(vertical = Space.xs),
        verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(stringResource(Res.string.code_settings), style = MaterialTheme.typography.titleSmall)
            Text(listOfNotNull(codeModeLabel(f.codeMode), codeModelText(f.models, f.executor, f.reasoning),
                codeModelText(f.models, f.planner, f.plannerReasoning), f.check.ifBlank { null }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
        Icon(if (f.showSettings) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
            stringResource(if (f.showSettings) Res.string.code_settings_hide else Res.string.code_settings_show))
    }
    if (f.showSettings) {
        SessionModePicker(f, vm)
        // SPEC §125, §722: the same chip and picker as ERI Chat's composer (groups, descriptions, prices, the «Effort» row)
        val choice = io.github.enricof64.eri.chat.code.CodeModelChoice
        Section(stringResource(Res.string.code_model))
        FormPicker(f.executors, f.executor, choice.effort(f.models, f.executor, f.reasoning),
            onModel = { id -> if (id != null) vm.editForm { it.withExecutor(id) } }, onEffort = { o -> vm.editForm { it.copy(reasoning = o) } }, vm = vm)
        // the planner keeps its own row: «None» is a choice, and its picker lists the planner models
        Section(stringResource(Res.string.code_planner))
        FormPicker(f.planners, f.planner, choice.effort(f.models, f.planner, f.plannerReasoning),
            onModel = { id -> vm.editForm { it.withPlanner(id) } }, onEffort = { o -> vm.editForm { it.copy(plannerReasoning = o) } },
            empty = PickerEmpty.Named(stringResource(Res.string.code_planner_none), stringResource(Res.string.code_planner_none_help)), vm = vm)
        OutlinedTextField(
            value = f.check, onValueChange = { v -> vm.editForm { it.copy(check = v) } }, singleLine = true,
            label = { Text(stringResource(Res.string.code_check_cmd)) },
            supportingText = { Text(stringResource(Res.string.code_check_cmd_help)) },
            textStyle = MaterialTheme.typography.bodyMedium.copy(fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono),
            modifier = Modifier.fillMaxWidth().padding(top = Space.sm),
        )
    } else if (f.needsOpenspecConsent && !f.openspecConsent) {
        // a mode that needs a consent is never hidden behind the fold
        SessionModePicker(f, vm)
    }
    f.costNotes.forEach { n ->
        Text(n.ifBlank { stringResource(Res.string.code_model_paid_note) }, style = MaterialTheme.typography.bodySmall,
            color = BrainTheme.colors.amber, modifier = Modifier.padding(top = Space.xs))
    }
    Spacer(Modifier.height(Space.md))
    Button(onClick = vm::create, enabled = f.canCreate, modifier = Modifier.fillMaxWidth().height(50.dp)) {
        if (f.creating) CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
        else Text(stringResource(if (f.mode == CodeSessionSource.DIRECT) Res.string.code_start_direct else Res.string.code_open_session))
    }
    Text(stringResource(Res.string.code_open_session_help), style = MaterialTheme.typography.bodySmall,
        color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
}

/** One model of the new-session form (executor or planner): the chat's chip, opening the chat's picker. */
@Composable
private fun FormPicker(models: List<CodeModelInfo>, selected: String?, effort: io.github.enricof64.eri.chat.code.CodeEffort,
                       onModel: (String?) -> Unit, onEffort: (String) -> Unit, empty: PickerEmpty = PickerEmpty.Hidden, vm: CodeViewModel) {
    val picker = vm.state.collectAsState().value.picker
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs)) {
        ModelPickerControl(models, selected, effort, enabled = true, onSelectModel = onModel, onEffort = onEffort, empty = empty,
            fallbackName = selected, fallbackLocation = null,
            surface = picker.surface, pins = picker.pins, onTogglePin = vm::toggleModelPin, spaceScoped = picker.spaceScoped)
    }
}

// ── one session ─────────────────────────────────────────────────────────────

/** The context ring of the session (Pi's window in use), with «Compatta ora». */
@Composable
fun CodeContextRing(o: OpenSession, vm: CodeViewModel) {
    val cu = o.contextUsage ?: return
    if (cu.window <= 0) return
    val pct = cu.pct
    val m = io.github.enricof64.eri.ui.components.ContextRingMath
    val window = m.tokens(cu.window)
    val used = cu.used
    val usage = when {
        used == null -> stringResource(Res.string.ctx_ring_usage_unknown, window)
        cu.estimated -> stringResource(Res.string.ctx_ring_usage_estimated, m.tokens(used), window, m.percent(pct))
        else -> stringResource(Res.string.ctx_ring_usage, m.tokens(used), window, m.percent(pct))
    }
    // SPEC §197: what the session has cost on API models (the executor and the advisor), in the ring's popup and beside it
    val spend = o.session.cost?.takeIf { it.amount > 0 }?.let { costText(it) }
    val extra = listOfNotNull(
        if (cu.compactions > 0) org.jetbrains.compose.resources.pluralStringResource(Res.plurals.ctx_ring_compactions,
            cu.compactions, cu.compactions) else null,
        spend,
    ).joinToString("\n").ifBlank { null }
    Row(verticalAlignment = Alignment.CenterVertically) {
    if (spend != null) Text(spend, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = BrainTheme.colors.t3, maxLines = 1)
    io.github.enricof64.eri.ui.components.ContextRingButton(
        percent = pct,
        labels = io.github.enricof64.eri.ui.components.ContextRingLabels(
            title = stringResource(Res.string.ctx_ring_title),
            usage = usage,
            note = stringResource(Res.string.ctx_ring_note),
            extra = extra,
            action = if (o.closed) null else stringResource(Res.string.ctx_ring_compact_now),
            description = stringResource(Res.string.ctx_ring_description, m.percent(pct)),
        ),
        actionEnabled = o.canCompact,
        onAction = vm::compact,
        // red from where Pi compacts by itself (same rule as the web ring), 80 % when unknown
        highFrom = m.highFrom(m.thresholdPercent(cu.threshold, cu.window)),
    )
    }
}

// ── one session: ERI Chat's view with Code's extras (SPEC §91) ─────────────


/**
 * What the header and the bars above the composer show folded (SPEC §148):
 * [details] = the header's chips, path and session lines; [live] = the full
 * activity bar and terminal instead of their one slim line.
 */
class CodeFoldUi(
    val details: Boolean,
    val live: Boolean,
    val onDetails: () -> Unit,
    val onLive: () -> Unit,
)


/**
 * Under the chat's top bar, one line: status, mode, model · reasoning and the
 * «dettagli» toggle (SPEC §148). The details hold the rest, nothing removed:
 * «Modifiche (n)» / «Piano» (the panel replaces the messages on a phone), the
 * PR, visibility and ticket chips, project · branch with «Unisci» / «+1 h»,
 * and the session's numbers (autonomy, budget, cost). Folded by default on a
 * narrow window and always while the keyboard is open.
 */
@Composable
fun CodeHeader(o: OpenSession, vm: CodeViewModel, fold: CodeFoldUi) {
    val s = o.session
    val c = BrainTheme.colors
    val uri = LocalUriHandler.current
    Column(Modifier.fillMaxWidth().padding(horizontal = 14.dp).padding(bottom = 4.dp).animateContentSize(),
        verticalArrangement = Arrangement.spacedBy(6.dp)) {
        val toggleLabel = stringResource(if (fold.details) Res.string.code_details_hide else Res.string.code_details_show)
        Row(Modifier.fillMaxWidth().heightIn(min = 32.dp).clickable(role = Role.Button, onClickLabel = toggleLabel, onClick = fold.onDetails),
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            StatusChip(o.status)
            ModeBadge(o, vm)
            Text(codeModelText(s.modelInfo, s.model) ?: (s.repo ?: s.path).orEmpty(), style = CodeMonoSmall, color = c.t3, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            if (o.active && !o.connected && !o.loading) {
                Text(stringResource(Res.string.code_reconnecting), style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.amber, maxLines = 1)
            }
            // what waits behind the fold, in one glance: the changed files
            val n = o.live.files.size
            if (!fold.details && n > 0) Text(org.jetbrains.compose.resources.pluralStringResource(Res.plurals.code_details_files, n, n), style = CodeMonoSmall, color = c.t2, maxLines = 1)
            Icon(if (fold.details) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore, toggleLabel, Modifier.size(18.dp), tint = c.t3)
        }
        if (fold.details) CodeHeaderDetails(o, vm, uri)
    }
    ModeConsentDialog(o, vm)
    // SPEC §125: a switch to a paid model goes through the chat's paid confirmation
    o.paidSwitch?.let { m ->
        PaidConfirmDialog(io.github.enricof64.eri.chat.conversation.PaidConfirm(m),
            onConfirm = vm::confirmPaidSwitch, onDismiss = vm::cancelPaidSwitch)
    }
    // SPEC §193: the advisor is an API model too
    o.paidAdvisor?.let { m ->
        PaidConfirmDialog(io.github.enricof64.eri.chat.conversation.PaidConfirm(m),
            onConfirm = vm::confirmPaidAdvisor, onDismiss = vm::cancelPaidAdvisor)
    }
}

/** The header's details (SPEC §148): everything the one-line header folds away. */
@Composable
private fun CodeHeaderDetails(o: OpenSession, vm: CodeViewModel, uri: androidx.compose.ui.platform.UriHandler) {
    val s = o.session
    val c = BrainTheme.colors
    Row(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        val n = o.live.files.size
        val changes = if (n > 0) stringResource(Res.string.code_tab_changes_n, n) else stringResource(Res.string.code_tab_changes)
        ChatChip(changes, selected = o.tab == CodeTab.CHANGES,
            onClick = { vm.selectTab(if (o.tab == CodeTab.CHANGES) CodeTab.ACTIVITY else CodeTab.CHANGES) },
            icon = Icons.Rounded.Difference, height = 30.dp, fontSize = BrainFontSize.s12)
        // SPEC §147: the session's workspace, read-only
        ChatChip(stringResource(Res.string.code_tab_files), selected = o.tab == CodeTab.FILES,
            onClick = { vm.selectTab(if (o.tab == CodeTab.FILES) CodeTab.ACTIVITY else CodeTab.FILES) },
            icon = Icons.Rounded.Folder, height = 30.dp, fontSize = BrainFontSize.s12)
        if (o.hasPlan) ChatChip(planTabTitle(o), selected = o.tab == CodeTab.PLAN,
            onClick = { vm.selectTab(if (o.tab == CodeTab.PLAN) CodeTab.ACTIVITY else CodeTab.PLAN) },
            icon = Icons.Rounded.Checklist, height = 30.dp, fontSize = BrainFontSize.s12)
        // SPEC §779: the agent's own board, only when the server has it on
        if (o.hasBoard) ChatChip(stringResource(Res.string.code_tab_board) + (s.board?.takeIf { it.total > 0 }?.let { " ${it.done}/${it.total}" } ?: ""),
            selected = o.tab == CodeTab.BOARD, onClick = { vm.selectTab(if (o.tab == CodeTab.BOARD) CodeTab.ACTIVITY else CodeTab.BOARD) },
            icon = Icons.Rounded.Checklist, height = 30.dp, fontSize = BrainFontSize.s12)
        // PR chip when available
        s.pr?.let { pr ->
            val ciText = "CI ${pr.ci.passed}/${pr.ci.total}"
            val stateText = stringResource(when {
                pr.merged -> Res.string.code_pr_merged
                pr.mergeReady -> Res.string.code_pr_ready
                pr.ci.state == "failure" -> Res.string.code_pr_ci_red
                else -> Res.string.code_pr_pending
            })
            ChatChip("PR #${pr.number} · $ciText · $stateText", selected = false,
                onClick = { runCatching { uri.openUri(pr.url) } },
                height = 30.dp, fontSize = BrainFontSize.s12)
        }
        if (s.paid) PaidBadge()
        // SPEC §55.3: a work session is shared with its project or private; its author or an owner/admin switches
        if (s.spaceId != null) {
            val priv = s.visibility == "private"
            io.github.enricof64.eri.ui.components.BrainChip(
                stringResource(if (priv) Res.string.code_work_private_short else Res.string.code_work_shared_short), selected = false,
                onClick = { if (s.canManage == true && o.busy == null) vm.setVisibility(if (priv) "project" else "private") },
                icon = if (priv) Icons.Rounded.Lock else Icons.Rounded.Groups,
            )
        }
        // SPEC §85: a session working on a ticket leads back to it (the Second Brain app opens brain://work/…)
        s.ticketLink?.takeIf { it.startsWith("brain://work/") }?.let { link ->
            val host = currentCodeHost()
            io.github.enricof64.eri.ui.components.BrainChip(
                stringResource(Res.string.code_ticket_open), selected = false,
                onClick = { host.openUrl(link, newTask = true) },
                icon = Icons.Rounded.ConfirmationNumber,
            )
        }
    }
    Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        // the model is on the header's line; here where the work happens
        val bits = listOfNotNull(s.repo ?: s.path, s.branch, codeModelText(s.modelInfo, s.model))
        Text(bits.joinToString(" · "), style = CodeMonoSmall, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
            modifier = Modifier.weight(1f))
        // Merge button when PR is ready
        if (s.pr?.mergeReady == true && !s.pr!!.merged && o.busy == null) {
            TextButton(onClick = vm::mergePr, modifier = Modifier.height(30.dp)) {
                Text(stringResource(Res.string.code_merge), fontSize = BrainFontSize.s12)
            }
        }
        // Extend button when in Auto mode (semi_auto or full_auto)
        if (o.codeMode in io.github.enricof64.eri.chat.code.CodeMode.AUTO && o.busy == null) {
            TextButton(onClick = vm::extendSession, modifier = Modifier.height(30.dp)) {
                Text(stringResource(Res.string.code_extend), fontSize = BrainFontSize.s12)
            }
        }
    }
    SessionInfo(o)
}

@Composable
private fun bannerInfo(o: OpenSession): BannerInfo {
    val s = o.session
    return BannerInfo(
        project = s.repo ?: s.path, branch = s.branch, model = codeModelText(s.modelInfo, s.model),
        planner = codeModelText(s.plannerModelInfo, s.plannerModel),
        workflow = codeModeLabel(o.codeMode), permission = "",
        fullAccess = s.fullAccess, hostTools = s.hostTools,
        net = s.netAccess?.state?.takeIf { it == "on" || it == "guarded" },
    )
}

/** Before the messages: QuERI's banner (SPEC §90.3), then what a session waits for before its first turn. */
fun LazyListScope.codeListHead(o: OpenSession, vm: CodeViewModel) {
    if (o.loading) return
    item(key = "code-banner") { QueriBanner(bannerInfo(o)) }
    // SPEC §138.2: «Revoca internet» while internet is allowed for the session (no approval)
    if (o.session.netAccess?.state == "on") item(key = "code-net-revoke") {
        TextButton(onClick = { vm.revokeNet() }, enabled = o.busy == null) { Text(stringResource(Res.string.code_net_revoke)) }
    }
    if (o.live.turns.isEmpty() && o.session.status == CodeStatus.PENDING_APPROVAL) item(key = "code-direct") {
        Text(stringResource(Res.string.code_direct_waiting), style = BrainType.bodySmall, color = BrainTheme.colors.t2)
    }
    if (o.live.turns.isEmpty() && o.session.awaitingFirstMessage && o.session.status != CodeStatus.PENDING_APPROVAL) {
        item(key = "code-ready") { ReadyCard(o.session) }
    }
}

/** After the messages: approvals, check, the end of the session, the queue, errors, the summary. */
fun LazyListScope.codeListTail(o: OpenSession, vm: CodeViewModel) {
    val live = o.live
    if (o.loading) item(key = "code-loading") {
        Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(Modifier.size(22.dp), strokeWidth = 2.dp, color = BrainTheme.colors.t2)
        }
    }
    items(o.pendingKeys, key = { "code-ap-$it" }) { k -> ApprovalCard(o, k, vm) }
    live.check?.let { c -> item(key = "code-check") { CheckCard(c.ok, c.rc, c.output) } }
    live.finished?.let { f -> item(key = "code-finished") { FinishedCard(f.action, f.branch, f.commit, f.prUrl ?: o.session.prUrl) } }
    val queuePos = live.queuePosition ?: o.session.queue?.position
    // the status line says it (with who is ahead) when the server sends it
    if (o.status == CodeStatus.QUEUED && queuePos != null && queuePos > 0 && live.activity == null) {
        val queueLen = live.queueLength ?: o.session.queue?.length
        item(key = "code-queue") {
            Text(if (queueLen != null && queueLen > 0) stringResource(Res.string.code_queue_pos, queuePos, maxOf(queueLen, queuePos))
                else stringResource(Res.string.code_queued_at, queuePos), style = BrainType.meta, color = BrainTheme.colors.t2)
        }
    }
    if (!o.loading) io.github.enricof64.eri.chat.code.CodeErrors.shown(o.session, live, o.active)?.let { e ->
        item(key = "code-error") { CodeErrorCard(e, resumeEnabled = o.busy == null && !o.closed, onResume = vm::resume) }
    }
    o.session.summary?.takeIf { it.isNotBlank() && (o.closed || live.finished != null) }?.let { sum ->
        item(key = "code-summary") { SummaryCard(sum) }
    }
}

/**
 * Between the messages and the composer: the live status line (SPEC §90) and
 * the terminal — one slim line when folded (narrow window, keyboard open:
 * SPEC §148), a tap opens both in full — then «Riprendi».
 */
@Composable
fun CodeAboveComposer(o: OpenSession, vm: CodeViewModel, fold: CodeFoldUi) {
    val activity = o.live.activity?.takeIf { o.active }
    val terms = o.live.terminals
    if (activity != null || terms.isNotEmpty()) {
        if (fold.live) {
            activity?.let { CodeActivityBar(it, o.live.usage ?: o.session.usage, onFold = fold.onLive) }
            if (terms.isNotEmpty()) TerminalPane(terms, onFold = fold.onLive.takeIf { activity == null })
        } else {
            CodeLiveSlimLine(activity, terms.lastOrNull()?.command, onOpen = fold.onLive)
        }
    }
    if (io.github.enricof64.eri.chat.code.CodeChat.canResume(o) && !o.loading) {
        Row(Modifier.fillMaxWidth().padding(horizontal = 18.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(stringResource(Res.string.code_chat_resume_hint), style = BrainType.meta, color = BrainTheme.colors.t2, modifier = Modifier.weight(1f))
            io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.code_resume), onClick = vm::resume, filled = false,
                height = 32.dp, enabled = o.busy == null)
        }
    }
}

@Composable
fun OutcomeLine(t: CodeTurn) {
    val o = t.outcome ?: return
    if (o == "ok" || o == CodeReducer.CONTINUED) return
    val text = when (o) {
        "aborted" -> stringResource(Res.string.code_outcome_aborted)
        "timeout" -> stringResource(Res.string.code_outcome_timeout)
        "stall" -> stringResource(Res.string.code_outcome_stall)
        "loop" -> stringResource(Res.string.code_outcome_loop)
        "budget" -> stringResource(Res.string.code_outcome_budget)
        "interrupted" -> stringResource(Res.string.code_outcome_interrupted)
        "cap" -> stringResource(Res.string.code_outcome_cap)
        else -> stringResource(Res.string.code_outcome_error)
    }
    val color = when {
        o == "aborted" -> BrainTheme.colors.t2
        o == "loop" || o == "budget" || o == "interrupted" || o == "cap" -> BrainTheme.colors.amber
        else -> BrainTheme.colors.rose
    }
    // P3: a known `error_code` says what happened better than the outcome and the raw error
    val known = io.github.enricof64.eri.chat.code.CodeErrors.kindOf(t.errorCode)?.let { stringResource(codeErrorRes(it)) }
    val errorText = if (o == "aborted") text else listOfNotNull(text, t.error).joinToString(" — ")
    Text(known ?: errorText, style = MaterialTheme.typography.labelMedium, color = color)
}

/** The last bash outputs (terminal accent of SPEC §90.3), folded to one line by default. */
@Composable
private fun TerminalPane(terms: List<TerminalOut>, onFold: (() -> Unit)? = null) {
    var open by rememberSaveable { mutableStateOf(false) }
    val last = terms.last()
    Column(Modifier.fillMaxWidth().background(Color(0xFF0A0C0F))) {
        HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
        Row(Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.heightIn(min = 40.dp).padding(horizontal = Space.lg),
            verticalAlignment = Alignment.CenterVertically) {
            Icon(Icons.Rounded.Terminal, null, Modifier.size(16.dp), tint = BrainTheme.colors.aqua)
            Spacer(Modifier.width(Space.sm))
            Text("$ " + (last.command ?: "bash"), style = MaterialTheme.typography.labelMedium, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                color = BrainTheme.colors.t2, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            Text(stringResource(if (open) Res.string.code_terminal_hide else Res.string.code_terminal_show),
                style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.t3)
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = BrainTheme.colors.t3)
            onFold?.let { FoldButton(it) }
        }
        if (open) {
            val scroll = rememberScrollState()
            LaunchedEffect(last.text.length) { scroll.scrollTo(scroll.maxValue) }
            Column(Modifier.fillMaxWidth().heightIn(max = 240.dp).verticalScroll(scroll).padding(horizontal = Space.lg, vertical = Space.xs)) {
                terms.takeLast(6).forEach { t ->
                    Text("$ " + (t.command ?: "bash"), style = MaterialTheme.typography.bodySmall, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                        color = BrainTheme.colors.aqua)
                    Text(t.text.trimEnd().ifEmpty { "…" }, style = MaterialTheme.typography.bodySmall.copy(fontSize = BrainFontSize.s12, lineHeight = 16.sp),
                        fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, color = BrainTheme.colors.t1, modifier = Modifier.padding(bottom = Space.sm))
                }
            }
        }
    }
}

/** SPEC §28.5: the session was opened empty — the environment is ready, the first message starts the work. */
@Composable
private fun ReadyCard(s: io.github.enricof64.eri.shared.history.CodeSession) {
    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow, shape = MaterialTheme.shapes.medium,
        modifier = Modifier.fillMaxWidth().padding(vertical = Space.sm)) {
        Column(Modifier.padding(Space.md)) {
            Text(stringResource(Res.string.code_ready_title), style = MaterialTheme.typography.titleMedium)
            val where = listOfNotNull(s.repo ?: s.path, s.branch).joinToString(" · ")
            if (where.isNotBlank()) Text(where, style = MaterialTheme.typography.bodySmall, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
            Text(stringResource(Res.string.code_ready_body, assistantLabel()), style = MaterialTheme.typography.bodyMedium,
                modifier = Modifier.padding(top = Space.sm))
        }
    }
}

/** P3: budget bar, project context, cost and an archived workspace, under the session header. */
@Composable
private fun SessionInfo(o: OpenSession) {
    // the context usage now lives in the top bar's ring (SPEC §25.19)
    val budget = io.github.enricof64.eri.chat.code.CodeBudgetView.of(o.session, o.live)?.takeIf { o.active || it.llmCalls > 0 }
    val parked = io.github.enricof64.eri.chat.code.codeParked(o.session, o.live)
    val cost = o.session.cost
    val auto = o.autoView
    if (budget == null && !parked && cost == null && auto == null) return
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.lg).padding(bottom = Space.xs)) {
        auto?.let { AutoUsageLine(it) }
        budget?.let { BudgetBar(it) }
        cost?.let { Text(costText(it), style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.amber, maxLines = 1) }
        if (parked) ParkedNote()
    }
}

// ── approvals ───────────────────────────────────────────────────────────────

@Composable
private fun ApprovalCard(o: OpenSession, key: String, vm: CodeViewModel) {
    val host = currentCodeHost()
    val ui = o.approvals[key] ?: CodeApprovalUi.Preparing
    val p = o.live.pending.firstOrNull { it.requestId == key }
    val title = when (key) {
        CodeApprovals.START -> stringResource(Res.string.code_approval_start, o.session.path ?: "")
        CodeApprovals.PR -> stringResource(Res.string.code_approval_pr, o.session.branch ?: "")
        CodeApprovals.PUBLISH -> stringResource(Res.string.code_approval_publish, o.session.path ?: "")
        CodeApprovals.FULL_AUTO -> stringResource(Res.string.code_mode_confirm_title, codeModeLabel(CodeMode.FULL_AUTO))
        CodeApprovals.HOST_ACCESS -> stringResource(Res.string.code_approval_host_access)
        else -> stringResource(Res.string.code_approval_tool, p?.reason ?: "?")
    }
    val unlockTitle = stringResource(Res.string.code_unlock_title, title)
    val unlockSub = stringResource(Res.string.code_unlock_subtitle)
    val noLock = stringResource(Res.string.code_unlock_none)
    Surface(shape = MaterialTheme.shapes.large, color = BrainTheme.colors.amberDeep,
        modifier = Modifier.fillMaxWidth().padding(vertical = Space.xs).border(1.dp, BrainTheme.colors.amberContainer, MaterialTheme.shapes.large)) {
        Column(Modifier.padding(Space.md)) {
            Text(title, style = MaterialTheme.typography.titleSmall, color = BrainTheme.colors.amber)
            p?.args?.takeIf { it.isNotBlank() }?.let {
                Text(it, style = MaterialTheme.typography.bodySmall, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, color = BrainTheme.colors.t1,
                    modifier = Modifier.padding(top = Space.xs).horizontalScroll(rememberScrollState()))
            }
            if (key == CodeApprovals.START) Text(stringResource(Res.string.code_approval_start_why), style = MaterialTheme.typography.bodySmall,
                color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.xs))
            if (key == CodeApprovals.HOST_ACCESS) Text(stringResource(Res.string.code_host_access_help), style = MaterialTheme.typography.bodySmall,
                color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.xs))
            if (key == CodeApprovals.FULL_AUTO) Text(stringResource(Res.string.code_mode_full_auto_help), style = MaterialTheme.typography.bodySmall,
                color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.xs))
            // SPEC §138.2: the exfiltration guard's request — only this one, or internet for the session
            if (p?.netSession == true) Text(stringResource(Res.string.code_net_help), style = MaterialTheme.typography.bodySmall,
                color = BrainTheme.colors.t2, modifier = Modifier.padding(top = Space.xs))
            Spacer(Modifier.height(Space.sm))
            when (ui) {
                CodeApprovalUi.Preparing -> Text(stringResource(Res.string.code_approval_preparing), style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.t2)
                is CodeApprovalUi.WaitingPhone -> {
                    Text(stringResource(Res.string.code_approval_waiting), style = MaterialTheme.typography.bodyMedium, color = BrainTheme.colors.t1)
                    TextButton(onClick = { host.openApprovalInSecondBrain(ui.approvalId) }) { Text(stringResource(Res.string.code_approval_open_sb)) }
                }
                is CodeApprovalUi.CanDecide -> Column(verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                    Row(horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                        Button(onClick = {
                            host.unlockThen(unlockTitle, unlockSub, onNoLock = { host.toast(noLock, long = true) }) {
                                vm.decide(key, approve = true)
                            }
                        }, enabled = o.busy == null) {
                            Text(stringResource(if (p?.netSession == true) Res.string.code_net_only_this else Res.string.code_approve))
                        }
                        OutlinedButton(onClick = { vm.decide(key, approve = false) }, enabled = o.busy == null) { Text(stringResource(Res.string.code_deny)) }
                    }
                    if (p?.remember == true) {
                        TextButton(onClick = {
                            host.unlockThen(unlockTitle, unlockSub, onNoLock = { host.toast(noLock, long = true) }) {
                                vm.approveForSession(key)
                            }
                        }, enabled = o.busy == null, modifier = Modifier.fillMaxWidth()) {
                            Text(stringResource(if (p?.netSession == true) Res.string.code_net_session else Res.string.code_approve_session))
                        }
                    }
                }
                is CodeApprovalUi.Decided -> Text(approvalStatus(ui.status), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.t2)
            }
        }
    }
}

@Composable
private fun approvalStatus(status: String): String = when (status) {
    "approved", "executed" -> stringResource(Res.string.code_approval_approved)
    "denied" -> stringResource(Res.string.code_approval_denied)
    "expired" -> stringResource(Res.string.code_approval_expired)
    "failed" -> stringResource(Res.string.code_approval_failed)
    else -> stringResource(Res.string.code_approval_cancelled)
}



@Composable
private fun CheckCard(ok: Boolean?, rc: Int?, output: String) {
    val color = when (ok) { true -> BrainTheme.colors.aqua; false -> BrainTheme.colors.rose; null -> BrainTheme.colors.t2 }
    var open by rememberSaveable { mutableStateOf(ok == false) }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .background(MaterialTheme.colorScheme.surfaceContainer).clickable { open = !open }.padding(Space.md)) {
        Text(stringResource(if (ok == true) Res.string.code_check_ok else Res.string.code_check_failed, rc ?: 0),
            style = MaterialTheme.typography.labelLarge, color = color)
        if (open && output.isNotBlank()) Text(output.takeLast(3000), style = MaterialTheme.typography.bodySmall.copy(fontSize = BrainFontSize.s12),
            fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs))
    }
}

/**
 * SPEC §27.10: the `!` bypass's answer. NOT a chat bubble — `OpenSession.directExecOutput`'s
 * own doc comment explains why — and NOT the composer's `Toast` either, used everywhere else
 * in this screen for a one-line notice (`ChatHome.toast`, `LENGTH_SHORT`): that cuts to a
 * couple of lines and dismisses itself in ~2s, while hostops' own answer shape is
 * `[exit N] on the server (…)\nstdout:\n…\nstderr:\n…` — multi-line, sometimes long, and the
 * one thing worth reading carefully after running a command with no approval wait at all.
 * Same scrollable, selectable, monospace convention as [io.github.enricof64.eri.chat.ui.FilePreviewDialog]'s
 * file preview (ProjectFoldersUi.kt) — a dialog the owner dismisses on their own, with a copy
 * action, instead of racing a timer.
 */
@Composable
fun DirectExecResultDialog(output: String, onDismiss: () -> Unit) {
    val host = currentCodeHost()
    val title = stringResource(Res.string.code_direct_exec_title)
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(title) },
        text = {
            SelectionContainer {
                Text(output, style = MaterialTheme.typography.bodySmall.copy(fontSize = BrainFontSize.s12),
                    fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                    modifier = Modifier.heightIn(max = 400.dp).verticalScroll(rememberScrollState()))
            }
        },
        confirmButton = { TextButton(onClick = { host.copyText(title, output) }) { Text(stringResource(Res.string.action_copy)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) } },
    )
}

@Composable
private fun FinishedCard(action: String?, branch: String?, commit: String?, prUrl: String?) {
    val uri = LocalUriHandler.current
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .background(MaterialTheme.colorScheme.surfaceContainer).padding(Space.md)) {
        Text(when (action) {
            "discard" -> stringResource(Res.string.code_finished_discard)
            "pr" -> stringResource(Res.string.code_finished_pr)
            "publish" -> stringResource(Res.string.code_finished_publish)
            else -> stringResource(Res.string.code_finished_keep)
        }, style = MaterialTheme.typography.labelLarge)
        listOfNotNull(branch, commit?.take(10)).joinToString(" · ").takeIf { it.isNotBlank() }?.let {
            Text(it, style = MaterialTheme.typography.bodySmall, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        prUrl?.let { u -> TextButton(onClick = { runCatching { uri.openUri(u) } }) { Text(stringResource(Res.string.code_open_pr)) } }
    }
}

// ── changes ─────────────────────────────────────────────────────────────────

@Composable
fun ChangesPane(o: OpenSession, vm: CodeViewModel) {
    var confirm by remember { mutableStateOf<String?>(null) }
    var pickForge by remember { mutableStateOf<String?>(null) }
    var chosen by remember { mutableStateOf<String?>(null) }
    val d = o.diff ?: DiffState()
    Column(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.weight(1f).fillMaxWidth(),
            contentPadding = androidx.compose.foundation.layout.PaddingValues(horizontal = Space.md, vertical = Space.sm)) {
            item(key = "head") {
                Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                    val add = d.files.sumOf { it.added }
                    val del = d.files.sumOf { it.removed }
                    Text(stringResource(Res.string.code_diff_summary, d.files.size, add, del), style = MaterialTheme.typography.labelLarge,
                        modifier = Modifier.weight(1f))
                    IconButton(onClick = vm::loadDiff) { Icon(Icons.Rounded.Refresh, stringResource(Res.string.code_refresh)) }
                }
                OutlinedButton(onClick = vm::runCheck, enabled = o.session.check != null && !o.active && !o.checking && !o.closed,
                    modifier = Modifier.fillMaxWidth()) {
                    if (o.checking) CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp)
                    else Text(if (o.session.check != null) stringResource(Res.string.code_run_check_cmd, o.session.check!!)
                        else stringResource(Res.string.code_run_check_none), maxLines = 1, overflow = TextOverflow.Ellipsis)
                }
                o.live.check?.let { c -> CheckCard(c.ok, c.rc, c.output) }
                if (d.truncated) Text(stringResource(Res.string.code_diff_truncated), style = MaterialTheme.typography.bodySmall, color = BrainTheme.colors.amber)
                d.error?.let { ErrorBox(it) }
            }
            if (d.loading && d.files.isEmpty()) item { Box(Modifier.fillMaxWidth().padding(Space.xl), contentAlignment = Alignment.Center) { CircularProgressIndicator() } }
            if (!d.loading && d.files.isEmpty() && d.error == null) item {
                Text(stringResource(Res.string.code_diff_empty), style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    modifier = Modifier.padding(vertical = Space.lg))
            }
            items(d.files, key = { "f-" + it.path }) { f -> DiffFileCard(f) }
        }
        FinishBar(o, onKeep = { confirm = "keep" }, onDiscard = { confirm = "discard" }, onForge = { action ->
            val ts = o.targets(action)
            if (ts.size > 1) pickForge = action else { chosen = ts.singleOrNull()?.connection?.id; confirm = action }
        })
    }
    confirm?.let { action ->
        ConfirmDialog(
            title = stringResource(when (action) {
                "discard" -> Res.string.code_discard; CodeApprovals.PR -> Res.string.code_pr
                CodeApprovals.PUBLISH -> Res.string.code_publish; else -> Res.string.code_keep
            }),
            text = when (action) {
                "discard" -> stringResource(Res.string.code_discard_text)
                CodeApprovals.PR -> stringResource(Res.string.code_pr_text)
                CodeApprovals.PUBLISH -> stringResource(Res.string.code_publish_text, o.session.path ?: "")
                else -> stringResource(if (o.session.mode == CodeSessionSource.DIRECT) Res.string.code_keep_direct_text else Res.string.code_keep_text)
            },
            confirm = stringResource(Res.string.code_confirm),
            onDismiss = { confirm = null },
        ) { vm.finish(action, if (action == CodeApprovals.PR || action == CodeApprovals.PUBLISH) chosen else null) }
    }
    pickForge?.let { action ->
        ForgeDialog(o.targets(action), onDismiss = { pickForge = null }) { t -> pickForge = null; chosen = t.connection.id; confirm = action }
    }
}

@Composable
private fun FinishBar(o: OpenSession, onKeep: () -> Unit, onDiscard: () -> Unit, onForge: (String) -> Unit) {
    if (o.closed) return
    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.md, vertical = Space.sm)) {
        val enabled = o.canFinish && o.busy == null && !o.prPending
        Row(horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.fillMaxWidth()) {
            Button(onClick = onKeep, enabled = enabled, modifier = Modifier.weight(1f)) { Text(stringResource(Res.string.code_keep)) }
            OutlinedButton(onClick = onDiscard, enabled = enabled, modifier = Modifier.weight(1f)) { Text(stringResource(Res.string.code_discard)) }
        }
        val action = o.forgeAction
        val offered = action != null && o.capabilities?.offers(o.session.mode, action) != false
        val forgeOk = offered && o.targets(action!!).isNotEmpty()
        if (action != null) {
            OutlinedButton(onClick = { onForge(action) }, enabled = enabled && forgeOk, modifier = Modifier.fillMaxWidth().padding(top = Space.xs)) {
                Text(stringResource(if (action == CodeApprovals.PUBLISH) Res.string.code_publish else Res.string.code_pr))
            }
        }
        val why = when {
            o.prPending -> stringResource(Res.string.code_pr_waiting)
            o.active -> stringResource(Res.string.code_finish_running)
            action == null -> stringResource(Res.string.code_pr_only_branch)
            o.capabilities != null && !forgeOk -> stringResource(Res.string.code_pr_no_forge)
            else -> null
        }
        why?.let { Text(it, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = Space.xs)) }
    }
}

@Composable
private fun ForgeDialog(targets: List<CodeCapabilities.Target>, onDismiss: () -> Unit, onPick: (CodeCapabilities.Target) -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.code_pr_pick_forge)) },
        text = {
            Column {
                targets.forEach { t ->
                    val c = t.connection
                    ChoiceRow(false, forgeName(t.provider) + (c.label.ifBlank { null }?.let { " · $it" } ?: ""),
                        listOfNotNull(c.login, c.webUrl).joinToString(" · ")) { onPick(t) }
                }
            }
        },
        confirmButton = {},
        dismissButton = { TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

private fun forgeName(id: String) = when (id) { "github" -> "GitHub"; "forgejo" -> "Forgejo"; else -> id }

@Composable
private fun DiffFileCard(f: DiffFile) {
    var open by rememberSaveable(f.path) { mutableStateOf(f.lines.size <= 80) }
    val statusColor = when (f.status) { "added" -> BrainTheme.colors.aqua; "deleted" -> BrainTheme.colors.rose; "renamed" -> BrainTheme.colors.lilac; else -> BrainTheme.colors.amber }
    Column(Modifier.fillMaxWidth().padding(vertical = Space.xs).clip(MaterialTheme.shapes.medium)
        .border(1.dp, MaterialTheme.colorScheme.outlineVariant, MaterialTheme.shapes.medium)) {
        Row(Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.surfaceContainer).clickable(role = Role.Button) { open = !open }
            .padding(horizontal = Space.md, vertical = Space.sm).semantics { contentDescription = f.path },
            verticalAlignment = Alignment.CenterVertically) {
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(18.dp))
            Spacer(Modifier.width(Space.xs))
            Text(f.status.take(1).uppercase(), style = MaterialTheme.typography.labelMedium, color = statusColor, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono)
            Spacer(Modifier.width(Space.sm))
            Text(f.path, style = MaterialTheme.typography.bodySmall, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, maxLines = 1,
                overflow = TextOverflow.StartEllipsis, modifier = Modifier.weight(1f))
            Text("+${f.added}", style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.aqua, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono)
            Spacer(Modifier.width(Space.xs))
            Text("−${f.removed}", style = MaterialTheme.typography.labelSmall, color = BrainTheme.colors.rose, fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono)
        }
        if (open) {
            if (f.binary) Text(stringResource(Res.string.code_diff_binary), style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(Space.md))
            Column(Modifier.fillMaxWidth().background(Color(0xFF0E1013)).horizontalScroll(rememberScrollState())) {
                f.lines.forEach { l ->
                    val (bg, fg) = when (l.kind) {
                        DiffKind.ADD -> Color(0xFF12301F) to Color(0xFFB5F0C9)
                        DiffKind.DEL -> Color(0xFF3A1717) to Color(0xFFFFC2BD)
                        DiffKind.HUNK -> Color(0xFF1B2030) to BrainTheme.colors.lilac
                        DiffKind.META -> Color.Transparent to BrainTheme.colors.t3
                        DiffKind.CONTEXT -> Color.Transparent to BrainTheme.colors.t2
                    }
                    val sign = when (l.kind) { DiffKind.ADD -> "+"; DiffKind.DEL -> "-"; DiffKind.CONTEXT -> " "; else -> "" }
                    val no = when (l.kind) { DiffKind.DEL -> l.oldNo; else -> l.newNo }?.toString()?.padStart(4) ?: "    "
                    Text((if (l.kind == DiffKind.HUNK || l.kind == DiffKind.META) "" else "$no ") + sign + l.text,
                        style = MaterialTheme.typography.bodySmall.copy(fontSize = BrainFontSize.s12, lineHeight = 16.sp), fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono,
                        color = fg, softWrap = false, modifier = Modifier.background(bg).padding(horizontal = Space.sm).widthIn(min = 360.dp))
                }
                if (f.hidden > 0) Text(stringResource(Res.string.code_diff_hidden, f.hidden), style = MaterialTheme.typography.bodySmall,
                    color = BrainTheme.colors.t3, modifier = Modifier.padding(Space.sm))
            }
        }
    }
}

/**
 * «Nuovo progetto» (SPEC §112): the three kinds, their fields, the inline approval card
 * while a forge write waits for it, progress, error with «Riprova», the outcome.
 */
@OptIn(androidx.compose.foundation.layout.ExperimentalLayoutApi::class)
@Composable
private fun NewProjectScreen(np: NewProjectUi, vm: CodeViewModel) {
    val f = np.form
    val editable = np.phase == NewProjectPhase.FORM || np.phase == NewProjectPhase.ERROR
    PageTopBar(stringResource(Res.string.new_project_title), vm::closeNewProject)
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = Space.lg, vertical = Space.sm)
        .widthIn(max = 720.dp)) {
        androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
            NewProjectKind.entries.forEach { k ->
                FilterChip(selected = f.kind == k, enabled = editable, onClick = { vm.editNewProject { it.copy(kind = k) } },
                    label = { Text(stringResource(when (k) {
                        NewProjectKind.SCRATCH -> Res.string.new_project_kind_scratch
                        NewProjectKind.FORK -> Res.string.new_project_kind_fork
                        NewProjectKind.LOCAL -> Res.string.new_project_kind_local
                    })) })
            }
        }
        Spacer(Modifier.height(Space.sm))
        // SPEC §126: «Dove» only with the personal space and at least one work space
        if (np.showSpaceRow) {
            Text(stringResource(Res.string.new_project_space), style = MaterialTheme.typography.labelMedium)
            androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                np.spaces.forEach { sp ->
                    FilterChip(selected = f.spaceId == sp.id, enabled = editable,
                        onClick = { vm.selectNewProjectSpace(sp.id) },
                        label = { Text(if (sp.isWork) sp.name.ifBlank { sp.id } else stringResource(Res.string.new_project_space_personal)) })
                }
            }
            Spacer(Modifier.height(Space.sm))
        }
        if (f.kind == NewProjectKind.FORK) {
            NpField(f.sourceUrl, Res.string.new_project_source_url, editable, hint = Res.string.new_project_source_url_hint) { v ->
                vm.editNewProject { it.copy(sourceUrl = v.trim()) } }
        }
        NpField(f.name, Res.string.new_project_name, editable,
            hint = if (f.kind == NewProjectKind.FORK) null else Res.string.new_project_name_hint,
            placeholder = if (f.kind == NewProjectKind.FORK) NewProjectFormLogic.repoNameFromUrl(f.sourceUrl) else null) { v ->
            vm.editNewProject { it.copy(name = v.trim()) } }
        NpField(f.description, Res.string.new_project_description, editable, singleLine = false) { v ->
            vm.editNewProject { it.copy(description = v.take(350)) } }
        if (f.kind != NewProjectKind.LOCAL) {
            Text(stringResource(Res.string.new_project_connection), style = MaterialTheme.typography.labelMedium,
                modifier = Modifier.padding(top = Space.sm))
            androidx.compose.foundation.layout.FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs)) {
                np.connections.forEach { c ->
                    FilterChip(selected = f.connectionId == c.id, enabled = editable,
                        onClick = { vm.editNewProject { it.copy(connectionId = c.id) } },
                        label = { Text(listOfNotNull(c.label.ifBlank { c.provider }, c.login).joinToString(" · ")) })
                }
            }
        }
        // SPEC §126: linking a connection to a space is web-only (code.web_only): the app only shows the hint
        if (np.showUnlinkedHint) {
            val host = currentCodeHost()
            val spaceName = np.spaces.firstOrNull { it.id == f.spaceId }?.name?.ifBlank { null } ?: f.spaceId.orEmpty()
            // Impostazioni → Spazi is where a saved connection is linked to a space (§54.7)
            val link = f.spaceId?.let { IntegrationsUi.link(np.webBase, IntegrationsUi.settingsPath("spazi")) }
            Column(Modifier.padding(top = Space.xs)) {
                Text(stringResource(Res.string.new_project_not_linked, np.unlinkedConnections.firstOrNull()?.label.orEmpty().ifEmpty {
                    stringResource(Res.string.new_project_unlinked_fallback)
                }, spaceName), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
                if (link != null) {
                    TextButton(onClick = { host.openHttps(link) }) { Text(stringResource(Res.string.new_project_link_connection, spaceName)) }
                }
            }
        }
        if (f.kind == NewProjectKind.SCRATCH) {
            NpField(f.repoOwner.orEmpty(), Res.string.new_project_repo_owner, editable) { v ->
                vm.editNewProject { it.copy(repoOwner = v.trim().ifEmpty { null }) } }
            NpSwitch(Res.string.new_project_private, f.private, editable) { v -> vm.editNewProject { it.copy(private = v) } }
            NpField(f.license.orEmpty(), Res.string.new_project_license, editable) { v ->
                vm.editNewProject { it.copy(license = v.trim().ifEmpty { null }) } }
            NpField(f.gitignore.orEmpty(), Res.string.new_project_gitignore, editable) { v ->
                vm.editNewProject { it.copy(gitignore = v.trim().ifEmpty { null }) } }
        }
        if (f.kind == NewProjectKind.LOCAL) {
            NpSwitch(Res.string.new_project_git_init, f.gitInit, editable) { v -> vm.editNewProject { it.copy(gitInit = v) } }
            NpSwitch(Res.string.new_project_brain_project, f.brainProject, editable) { v -> vm.editNewProject { it.copy(brainProject = v) } }
        }
        NpSwitch(Res.string.new_project_open_session, f.openSession, editable) { v -> vm.editNewProject { it.copy(openSession = v) } }
        if (f.openSession) {
            NpField(f.task, Res.string.new_project_task, editable, hint = Res.string.new_project_task_hint, singleLine = false) { v ->
                vm.editNewProject { it.copy(task = v) } }
        }
        np.formError?.let { ErrorBox(stringResource(newProjectErrorText(it))) }
        Spacer(Modifier.height(Space.md))
        when (np.phase) {
            NewProjectPhase.FORM -> io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.new_project_button),
                onClick = vm::submitNewProject, icon = Icons.Rounded.AddBox, height = 50.dp, modifier = Modifier.fillMaxWidth())
            NewProjectPhase.SUBMITTING, NewProjectPhase.RUNNING -> Row(verticalAlignment = Alignment.CenterVertically) {
                CircularProgressIndicator(Modifier.size(20.dp))
                Spacer(Modifier.width(Space.sm))
                Text(stringResource(Res.string.new_project_creating))
            }
            NewProjectPhase.APPROVAL -> {
                np.approval?.let { card ->
                    currentCodeHost().InlineApproval(card, np.deciding, null,
                        if (card.canApprove && card.nonce != null) { approve: Boolean, _: Boolean -> vm.decideNewProjectApproval(approve) } else null)
                }
                Spacer(Modifier.height(Space.xs))
                Text(stringResource(Res.string.new_project_approval_waiting), style = MaterialTheme.typography.bodySmall)
            }
            NewProjectPhase.ERROR -> {
                ErrorBox(if (np.error == "denied") stringResource(Res.string.new_project_denied)
                    else np.error ?: stringResource(Res.string.new_project_error))
                io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.new_project_retry),
                    onClick = vm::submitNewProject, height = 50.dp, modifier = Modifier.fillMaxWidth())
            }
            NewProjectPhase.DONE -> {
                val host = currentCodeHost()
                val copiedLabel = stringResource(Res.string.copied)
                val folder = np.result?.folderPath ?: np.result?.folder
                Text(stringResource(Res.string.new_project_success), style = MaterialTheme.typography.titleSmall)
                np.result?.repo?.url?.let { Text(it, style = MaterialTheme.typography.bodySmall) }
                if (folder != null) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(folder, style = MaterialTheme.typography.bodySmall, modifier = Modifier.weight(1f))
                        TextButton(onClick = {
                            host.copyText("folder", folder)
                            host.toast(copiedLabel)
                        }) { Text(stringResource(Res.string.action_copy)) }
                    }
                }
                Spacer(Modifier.height(Space.sm))
                val projectUrl = np.result?.projectUrl?.let { IntegrationsUi.link(np.webBase, it) }
                if (projectUrl != null) {
                    io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.new_project_open_work),
                        onClick = { host.openHttps(projectUrl) }, height = 50.dp, modifier = Modifier.fillMaxWidth())
                    Spacer(Modifier.height(Space.xs))
                }
                if (np.result?.sessionId != null) {
                    io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.new_project_open_session_button),
                        onClick = vm::openCreatedSession, height = 50.dp, modifier = Modifier.fillMaxWidth())
                    Spacer(Modifier.height(Space.xs))
                }
                io.github.enricof64.eri.ui.components.BrainButton(stringResource(Res.string.new_project_close),
                    onClick = vm::closeNewProject, height = 50.dp, modifier = Modifier.fillMaxWidth())
            }
        }
        np.error?.takeIf { np.phase == NewProjectPhase.APPROVAL }?.let { ErrorBox(it) }
        Spacer(Modifier.height(Space.xl))
    }
}

private fun newProjectErrorText(e: NewProjectFormError): StringResource = when (e) {
    NewProjectFormError.NAME_REQUIRED -> Res.string.new_project_error_name_required
    NewProjectFormError.NAME_INVALID -> Res.string.new_project_error_name_invalid
    NewProjectFormError.SOURCE_REQUIRED -> Res.string.new_project_error_source_required
    NewProjectFormError.CONNECTION_REQUIRED -> Res.string.new_project_error_connection_required
    NewProjectFormError.SESSION_NEEDS_GIT -> Res.string.new_project_error_session_needs_git
}

@Composable
private fun NpField(value: String, label: StringResource, enabled: Boolean, hint: StringResource? = null, placeholder: String? = null,
                    singleLine: Boolean = true, onChange: (String) -> Unit) {
    OutlinedTextField(value = value, onValueChange = onChange, label = { Text(stringResource(label)) },
        enabled = enabled, singleLine = singleLine, minLines = if (singleLine) 1 else 2,
        placeholder = (placeholder ?: hint?.let { stringResource(it, assistantLabel()) })?.let { p -> { Text(p) } },
        modifier = Modifier.fillMaxWidth().padding(top = Space.xs))
}

@Composable
private fun NpSwitch(label: StringResource, checked: Boolean, enabled: Boolean, onChange: (Boolean) -> Unit) {
    Row(Modifier.fillMaxWidth().padding(vertical = Space.xs), verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.SpaceBetween) {
        Text(stringResource(label), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        Switch(checked, onChange, enabled = enabled)
    }
}


