// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.TaskAlt
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.NowLine
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * SPEC §153.2: what ERI is doing right now, under the steps pill of a running
 * turn — the step in words («Cerco nei documenti… · offerta luce»), the time
 * since the turn started (ticking once a second: proof it is alive). One line,
 * so it fits the Fold's cover screen.
 */
@Composable
fun NowLineView(steps: List<ChatStep>, status: String?, statusFresh: Boolean, startedAt: Long) {
    val v = StepTimeline.nowLine(steps, status, statusFresh, writing = false)
    val label = when (v.kind) {
        NowLine.Kind.STATUS -> v.text
        NowLine.Kind.TOOL -> nowToolLabel(v.tool)
        NowLine.Kind.THINK -> stringResource(Res.string.now_think)
        NowLine.Kind.WRITE, NowLine.Kind.WAIT -> stringResource(Res.string.now_wait)
    }
    val since = remember(startedAt) { if (startedAt > 0) startedAt else kotlin.time.Clock.System.now().toEpochMilliseconds() }
    var now by remember { mutableLongStateOf(kotlin.time.Clock.System.now().toEpochMilliseconds()) }
    LaunchedEffect(since) {
        while (true) {
            now = kotlin.time.Clock.System.now().toEpochMilliseconds()
            delay(1_000)
        }
    }
    val c = BrainTheme.colors
    val pulse = rememberInfiniteTransition(label = "now")
    val a by pulse.animateFloat(0.3f, 1f, infiniteRepeatable(tween(700), RepeatMode.Reverse), label = "now-dot")
    Row(
        Modifier.fillMaxWidth().padding(vertical = 2.dp).semantics { liveRegion = LiveRegionMode.Polite },
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        Box(Modifier.size(7.dp).alpha(a).clip(CircleShape).background(c.t2))
        Text(label, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13), color = c.t2, maxLines = 1,
            overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f, fill = v.detail.isEmpty()))
        if (v.detail.isNotEmpty()) {
            Text(v.detail, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s12), color = c.t3, maxLines = 1,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        }
        Text(StepTimeline.fmtElapsed(now - since), style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1)
    }
}

/** The tool in words, as the web says it (`tab.chat.now.tool.<name>`); «Uso <tool>…» otherwise. */
@Composable
fun nowToolLabel(name: String): String = when (name) {
    "ask_brain" -> stringResource(Res.string.now_tool_ask_brain)
    "elenca_documenti" -> stringResource(Res.string.now_tool_elenca_documenti)
    "conta_documenti" -> stringResource(Res.string.now_tool_conta_documenti)
    "estrai_da_documenti" -> stringResource(Res.string.now_tool_estrai_da_documenti)
    "background_task_status" -> stringResource(Res.string.now_tool_background_task_status)
    "delegate_task" -> stringResource(Res.string.now_tool_delegate_task)
    "web_search" -> stringResource(Res.string.now_tool_web_search)
    "read_url" -> stringResource(Res.string.now_tool_read_url)
    "project_files" -> stringResource(Res.string.now_tool_project_files)
    "weather" -> stringResource(Res.string.now_tool_weather)
    "calendar_list" -> stringResource(Res.string.now_tool_calendar_list)
    "task_list" -> stringResource(Res.string.now_tool_task_list)
    "contact_info" -> stringResource(Res.string.now_tool_contact_info)
    "home_state" -> stringResource(Res.string.now_tool_home_state)
    "home_control" -> stringResource(Res.string.now_tool_home_control)
    "remember" -> stringResource(Res.string.now_tool_remember)
    "artifact" -> stringResource(Res.string.now_tool_artifact)
    "deep_research" -> stringResource(Res.string.now_tool_deep_research)
    "code_task" -> stringResource(Res.string.now_tool_code_task)
    "consult_agent" -> stringResource(Res.string.now_tool_consult_agent)
    "convert_file" -> stringResource(Res.string.now_tool_convert_file)
    "percorso" -> stringResource(Res.string.now_tool_percorso)
    "isocrona" -> stringResource(Res.string.now_tool_isocrona)
    "github_repo" -> stringResource(Res.string.now_tool_github_repo)
    "mail_search" -> stringResource(Res.string.now_tool_mail_search)
    "mail_read" -> stringResource(Res.string.now_tool_mail_read)
    "cerca_wiki" -> stringResource(Res.string.now_tool_cerca_wiki)
    "leggi_wiki" -> stringResource(Res.string.now_tool_leggi_wiki)
    "piano_lavoro" -> stringResource(Res.string.now_tool_piano_lavoro)
    else -> stringResource(Res.string.now_tool_generic, toolLabel(name))
}

/**
 * SPEC §153.1: «[Lavoro in background finito]», the entry the server writes
 * before ERI finishes answering with a job's result: a compact system chip in
 * the middle, not the person's bubble.
 */
@Composable
fun BackgroundResultChip(m: UiMessage) {
    val c = BrainTheme.colors
    val title = m.eventTitle
    val label = if (title != null) stringResource(Res.string.bg_done_title, title) else stringResource(Res.string.bg_done_label)
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.Center) {
        Row(
            Modifier.clip(CircleShape).border(1.dp, c.line2, CircleShape).padding(horizontal = 12.dp, vertical = 5.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(Icons.Rounded.TaskAlt, null, Modifier.size(15.dp), tint = c.t3)
            Spacer(Modifier.width(6.dp))
            Text(label, style = BrainType.label, color = c.t2, maxLines = 1, overflow = TextOverflow.Ellipsis)
        }
    }
}
