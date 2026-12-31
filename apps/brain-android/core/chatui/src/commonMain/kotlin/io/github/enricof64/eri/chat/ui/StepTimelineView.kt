// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.sp
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.Check
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Tune
import androidx.compose.material.icons.rounded.Memory
import androidx.compose.material.icons.rounded.Public
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.WarningAmber
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import org.jetbrains.compose.resources.pluralStringResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.ui.components.BrainStepsPill
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.material.icons.automirrored.rounded.HelpOutline
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material.icons.rounded.Schedule
import androidx.compose.material.icons.rounded.Build
import org.jetbrains.compose.resources.pluralStringResource
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * Condensed step timeline (SPEC §23): collapsed rows, one tap expands. Used as
 * is by ERI Code; the chat wraps it in [StepsPill]. Reasoning steps are the
 * «Ragionamento» block (SPEC §37.2); [reasoning] false = the user hid it (SPEC §37.3).
 */
@Composable
fun StepTimelineView(steps: List<ChatStep>, reasoning: Boolean = true) {
    val rows = StepTimeline.rows(steps, reasoning)
    if (rows.isEmpty()) return
    val label = stringResource(Res.string.steps_label)
    Column(
        Modifier.fillMaxWidth().padding(bottom = 6.dp).semantics { contentDescription = label },
        verticalArrangement = Arrangement.spacedBy(2.dp),
    ) {
        rows.forEach { r -> key(r.key) { StepRow(r) } }
    }
}

/**
 * The «N passaggi · 24 s» pill above an ERI answer (redesign v1): closed by
 * default, it opens into the timeline with a 1 px left border (each step: icon,
 * label, duration; the ask-user step amber). While a step runs the pill says
 * so and spins.
 */
@Composable
fun StepsPill(steps: List<ChatStep>, stateKey: String, reasoning: Boolean = true, modifier: Modifier = Modifier,
              /** SPEC §153.2: the turn's own length (`timings.total`): «N passaggi · 2m 10s». */
              totalMs: Double? = null) {
    val rows = StepTimeline.rows(steps, reasoning)
    if (rows.isEmpty()) return
    val sum = StepTimeline.summary(steps, reasoning)
    var open by rememberSaveable(stateKey) { mutableStateOf(false) }
    val n = sum.count.coerceAtLeast(1)
    val count = pluralStringResource(Res.plurals.steps_pill_count, n, n)
    val total = StepTimeline.fmtTurn(totalMs)
    val label = when {
        // SPEC §153.2: while it runs, the live line under the pill says what and for how long
        sum.running -> pluralStringResource(Res.plurals.steps_so_far, n, n)
        total.isNotEmpty() -> "$count · $total"
        sum.duration.isNotEmpty() -> count + " · " + sum.duration
        else -> count
    }
    val c = BrainTheme.colors
    BrainStepsPill(
        label = label, expanded = open, onToggle = { open = !open },
        modifier = modifier.semantics { contentDescription = label },
        leading = if (sum.running) { { CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 1.5.dp, color = c.t2) } } else null,
    ) {
        rows.forEach { r -> key(r.key) { StepRow(r) } }
    }
}

/**
 * The chat's turn above its final answer (SPEC §312.5): the reasoning of the whole turn behind ONE collapsed toggle, the tool calls
 * behind ONE «N passaggi» pill (live while a step runs, parallel calls grouped «(16)»), then the interim text as normal markdown, in
 * order. ERI Code keeps [StepTimelineView] (its expanded transcript).
 */
@Composable
fun TurnTimelineBlock(
    steps: List<ChatStep>, stateKey: String, showThinking: Boolean, totalMs: Double?,
    labels: io.github.enricof64.eri.ui.components.ChatMarkdownLabels, modifier: Modifier = Modifier,
    /** SPEC §312.5b: the `animations` preference of the progress lists. */
    animations: String? = null,
) {
    val timeline = androidx.compose.runtime.remember(steps, showThinking) { io.github.enricof64.eri.chat.conversation.TurnTimeline.of(steps, totalMs, showThinking) }
    val work = androidx.compose.runtime.remember(steps) { steps.filter { it.kind != ChatStep.TEXT && it.kind != ChatStep.REASONING } }
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        timeline.thinking?.let { th -> ReasoningBlock(TimelineRow.Reasoning("$stateKey:thinking", th.ms, th.text, th.running)) }
        if (work.any { it.kind != ChatStep.COMPACTION && it.kind != ChatStep.SHARED_FILE && it.kind != ChatStep.CODE_TASK })
            StepsPill(work, stateKey, reasoning = false, totalMs = totalMs)
        // SPEC §312.5b: a tool's live progress list, kept visible (never folded)
        val progressStrings = androidx.compose.runtime.remember { io.github.enricof64.eri.chatui.approval.ProgressStrings.forLanguage(deviceLanguage()) }
        androidx.compose.runtime.CompositionLocalProvider(io.github.enricof64.eri.chatui.approval.LocalChatAnimations provides animations) {
            timeline.progress.forEach { p -> key(p.key) { io.github.enricof64.eri.chatui.approval.ProgressDisplayCard(p.display, "$stateKey:${p.key}", progressStrings) } }
        }
        timeline.texts.forEach { t -> key(t.key) { io.github.enricof64.eri.ui.components.ChatMarkdown(t.text, labels) } }
    }
}

/** One row of the timeline: icon (16, t2), label (13), duration (Mono, t3). */
@Composable
private fun StepLine(
    icon: ImageVector,
    text: String,
    duration: String = "",
    tint: Color = BrainTheme.colors.t2,
    italic: Boolean = false,
    trailing: (@Composable () -> Unit)? = null,
) {
    val c = BrainTheme.colors
    Row(Modifier.heightIn(min = 30.dp).padding(vertical = 4.dp), verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, Modifier.size(16.dp), tint = tint)
        Spacer(Modifier.width(10.dp))
        Text(text, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13, lineHeight = 17.sp), color = tint,
            fontStyle = if (italic) FontStyle.Italic else FontStyle.Normal, modifier = Modifier.weight(1f, fill = false))
        trailing?.invoke()
        if (duration.isNotEmpty()) {
            Spacer(Modifier.width(10.dp))
            Text(duration, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
        }
    }
}

@Composable
private fun StepRow(r: TimelineRow) {
    val c = BrainTheme.colors
    when (r) {
        is TimelineRow.Text -> Text(r.text, style = BrainType.bodySmall, color = c.t1, modifier = Modifier.padding(vertical = 4.dp))
        is TimelineRow.Loop -> StepLine(Icons.Rounded.WarningAmber, stringResource(Res.string.steps_loop, toolLabel(r.tool), r.count), tint = c.amber)
        is TimelineRow.Reasoning -> ReasoningBlock(r)
        is TimelineRow.Task -> {
            val tint = when (r.status) { "error" -> c.rose; else -> c.t2 }
            val icon = when (r.status) { "ok" -> Icons.Rounded.Check; "error" -> Icons.Rounded.Close; else -> Icons.Rounded.Schedule }
            val detail = r.error?.takeIf { r.status == "error" }
            StepLine(icon, listOf(r.id, r.text).filter { it.isNotBlank() }.joinToString(" · ") + (detail?.let { " — $it" } ?: ""),
                StepTimeline.duration(r.ms), tint, italic = r.status == "running")
        }
        is TimelineRow.AutoApproved -> if (r.readonly) {
            StepLine(Icons.Rounded.Check, stringResource(Res.string.steps_auto_readonly, r.args.ifEmpty { toolLabel(r.tool) }), tint = c.t2)
        } else {
            val detail = listOf(r.reason, r.args).filter { it.isNotBlank() }.joinToString(" · ").ifEmpty { toolLabel(r.tool) }
            StepLine(Icons.Rounded.Bolt, stringResource(Res.string.steps_auto_approved, detail), tint = c.amber)
        }
        is TimelineRow.Compaction -> CompactionDivider(r)
        // SPEC §138: internet for the session after a private read
        is TimelineRow.NetAccess -> StepLine(Icons.Rounded.Public,
            stringResource(if (r.on) Res.string.steps_net_on else Res.string.steps_net_off), tint = if (r.on) c.amber else c.t2)
        is TimelineRow.PermissionMode -> StepLine(Icons.Rounded.Tune,
            // SPEC §25, ticket #42: the step's `mode` now carries the unified code mode value
            stringResource(Res.string.steps_permission_mode, codeModeLabel(r.mode)), tint = c.t2)
        // SPEC §125: «Modello: Qwen 3.8 27B · Alto», the same family as the mode note
        is TimelineRow.ModelChange -> StepLine(Icons.Rounded.Memory, stringResource(Res.string.steps_model_change,
            listOfNotNull(r.text.ifBlank { null }, r.reasoning?.let { effortName(it) }).joinToString(" · ")), tint = c.t2)
        is TimelineRow.Tool -> {
            val asks = r.name == StepTimeline.ASK_USER
            val name = toolLabel(r.name)
            // SPEC §117: «Chiedo a Finance…» / «Ha chiesto a Finance»
            val asked = r.calls.mapNotNull { it.agent?.takeIf { a -> a.isNotBlank() } }.distinct().joinToString(", ")
            val title = when {
                asks -> stringResource(Res.string.steps_asked_you)
                asked.isNotEmpty() -> stringResource(if (r.running) Res.string.steps_consulting else Res.string.steps_consulted, asked)
                r.count > 1 -> stringResource(Res.string.steps_used_n, name, r.count)
                else -> stringResource(Res.string.steps_used, name)
            }
            val ms = r.calls.sumOf { it.ms ?: 0.0 }
            val tint = when { r.error -> c.rose; asks -> c.amber; else -> c.t2 }
            if (asked.isNotEmpty()) {
                // the consult card: one per consulted agent, collapsed to one line (panel behind «Open»)
                if (r.calls.size > 1) ConsultGroupHeader(r.calls)
                r.calls.forEachIndexed { i, call -> ConsultCard(call, "${r.key}-$i") }
                return
            }
            Expandable(r.key, title, tint, icon = if (asks) Icons.AutoMirrored.Rounded.HelpOutline else Icons.Rounded.Build,
                duration = StepTimeline.duration(ms), expandable = !asks, italic = r.running) {
                r.calls.forEach { call -> CallLine(call) }
            }
        }
    }
}

/**
 * «Ragionamento» (SPEC §37.2): collapsed by default. While running «Sta
 * ragionando…» with the latest line of the thought; when done «Ha ragionato
 * per N s ›». Expanded, the whole text in a light monospace, streaming live.
 */
@Composable
private fun ReasoningBlock(r: TimelineRow.Reasoning) {
    var open by rememberSaveable(r.key) { mutableStateOf(false) }
    val c = BrainTheme.colors
    val hasText = r.text.isNotBlank()
    val title = if (r.running) stringResource(Res.string.steps_thinking)
        else stringResource(Res.string.steps_thought, StepTimeline.seconds(r.ms))
    val state = stringResource(if (open) Res.string.steps_collapse else Res.string.steps_expand)
    val thought = BrainType.mono.copy(fontWeight = FontWeight.Normal, fontSize = BrainFontSize.s12, lineHeight = 17.sp)
    Column(Modifier.fillMaxWidth()) {
        Box(
            Modifier.clip(MaterialTheme.shapes.small)
                .then(if (hasText) Modifier.clickable(role = Role.Button) { open = !open } else Modifier)
                .semantics { if (hasText) stateDescription = state },
        ) {
            StepLine(Icons.Rounded.Psychology, title, if (r.running) "" else StepTimeline.duration(r.ms), c.t2, italic = r.running,
                trailing = if (hasText) { { Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3) } } else null)
        }
        if (open && hasText) {
            Row(Modifier.height(IntrinsicSize.Min).padding(start = 26.dp, top = 2.dp, bottom = 6.dp)) {
                SelectionContainer {
                    Text(r.text.trim(), style = thought, color = c.t2)
                }
            }
        } else if (r.running) {
            val line = StepTimeline.lastLine(r.text)
            if (line.isNotEmpty()) {
                Text(line, style = thought, color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.padding(start = 26.dp, bottom = 4.dp))
            }
        }
    }
}

/** The agent condensed its context: a thin divider with what happened. */
@Composable
private fun CompactionDivider(r: TimelineRow.Compaction) {
    val muted = BrainTheme.colors.t3
    val text = when (r.status) {
        "running" -> stringResource(Res.string.steps_compaction_running)
        "error" -> stringResource(Res.string.steps_compaction_failed, when (r.errorCode) {
            "compact.already" -> stringResource(Res.string.compact_err_already)
            "compact.empty" -> stringResource(Res.string.compact_err_empty)
            "compact.aborted" -> stringResource(Res.string.compact_err_aborted)
            else -> r.error?.takeIf { it.isNotBlank() } ?: r.errorCode.orEmpty()
        })
        else -> r.before?.let { b -> r.after?.let { a -> stringResource(Res.string.steps_compaction_ok,
            io.github.enricof64.eri.ui.components.ContextRingMath.tokens(b), io.github.enricof64.eri.ui.components.ContextRingMath.tokens(a)) } }
            ?: stringResource(Res.string.steps_compaction_ok_plain)
    }
    val color = if (r.status == "error") BrainTheme.colors.rose else muted
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.fillMaxWidth().heightIn(min = 32.dp).padding(vertical = 6.dp)) {
        androidx.compose.material3.HorizontalDivider(Modifier.weight(1f), color = BrainTheme.colors.line2)
        if (r.status == "running") {
            Spacer(Modifier.width(8.dp))
            CircularProgressIndicator(Modifier.size(12.dp), strokeWidth = 1.5.dp, color = muted)
        }
        Text(text, style = BrainType.overline, color = color,
            fontStyle = if (r.status == "running") FontStyle.Italic else FontStyle.Normal,
            modifier = Modifier.padding(horizontal = 8.dp))
        androidx.compose.material3.HorizontalDivider(Modifier.weight(1f), color = BrainTheme.colors.line2)
    }
}

@Composable
private fun CallLine(c: ChatStep) {
    val parts = listOfNotNull(
        c.args?.takeIf { it.isNotBlank() },
        when (c.status) {
            "running" -> stringResource(Res.string.steps_running)
            "error" -> stringResource(Res.string.steps_failed)
            else -> stringResource(Res.string.steps_ok)
        },
        c.results?.let { pluralStringResource(Res.plurals.tool_results, it, it) },
        StepTimeline.duration(c.ms).ifEmpty { null },
        c.error,
    )
    Text(parts.joinToString(" · "), style = BrainType.mono.copy(fontWeight = FontWeight.Normal, fontSize = BrainFontSize.s11_5, lineHeight = 16.sp),
        color = if (c.status == "error") BrainTheme.colors.rose else BrainTheme.colors.t3,
        modifier = Modifier.padding(vertical = 1.dp))
    if (c.sub.isNotEmpty()) {
        // SPEC §117: the consulted agent's own calls, nested under the consult
        Column(Modifier.padding(start = 12.dp)) {
            c.sub.forEach { s ->
                val label = listOfNotNull(toolLabel(s.name.orEmpty()), s.args?.takeIf { it.isNotBlank() }).joinToString(" ")
                CallLine(s.copy(args = label))
            }
        }
    }
}

@Composable
private fun Expandable(
    stateKey: String,
    title: String,
    color: Color,
    icon: ImageVector,
    duration: String = "",
    expandable: Boolean = true,
    italic: Boolean = false,
    body: @Composable () -> Unit,
) {
    var open by rememberSaveable(stateKey) { mutableStateOf(false) }
    val state = stringResource(if (open) Res.string.steps_collapse else Res.string.steps_expand)
    Column {
        Box(
            Modifier.clip(MaterialTheme.shapes.small)
                .then(if (expandable) Modifier.clickable(role = Role.Button) { open = !open } else Modifier)
                .semantics { if (expandable) stateDescription = state },
        ) {
            StepLine(icon, title, duration, color, italic,
                trailing = if (expandable) { { Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = BrainTheme.colors.t3) } } else null)
        }
        if (open && expandable) {
            Column(Modifier.padding(start = 26.dp, bottom = 4.dp)) { body() }
        }
    }
}

/** Friendly tool name: a translation when there is one, else `update_task` → "update task". */
@Composable
fun toolLabel(name: String): String = when (name) {
    "ask_brain" -> stringResource(Res.string.step_tool_ask_brain)
    "web_search" -> stringResource(Res.string.step_tool_web_search)
    "read_url" -> stringResource(Res.string.step_tool_read_url)
    "weather" -> stringResource(Res.string.step_tool_weather)
    "home_state" -> stringResource(Res.string.step_tool_home_state)
    "home_control" -> stringResource(Res.string.step_tool_home_control)
    "calendar_list" -> stringResource(Res.string.step_tool_calendar_list)
    "task_list" -> stringResource(Res.string.step_tool_task_list)
    "task_add" -> stringResource(Res.string.step_tool_task_add)
    "update_task" -> stringResource(Res.string.step_tool_update_task)
    "contact_info" -> stringResource(Res.string.step_tool_contact_info)
    "remember" -> stringResource(Res.string.step_tool_remember)
    "camera_look" -> stringResource(Res.string.step_tool_camera_look)
    "project_files" -> stringResource(Res.string.step_tool_project_files)
    "piano_lavoro" -> stringResource(Res.string.step_tool_piano_lavoro)
    "consult_agent" -> stringResource(Res.string.step_tool_consult_agent)
    else -> StepTimeline.pretty(name)
}
