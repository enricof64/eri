// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.ChevronRight
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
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
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chat.conversation.BoardCardModel
import io.github.enricof64.eri.chat.conversation.StepTimeline
import io.github.enricof64.eri.shared.history.BoardSnapshot
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/** What the board card can do; each is null where the host cannot (an older session, a read-only view). */
class BoardActions(
    val onStopAll: ((boardId: String) -> Unit)? = null,
    val onStart: ((boardId: String) -> Unit)? = null,
    val onStopCard: ((boardId: String, cardId: String) -> Unit)? = null,
)

/**
 * The chat board (SPEC §915.7): the cards of a multi-question message as one block in the chat. Each card shows its number,
 * title, state (as text, never colour alone), who answers it, the elapsed time and a one-line result; «Stop all» and
 * «Stop» per card. Open while the board works, one line once it ended. Everything comes from the server's snapshot
 * (live events, or the task read when the chat was reopened): nothing of its own is persisted.
 */
@Composable
fun BoardCard(snap: BoardSnapshot, receivedAtMs: Long, pending: Set<String>, outcomes: Map<String, String>, actions: BoardActions, modifier: Modifier = Modifier) {
    val c = BrainTheme.colors
    var now by remember { mutableLongStateOf(kotlin.time.Clock.System.now().toEpochMilliseconds()) }
    val anyRunning = snap.cards.any { it.state == "doing" && !it.waiting }
    LaunchedEffect(anyRunning, snap.rev) {
        while (anyRunning) {
            delay(1000)
            now = kotlin.time.Clock.System.now().toEpochMilliseconds()
        }
    }
    val model = BoardCardModel.of(snap, now, receivedAtMs, pending, outcomes)
    var byHand by remember(snap.id) { mutableStateOf<Boolean?>(null) }
    val open = BoardCardModel.isOpen(model, byHand)
    val toggleState = stringResource(if (open) Res.string.steps_collapse else Res.string.steps_expand)
    val head = headline(model)
    Column(
        modifier.fillMaxWidth().padding(vertical = 4.dp).clip(MaterialTheme.shapes.medium)
            .background(c.s1).border(1.dp, c.line2, MaterialTheme.shapes.medium),
    ) {
        Row(Modifier.fillMaxWidth().padding(start = 10.dp, end = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            Row(
                Modifier.weight(1f).clickable(role = Role.Button) { byHand = !open }.semantics { stateDescription = toggleState }
                    .padding(vertical = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(stringResource(Res.string.chat_board_title), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13, fontWeight = FontWeight.SemiBold), color = c.t1)
                Spacer(Modifier.width(10.dp))
                Text(head, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f))
                if (model.live && anyRunning) {
                    CircularProgressIndicator(Modifier.size(12.dp), strokeWidth = 1.5.dp, color = c.t3)
                    Spacer(Modifier.width(6.dp))
                }
                Icon(if (open) Icons.Rounded.ExpandMore else Icons.Rounded.ChevronRight, null, Modifier.size(16.dp), tint = c.t3)
            }
            if (model.canStart && actions.onStart != null) {
                BoardTextButton(stringResource(Res.string.chat_board_start_now), c.t1) { actions.onStart.invoke(model.id) }
            }
            if (model.canStopAll && actions.onStopAll != null) {
                BoardTextButton(stringResource(Res.string.chat_board_stop_all), c.rose) { actions.onStopAll.invoke(model.id) }
            }
        }
        if (open) {
            Column(Modifier.padding(start = 10.dp, end = 10.dp, bottom = 8.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                model.cards.forEach { row -> BoardRow(model.id, row, actions) }
            }
        }
    }
}

@Composable
private fun headline(m: BoardCardModel): String {
    val base = stringResource(Res.string.chat_board_progress, m.done, m.total)
    return when {
        m.state == "planning" -> stringResource(Res.string.chat_board_planned, m.total)
        m.state == "synthesizing" -> stringResource(Res.string.chat_board_synthesizing)
        m.live -> if (m.running > 0) base + " · " + stringResource(Res.string.chat_board_running, m.running) else base
        m.state == "stopped" -> base + " · " + stringResource(Res.string.chat_board_stopped)
        m.failed > 0 -> base + " · " + stringResource(Res.string.chat_board_failed, m.failed)
        else -> base
    }
}

@Composable
private fun BoardTextButton(text: String, tint: androidx.compose.ui.graphics.Color, onClick: () -> Unit) {
    Text(text, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s12, fontWeight = FontWeight.Medium), color = tint,
        modifier = Modifier.clip(MaterialTheme.shapes.small).clickable(role = Role.Button, onClick = onClick)
            .padding(horizontal = 8.dp, vertical = 6.dp))
}

@Composable
private fun BoardRow(boardId: String, row: BoardCardModel.Row, actions: BoardActions) {
    val c = BrainTheme.colors
    val stateText = stringResource(
        when (row.view) {
            BoardCardModel.View.TODO -> Res.string.chat_board_card_todo
            BoardCardModel.View.DOING -> Res.string.chat_board_card_doing
            BoardCardModel.View.WAITING -> Res.string.chat_board_card_waiting
            BoardCardModel.View.DONE -> Res.string.chat_board_card_done
            BoardCardModel.View.BLOCKED -> Res.string.chat_board_card_blocked
        },
    )
    val line = when {
        row.errorCode != null -> listOf(errorLabel(row.errorCode), row.errorText.takeIf { it.isNotBlank() }).filterNotNull().joinToString(" · ")
        else -> row.short
    }
    Row(Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small).background(c.bg).padding(horizontal = 8.dp, vertical = 6.dp)) {
        Box(Modifier.size(22.dp).clip(CircleShape).border(1.dp, c.line2, CircleShape), contentAlignment = Alignment.Center) {
            Text(row.n.toString(), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s11, fontWeight = FontWeight.SemiBold), color = c.t2)
        }
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
            Text(row.title, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s13, fontWeight = FontWeight.Medium), color = c.t1)
            val meta = listOfNotNull(
                stateText,
                row.agent.takeIf { it.isNotBlank() },
                when (row.approval) {
                    BoardCardModel.Approval.PENDING -> stringResource(Res.string.chat_board_approval_pending)
                    BoardCardModel.Approval.DONE -> stringResource(Res.string.chat_board_approval_done)
                    BoardCardModel.Approval.FAILED -> stringResource(Res.string.chat_board_approval_failed)
                    BoardCardModel.Approval.DENIED -> stringResource(Res.string.chat_board_approval_denied)
                    BoardCardModel.Approval.EXPIRED -> stringResource(Res.string.chat_board_approval_expired)
                    BoardCardModel.Approval.CANCELLED -> stringResource(Res.string.chat_board_approval_cancelled)
                    BoardCardModel.Approval.UNKNOWN -> stringResource(Res.string.chat_board_approval_unknown)
                    BoardCardModel.Approval.NONE -> null
                },
            ).joinToString(" · ")
            Text(meta, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = if (row.view == BoardCardModel.View.BLOCKED) c.rose else c.t3,
                fontStyle = if (row.view == BoardCardModel.View.DOING) FontStyle.Italic else FontStyle.Normal)
            if (line.isNotBlank()) {
                Text(line, style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s12), color = if (row.errorCode != null) c.rose else c.t1,
                    maxLines = 2, overflow = TextOverflow.Ellipsis)
            }
        }
        val ms = StepTimeline.duration(row.elapsedMs?.toDouble())
        if (ms.isNotEmpty()) {
            Spacer(Modifier.width(8.dp))
            Text(ms, style = BrainType.mono.copy(fontSize = BrainFontSize.s11), color = c.t3)
        }
        if (row.canStop && actions.onStopCard != null) {
            Spacer(Modifier.width(6.dp))
            val desc = stringResource(Res.string.chat_board_stop_card, row.title)
            Text(stringResource(Res.string.chat_board_stop), style = BrainType.bodySmall.copy(fontSize = BrainFontSize.s12, fontWeight = FontWeight.Medium), color = c.rose,
                modifier = Modifier.clip(MaterialTheme.shapes.small).clickable(role = Role.Button) { actions.onStopCard.invoke(boardId, row.id) }
                    .semantics { contentDescription = desc }.padding(horizontal = 6.dp, vertical = 4.dp))
        }
    }
}

@Composable
private fun errorLabel(code: String): String = stringResource(
    when (code) {
        "timeout" -> Res.string.chat_board_err_timeout
        "cancelled" -> Res.string.chat_board_err_cancelled
        "refused" -> Res.string.chat_board_err_refused
        "budget" -> Res.string.chat_board_err_budget
        "dependency" -> Res.string.chat_board_err_dependency
        else -> Res.string.chat_board_err_failed
    },
)
