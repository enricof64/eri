// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.Text
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.ConsultCardModel
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.shared.history.ChatStep
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * The card of one `consult_agent` step: the specialist's avatar and name, a status line, a short live list of
 * its tool calls and the elapsed time. One line when collapsed (the default); «Open» shows the specialist's
 * reasoning and every call in a read-only panel, also after it finished. Everything comes from the turn's
 * steps (live or stored with the message): nothing of its own is persisted.
 */
@Composable
fun ConsultCard(step: ChatStep, key: String) {
    val c = BrainTheme.colors
    var now by remember { mutableLongStateOf(kotlin.time.Clock.System.now().toEpochMilliseconds()) }
    val running = step.status == "running"
    LaunchedEffect(running) {
        while (running) {
            delay(1000)
            now = kotlin.time.Clock.System.now().toEpochMilliseconds()
        }
    }
    val model = ConsultCardModel.of(step, now)
    var open by remember(key) { mutableStateOf(false) }
    var panel by remember { mutableStateOf(false) }
    val state = stringResource(if (open) Res.string.steps_collapse else Res.string.steps_expand)
    val tint = when (model.state) { ConsultCardModel.State.FAILED -> c.rose; else -> c.t2 }
    val title = stringResource(if (running) Res.string.steps_consulting else Res.string.steps_consulted, model.agent)
    val status = when (model.state) {
        ConsultCardModel.State.RUNNING -> model.current.ifEmpty {
            stringResource(if (model.resumed) Res.string.consult_card_continued else Res.string.consult_card_working)
        }
        ConsultCardModel.State.WAITING -> stringResource(Res.string.consult_card_waiting)
        ConsultCardModel.State.DONE -> stringResource(Res.string.consult_card_done)
        ConsultCardModel.State.FAILED -> stringResource(Res.string.consult_card_failed)
    }
    Column(
        Modifier.fillMaxWidth().padding(vertical = 4.dp).clip(MaterialTheme.shapes.medium)
            .background(c.s1).border(1.dp, c.line2, MaterialTheme.shapes.medium),
    ) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.semantics { stateDescription = state }
                .padding(horizontal = 10.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Avatar(model.agent)
            Spacer(Modifier.width(10.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = BrainType.bodySmall.copy(fontSize = 13.sp, fontWeight = FontWeight.Medium), color = tint,
                    maxLines = 1, overflow = TextOverflow.Ellipsis)
                Text(status, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    fontStyle = if (running) FontStyle.Italic else FontStyle.Normal)
                if (model.question.isNotEmpty()) {
                    Text(model.question, style = BrainType.bodySmall.copy(fontSize = 12.sp), color = c.t1, maxLines = 3, overflow = TextOverflow.Ellipsis)
                }
            }
            if (running) {
                CircularProgressIndicator(Modifier.size(12.dp), strokeWidth = 1.5.dp, color = c.t3)
                Spacer(Modifier.width(6.dp))
            }
            val ms = StepTimeline.duration(model.elapsedMs)
            if (ms.isNotEmpty()) Text(ms, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3)
            if (model.canOpen) {
                Spacer(Modifier.width(8.dp))
                Text(stringResource(Res.string.consult_card_open), style = BrainType.bodySmall.copy(fontSize = 12.sp, fontWeight = FontWeight.Medium),
                    color = c.t1, modifier = Modifier.clip(MaterialTheme.shapes.small).clickable(role = Role.Button) { panel = true }
                        .padding(horizontal = 6.dp, vertical = 4.dp))
            }
            Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
        }
        if (open && model.calls.isNotEmpty()) {
            Column(Modifier.padding(start = 42.dp, end = 10.dp, bottom = 8.dp)) {
                model.recent().forEach { ConsultCallLine(it) }
            }
        }
    }
    if (panel) ConsultPanel(model) { panel = false }
}

@Composable
private fun Avatar(name: String) {
    val c = BrainTheme.colors
    Box(Modifier.size(26.dp).clip(CircleShape).background(c.s3), contentAlignment = Alignment.Center) {
        Text(name.trim().removePrefix("ERI ").trim().take(1).uppercase().ifEmpty { "?" },
            style = BrainType.bodySmall.copy(fontSize = 12.sp, fontWeight = FontWeight.SemiBold), color = c.t1)
    }
}

/** One of the specialist's calls: «name args · state · duration». [full] shows the whole line (panel). */
@Composable
internal fun ConsultCallLine(s: ChatStep, full: Boolean = false) {
    val c = BrainTheme.colors
    val parts = listOfNotNull(
        listOfNotNull(toolLabel(s.name.orEmpty()), s.args?.takeIf { it.isNotBlank() }).joinToString(" "),
        when (s.status) {
            "running" -> stringResource(Res.string.steps_running)
            "error" -> stringResource(Res.string.steps_failed)
            else -> stringResource(Res.string.steps_ok)
        },
        StepTimeline.duration(s.ms).ifEmpty { null },
        s.error,
    )
    Text(parts.joinToString(" · "), style = BrainType.mono.copy(fontWeight = FontWeight.Normal, fontSize = 11.5.sp, lineHeight = 16.sp),
        color = if (s.status == "error") c.rose else c.t3, maxLines = if (full) Int.MAX_VALUE else 2,
        overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(vertical = 1.dp))
}

/** Read-only: the specialist's reasoning, then every one of its tool calls. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ConsultPanel(model: ConsultCardModel, onDismiss: () -> Unit) {
    val c = BrainTheme.colors
    val sheet = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    ModalBottomSheet(onDismissRequest = onDismiss, sheetState = sheet, containerColor = c.bg) {
        Column(Modifier.fillMaxWidth().heightIn(max = 640.dp).verticalScroll(rememberScrollState()).navigationBarsPadding()
            .padding(horizontal = 16.dp, vertical = 8.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Avatar(model.agent)
                Spacer(Modifier.width(10.dp))
                Text(model.agent, style = BrainType.bodySmall.copy(fontSize = 15.sp, fontWeight = FontWeight.SemiBold), color = c.t1,
                    modifier = Modifier.weight(1f))
                val ms = StepTimeline.duration(model.elapsedMs)
                if (ms.isNotEmpty()) Text(ms, style = BrainType.mono.copy(fontSize = 11.sp), color = c.t3)
            }
            Text(stringResource(Res.string.consult_panel_thinking), style = BrainType.overline, color = c.t3)
            SelectionContainer {
                Text(model.think.ifEmpty { stringResource(Res.string.consult_panel_no_thought) },
                    style = BrainType.mono.copy(fontWeight = FontWeight.Normal, fontSize = 12.sp, lineHeight = 17.sp),
                    color = if (model.think.isEmpty()) c.t3 else c.t2)
            }
            if (model.calls.isNotEmpty()) {
                Text(stringResource(Res.string.consult_panel_calls), style = BrainType.overline, color = c.t3)
                Column { model.calls.forEach { ConsultCallLine(it, full = true) } }
            }
        }
    }
}
