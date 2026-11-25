package io.github.enricof64.eri.chatui.code

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.CodeStatus
import io.github.enricof64.eri.chat.code.CodeActivity
import io.github.enricof64.eri.chat.code.CodeLive
import io.github.enricof64.eri.chat.code.CodeTurn
import io.github.enricof64.eri.chatui.panel.PanelMarker
import io.github.enricof64.eri.chatui.panel.PanelPageHeader
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.components.EriOrb
import io.github.enricof64.eri.ui.components.OrbMode
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * One open ERI Code session: the header, the conversation of the turns (what was asked, the steps the agent took, its answer)
 * streaming live, and the cards the session needs (waiting for approval, finished). The stream is followed only while this
 * page is on screen and the app is in front ([CodeController.attach] / [detach][CodeController.detach]).
 */
@Composable
internal fun CodeSessionPage(controller: CodeController, foreground: Boolean) {
    val c = BrainTheme.colors
    val o by controller.view.collectAsState()
    DisposableEffect(foreground, o?.session?.id) {
        if (foreground) controller.attach()
        onDispose { controller.detach() }
    }
    val v = o
    Column(Modifier.fillMaxSize().background(c.bg)) {
        PanelPageHeader(
            v?.session?.let(CodeRules::title) ?: stringResource(Res.string.panel_nav_code), controller::closeSession,
            subtitle = v?.let { sessionSubtitle(it) },
        )
        when {
            v == null -> Unit
            v.loading -> Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) { EriOrb(size = 72.dp, mode = OrbMode.THINKING) }
            v.loadFailed -> Column(Modifier.padding(Space.xl), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(stringResource(Res.string.codeui_load_failed), style = BrainType.body, color = c.t2)
                TextButton(onClick = controller::retry) { Text(stringResource(Res.string.chat_retry), color = c.t1) }
            }
            else -> SessionBody(controller, v)
        }
    }
}

private fun sessionSubtitle(v: OpenCode): String? =
    listOfNotNull(v.session.path, v.session.branch).joinToString(" · ").ifBlank { null }

@Composable
private fun SessionBody(controller: CodeController, v: OpenCode) {
    val c = BrainTheme.colors
    val labels = ChatMarkdownLabels(
        copyCode = stringResource(Res.string.chat_copy_code),
        copied = stringResource(Res.string.chat_copied),
        code = stringResource(Res.string.chat_code),
    )
    Column(Modifier.fillMaxSize()) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 20.dp, vertical = 4.dp), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        StatusChip(v.status)
        if (CodeRules.isWork(v.session)) PanelMarker(stringResource(Res.string.codeui_work))
        val queue = v.live.queuePosition
        if (queue != null && queue > 0) Text(
            stringResource(Res.string.codeui_queue_pos, queue, maxOf(v.live.queueLength ?: queue, queue)), style = BrainType.meta, color = c.t3,
        )
        if (!v.connected && CodeRules.isLive(v.status)) Text(stringResource(Res.string.codeui_reconnecting), style = BrainType.meta, color = c.t3)
    }
    CodeSessionInfo(controller, v)
    CodeTabs(controller, v)
    if (v.tab == CodeTab.CHANGES) { Box(Modifier.weight(1f).fillMaxWidth()) { ChangesPane(controller, v) }; return@Column }
    if (v.tab == CodeTab.FILES) { Box(Modifier.weight(1f).fillMaxWidth()) { FilesPane(controller, v) }; return@Column }
    val turns = v.live.turns
    // newest at the bottom: a reversed list stays anchored there while the last answer grows
    val rows = remember(turns) { turns.mapIndexed { i, t -> i to t }.asReversed() }
    Box(Modifier.weight(1f).fillMaxWidth()) {
        if (turns.isEmpty() && v.pendingKeys.isEmpty()) {
            Text(stringResource(if (v.status == CodeStatus.PENDING_APPROVAL) Res.string.codeui_direct_waiting else Res.string.codeui_session_empty),
                style = BrainType.body, color = c.t3, modifier = Modifier.padding(Space.xl))
        }
        LazyColumn(Modifier.fillMaxSize(), reverseLayout = true, contentPadding = PaddingValues(vertical = Space.md)) {
            item("tail") { SessionTail(controller, v) }
            items(rows, key = { it.first }) { (_, t) -> TurnView(t, labels, active = t.outcome == null && v.live.running, activity = v.live.activity) }
        }
    }
    // SPEC §90: what the agent does right now, above the composer (only while it works)
    v.live.activity?.takeIf { v.active }?.let { CodeActivityBar(it, v.live.usage ?: v.session.usage) }
    CodeNoticeLine(controller)
    if (v.canResume) TextButton(onClick = controller::resume, enabled = v.busy == null, modifier = Modifier.padding(horizontal = 12.dp)) {
        Text(stringResource(Res.string.codeui_resume), color = c.t1)
    }
    if (v.canSend) CodeComposer(controller, v) else if (v.closed) {
        Text(stringResource(Res.string.codeui_closed), style = BrainType.bodySmall, color = c.t3, modifier = Modifier.padding(horizontal = 20.dp, vertical = 12.dp))
    }
    }
}

@Composable
private fun TurnView(t: CodeTurn, labels: ChatMarkdownLabels, active: Boolean, activity: CodeActivity?) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.sm), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        t.user?.takeIf { it.isNotBlank() }?.let { text ->
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                t.attachments.forEach { a -> Text(a.name, style = BrainType.mono, color = c.t3) }
                Text(
                    text, style = BrainType.body, color = c.t1,
                    modifier = Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(20.dp)).background(c.s2).padding(horizontal = 14.dp, vertical = 10.dp),
                )
            }
        }
        t.steps.forEach { StepRow(it, labels) }
        if (t.text.isNotBlank()) ChatMarkdown(t.text, labels)
        else if (active && t.steps.none { it.kind == ChatStep.TEXT }) Text(
            activity?.let { stringResource(Res.string.codeui_working) } ?: stringResource(Res.string.codeui_working), style = BrainType.bodySmall, color = c.t3,
        )
        OutcomeLine(t)
    }
}

@Composable
private fun OutcomeLine(t: CodeTurn) {
    val c = BrainTheme.colors
    val o = t.outcome ?: return
    val text = when (o) {
        "ok", "continued", "paused" -> return
        "aborted" -> stringResource(Res.string.codeui_outcome_aborted)
        "timeout" -> stringResource(Res.string.codeui_outcome_timeout)
        "stall" -> stringResource(Res.string.codeui_outcome_stall)
        "loop" -> stringResource(Res.string.codeui_outcome_loop)
        "budget" -> stringResource(Res.string.codeui_outcome_budget)
        "interrupted" -> stringResource(Res.string.codeui_outcome_interrupted)
        else -> stringResource(Res.string.codeui_outcome_error)
    }
    Text(listOfNotNull(text, t.error?.takeIf { it.isNotBlank() }).joinToString(" "), style = BrainType.bodySmall, color = c.rose)
}

/** One step of the agent: a tool call, a thought, an interim answer, a plan task. A step the phone does not know is not shown. */
@Composable
private fun StepRow(s: ChatStep, labels: ChatMarkdownLabels) {
    val c = BrainTheme.colors
    when (s.kind) {
        ChatStep.TOOL -> {
            val tint = when (s.status) { "error" -> c.rose; "running" -> c.aqua; else -> c.t3 }
            Row(
                Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp)).background(c.s1).border(BorderStroke(1.dp, c.line), RoundedCornerShape(10.dp)).padding(horizontal = 10.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(Modifier.padding(top = 1.dp).clip(RoundedCornerShape(50)).background(tint).padding(3.dp))
                Text(s.name.orEmpty(), style = BrainType.mono, color = c.t1, maxLines = 1)
                s.args?.takeIf { it.isNotBlank() }?.let { Text(it, style = BrainType.mono, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f)) }
            }
        }
        ChatStep.REASONING -> s.text?.takeIf { it.isNotBlank() }?.let {
            Text(stringResource(Res.string.codeui_thinking) + ": " + it, style = BrainType.bodySmall.copy(fontStyle = FontStyle.Italic), color = c.t3, maxLines = 3, overflow = TextOverflow.Ellipsis)
        }
        ChatStep.TEXT -> s.text?.takeIf { it.isNotBlank() }?.let { ChatMarkdown(it, labels) }
        ChatStep.TASK -> s.text?.takeIf { it.isNotBlank() }?.let { Text("${if (s.status == "ok" || s.status == "done") "✓" else "▸"} $it", style = BrainType.bodySmall, color = c.t2) }
        ChatStep.AUTO_APPROVED -> Text(stringResource(Res.string.codeui_step_auto) + (s.name?.let { ": $it" } ?: ""), style = BrainType.meta, color = c.t3)
        ChatStep.COMPACTION -> Text(stringResource(Res.string.codeui_step_compaction), style = BrainType.meta, color = c.t3)
        ChatStep.LOOP -> Text(stringResource(Res.string.codeui_step_loop, s.tool.orEmpty(), s.count ?: 0), style = BrainType.meta, color = c.amber)
        ChatStep.SHARED_FILE -> Text(stringResource(Res.string.codeui_step_file, s.name.orEmpty()), style = BrainType.meta, color = c.t2)
        else -> Unit
    }
}

/** Under the last turn: the approvals the session waits for, the files it changed, and how it ended. */
@Composable
private fun SessionTail(controller: CodeController, v: OpenCode) {
    val c = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.gutter, vertical = Space.xs), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (v.hasPlan) PlanCard(controller, v)
        v.pendingKeys.forEach { key -> ApprovalCard(controller, v, key) }
        val files = v.live.files.values
        if (files.isNotEmpty()) Text(
            stringResource(Res.string.codeui_files_summary, files.size, files.sumOf { it.added ?: 0 }, files.sumOf { it.removed ?: 0 }),
            style = BrainType.meta, color = c.t3,
        )
        v.live.finished?.let { f ->
            Text(
                f.branch?.let { stringResource(Res.string.codeui_finished_branch, it) } ?: stringResource(Res.string.codeui_finished),
                style = BrainType.bodySmall, color = c.t2,
            )
        }
    }
}

/** Activity | Changes | Files. */
@Composable
private fun CodeTabs(controller: CodeController, v: OpenCode) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        CodeTab.entries.forEach { t ->
            val label = stringResource(when (t) {
                CodeTab.ACTIVITY -> Res.string.codeui_tab_activity
                CodeTab.CHANGES -> Res.string.codeui_tab_changes
                CodeTab.FILES -> Res.string.codeui_tab_files
            })
            io.github.enricof64.eri.chatui.composer.Chip(label, selected = v.tab == t, onClick = { controller.selectTab(t) }, description = label)
        }
    }
}
