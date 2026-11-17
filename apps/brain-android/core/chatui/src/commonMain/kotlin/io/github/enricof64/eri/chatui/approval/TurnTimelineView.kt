package io.github.enricof64.eri.chatui.approval

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Build
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Psychology
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.ThinkingBlock
import io.github.enricof64.eri.chat.conversation.TimelineRow
import io.github.enricof64.eri.chat.conversation.TurnTimeline
import io.github.enricof64.eri.chat.conversation.WorkBlock
import io.github.enricof64.eri.ui.components.ChatMarkdown
import io.github.enricof64.eri.ui.components.ChatMarkdownLabels
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay

/**
 * The turn above its final answer (SPEC §312.5), in the order a person reads it: ONE «Thinking» toggle (collapsed), ONE compact
 * «N steps» row (live: the current step, its detail and the elapsed time; calm, never an empty header), the tools' progress
 * lists ([progress]), then the interim text as normal markdown, in order. Same layout live and from the history.
 */
@Composable
fun TurnTimelineView(
    timeline: TurnTimeline,
    strings: TimelineStrings,
    labels: ChatMarkdownLabels,
    stateKey: String,
    live: Boolean,
    totalMs: Double?,
    /** When the running turn started (this device's clock, ms); 0 = unknown (counted from when it appeared). */
    turnStartedAt: Long = 0,
    modifier: Modifier = Modifier,
    progressStrings: ProgressStrings = ProgressStrings.english(),
) {
    if (timeline == TurnTimeline.EMPTY) return
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(6.dp)) {
        timeline.thinking?.let { ThinkingToggle(it, strings, stateKey) }
        timeline.work?.takeIf { it.count > 0 }?.let { WorkRow(it, strings, stateKey, live, totalMs, turnStartedAt) }
        timeline.progress.forEach { p -> androidx.compose.runtime.key(p.key) { ProgressDisplayCard(p.display, "$stateKey:${p.key}", progressStrings) } }
        timeline.texts.forEach { t -> androidx.compose.runtime.key(t.key) { ChatMarkdown(t.text, labels) } }
    }
}

@Composable
private fun ThinkingToggle(th: ThinkingBlock, strings: TimelineStrings, stateKey: String) {
    val c = BrainTheme.colors
    var open by remember(stateKey) { mutableStateOf(false) }
    val label = if (th.running) strings.thinkRunning else strings.thinkDone(StepTimeline.seconds(th.ms))
    val hasText = th.text.isNotEmpty()
    val state = if (open) strings.collapse else strings.expand
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().then(if (hasText) Modifier.clickable(role = Role.Button) { open = !open } else Modifier)
                .padding(vertical = 4.dp).semantics { if (hasText) stateDescription = state; contentDescription = label },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Icon(Icons.Rounded.Psychology, null, Modifier.size(16.dp), tint = c.t2)
            Text(label, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f, fill = false))
            if (hasText) Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
        }
        if (open && hasText) Text(th.text, style = BrainType.mono, color = c.t2, modifier = Modifier.padding(start = 24.dp, bottom = 4.dp))
    }
}

@Composable
private fun WorkRow(w: WorkBlock, strings: TimelineStrings, stateKey: String, live: Boolean, totalMs: Double?, turnStartedAt: Long) {
    val c = BrainTheme.colors
    var open by remember(stateKey) { mutableStateOf(false) }
    val running = live && w.running
    var seen by remember { mutableLongStateOf(0L) }
    var now by remember { mutableLongStateOf(0L) }
    LaunchedEffect(running) {
        if (!running) return@LaunchedEffect
        if (seen == 0L) seen = nowMs()
        while (true) { now = nowMs(); delay(1_000) }
    }
    val head = if (running) strings.stepsSoFar(w.count) else listOf(strings.steps(w.count), StepTimeline.fmtTurn(totalMs ?: w.ms).ifEmpty { null }).filterNotNull().joinToString(" · ")
    val state = if (open) strings.collapse else strings.expand
    Column(Modifier.fillMaxWidth()) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.padding(vertical = 4.dp)
                .semantics { stateDescription = state; contentDescription = head },
            verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            if (running) CircularProgressIndicator(Modifier.size(14.dp), strokeWidth = 1.5.dp, color = c.t2)
            else Icon(Icons.Rounded.Build, null, Modifier.size(16.dp), tint = c.t2)
            Text(head, style = BrainType.bodySmall, color = c.t2, modifier = Modifier.weight(1f, fill = false))
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
        }
        // a long run shows a calm live line: the current step, its detail, the time
        if (running) w.current?.let { cur ->
            val elapsed = StepTimeline.fmtElapsed(((now.takeIf { it > 0 } ?: nowMs()) - (turnStartedAt.takeIf { it > 0 } ?: seen.takeIf { it > 0 } ?: nowMs())).coerceAtLeast(0))
            Text(listOf(StepTimeline.pretty(cur.tool), cur.detail.ifEmpty { null }, elapsed).filterNotNull().joinToString(" · "),
                style = BrainType.meta, color = c.t3, maxLines = 1, modifier = Modifier.padding(start = 22.dp, bottom = 2.dp))
        }
        if (open) Column(Modifier.padding(start = 22.dp, bottom = 4.dp), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            w.rows.forEachIndexed { i, r -> androidx.compose.runtime.key(r.key.ifEmpty { "w$i" }) { WorkLine(r, strings) } }
        }
    }
}

@Composable
private fun WorkLine(r: TimelineRow, strings: TimelineStrings) {
    val c = BrainTheme.colors
    val (text, tint) = when (r) {
        is TimelineRow.Tool -> {
            val name = StepTimeline.pretty(r.name)
            val asked = r.calls.mapNotNull { it.agent?.takeIf { a -> a.isNotBlank() } }.distinct().joinToString(", ")
            val t = when {
                asked.isNotEmpty() -> if (r.running) strings.consulting(asked) else strings.consulted(asked)
                r.count > 1 -> strings.usedN(name, r.count) // «Name (16)»
                else -> strings.used(name)
            }
            (if (r.error) "$t · ${strings.failed}" else t) to (if (r.error) c.rose else c.t2)
        }
        is TimelineRow.Loop -> strings.loop(StepTimeline.pretty(r.tool), r.count) to c.amber
        is TimelineRow.Task -> listOf(r.id, r.text).filter { it.isNotBlank() }.joinToString(" · ") to c.t2
        else -> return
    }
    Text(text, style = BrainType.meta, color = tint)
}

private fun nowMs(): Long = kotlin.time.Clock.System.now().toEpochMilliseconds()
