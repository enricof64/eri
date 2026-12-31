// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.input.TextFieldValue
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.agents.CrewsUiState
import io.github.enricof64.eri.shared.crews.Crew
import io.github.enricof64.eri.shared.crews.CrewMemberRow
import io.github.enricof64.eri.shared.crews.CrewState
import io.github.enricof64.eri.ui.components.BrainButton
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

class CrewsActions(
    val onClose: () -> Unit,
    val onRetry: () -> Unit,
    val onOpen: (Crew) -> Unit,
    val onBack: () -> Unit,
    val onConfirm: () -> Unit,
    val onRun: (String) -> Unit,
    val onDecide: (approve: Boolean, comment: String) -> Unit,
    val onMessage: (slot: String, text: String) -> Unit,
)

@Composable
private fun levelText(level: String): String = stringResource(when (level) {
    "plan" -> Res.string.crews_level_plan
    "semi_auto" -> Res.string.crews_level_semi_auto
    "full_auto" -> Res.string.crews_level_full_auto
    else -> Res.string.crews_level_classic
})

@Composable
private fun stateText(state: String): String = stringResource(when (state) {
    "running" -> Res.string.crews_state_running
    "awaiting_human" -> Res.string.crews_state_awaiting_human
    "done" -> Res.string.crews_state_done
    "failed" -> Res.string.crews_state_failed
    "rejected" -> Res.string.crews_state_rejected
    else -> Res.string.crews_state_waiting
})

/**
 * Crews (brain-assist SPEC §854): the list, then one crew's run with the live state of each member, the human gate
 * (approve or reject with a comment) and a message box per chat member. Building and editing a crew is on the web.
 */
@Composable
fun CrewsScreen(state: CrewsUiState, actions: CrewsActions, modifier: Modifier = Modifier) {
    LaunchedEffect(Unit) { actions.onRetry() }
    val open = state.open
    if (open != null) CrewRunPage(open, state, actions, modifier) else CrewListPage(state, actions, modifier)
}

@Composable
private fun CrewListPage(state: CrewsUiState, actions: CrewsActions, modifier: Modifier) {
    val c = BrainTheme.colors
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(stringResource(Res.string.crews_title), actions.onClose, subtitle = stringResource(Res.string.crews_sub))
        when {
            state.loading && state.crews.isEmpty() -> Loading()
            state.error != null && state.crews.isEmpty() -> ErrorBox(state.error, actions.onRetry)
            state.crews.isEmpty() -> Text(stringResource(Res.string.crews_empty), style = BrainType.body, color = c.t3, modifier = Modifier.padding(20.dp))
            else -> LazyColumn(
                contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                items(state.crews, key = { it.id }) { crew -> CrewRow(crew) { actions.onOpen(crew) } }
            }
        }
    }
}

@Composable
private fun CrewRow(crew: Crew, onClick: () -> Unit) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.panel)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(androidx.compose.foundation.BorderStroke(1.dp, c.line), shape)
            .clickable(role = Role.Button, onClick = onClick).padding(14.dp),
        verticalArrangement = Arrangement.spacedBy(3.dp),
    ) {
        Text(crew.name, style = BrainType.cardTitle, color = c.t1, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(stringResource(Res.string.crews_summary, crew.slots.size, levelText(crew.autonomy)), style = BrainType.meta, color = c.t2)
    }
}

@Composable
private fun CrewRunPage(crew: Crew, state: CrewsUiState, actions: CrewsActions, modifier: Modifier) {
    val c = BrainTheme.colors
    val gate = CrewState.gate(state.run)
    val rows = CrewState.rows(crew, state.run)
    Column(modifier.fillMaxSize().background(c.bg)) {
        PageTopBar(crew.name, actions.onBack, subtitle = stringResource(Res.string.crews_autonomy, levelText(crew.autonomy)))
        LazyColumn(
            contentPadding = androidx.compose.foundation.layout.PaddingValues(start = 16.dp, end = 16.dp, bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            if (CrewState.needsConfirm(crew)) item("confirm") {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(stringResource(Res.string.crews_confirm_needed), style = BrainType.bodySmall, color = c.rose)
                    BrainButton(stringResource(Res.string.crews_confirm), actions.onConfirm, enabled = !state.busy)
                }
            }
            if (state.job == null) item("goal") {
                CrewInput(stringResource(Res.string.crews_goal), stringResource(Res.string.crews_run), !state.busy && !CrewState.needsConfirm(crew), actions.onRun)
            }
            if (state.job != null) {
                item("live") { Text(stringResource(Res.string.crews_live), style = BrainType.cardTitle, color = c.t1) }
                items(rows, key = { it.id }) { r -> MemberRow(r, state, actions) }
                gate?.let { g ->
                    item("gate") {
                        Column(
                            Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.field)).background(c.s2).padding(14.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Text(stringResource(Res.string.crews_gate_title, g.slot), style = BrainType.cardTitle, color = c.t1)
                            Text(g.output, style = BrainType.meta, color = c.t2)
                            var comment by remember(g.slot, g.since) { mutableStateOf("") }
                            CrewField(comment, { comment = it }, stringResource(Res.string.crews_gate_comment))
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                BrainButton(stringResource(Res.string.crews_approve), { actions.onDecide(true, comment) }, enabled = !state.busy)
                                BrainButton(stringResource(Res.string.crews_reject), { actions.onDecide(false, comment) }, filled = false, enabled = !state.busy)
                            }
                        }
                    }
                }
                state.run?.takeIf { CrewState.finished(it) }?.let { run ->
                    item("end") {
                        val failed = run.job.status == "failed"
                        Text(if (failed) (run.job.error ?: stringResource(Res.string.crews_failed)) else run.job.result,
                            style = BrainType.bodySmall, color = if (failed) c.rose else c.t1)
                    }
                }
            }
        }
    }
}

@Composable
private fun MemberRow(r: CrewMemberRow, state: CrewsUiState, actions: CrewsActions) {
    val c = BrainTheme.colors
    val shape = RoundedCornerShape(Radii.field)
    Column(
        Modifier.fillMaxWidth().clip(shape).background(c.s1).border(androidx.compose.foundation.BorderStroke(1.dp, c.line), shape).padding(12.dp),
        verticalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(r.id, style = BrainType.cardTitle, color = c.t1, modifier = Modifier.weight(1f))
            Text(stateText(r.state) + if (r.steps > 0) " · " + stringResource(Res.string.crews_steps, r.steps) else "",
                style = BrainType.meta, color = if (r.state == "awaiting_human") c.rose else c.t2)
        }
        if (r.text.isNotBlank()) Text(r.text, style = BrainType.meta, color = c.t2, maxLines = 6, overflow = TextOverflow.Ellipsis)
        // what the person wrote to this member in this run, and its answers
        val mine = (state.replies[r.id].orEmpty()) + r.direct.map { it.text to it.reply }.filter { p -> p !in state.replies[r.id].orEmpty() }
        mine.forEach { (q, a) ->
            Text(stringResource(Res.string.crews_you) + ": " + q, style = BrainType.meta, color = c.t3)
            Text(a, style = BrainType.meta, color = c.t2)
        }
        if (r.chat) {
            Text(stringResource(Res.string.crews_message_member), style = BrainType.meta, color = c.t3)
            CrewInput(stringResource(Res.string.crews_message_ph), stringResource(Res.string.crews_send), !state.busy) { actions.onMessage(r.id, it) }
        }
    }
}

/** A text field and its button; the text stays in the field until it is sent. */
@Composable
private fun CrewInput(placeholder: String, button: String, enabled: Boolean, onSend: (String) -> Unit) {
    var text by remember { mutableStateOf("") }
    Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        CrewField(text, { text = it }, placeholder)
        BrainButton(button, { val t = text; if (t.isNotBlank()) { text = ""; onSend(t) } }, enabled = enabled && text.isNotBlank())
    }
}

/** The field keeps its own TextFieldValue (the caret survives a late echo, as in `BrainSearchField`). */
@Composable
private fun CrewField(value: String, onChange: (String) -> Unit, placeholder: String) {
    val c = BrainTheme.colors
    var field by remember { mutableStateOf(TextFieldValue(value)) }
    if (value != field.text) field = TextFieldValue(value, androidx.compose.ui.text.TextRange(value.length))
    Box(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.row)).background(c.s2).padding(horizontal = 14.dp, vertical = 12.dp)) {
        if (field.text.isEmpty()) Text(placeholder, style = BrainType.body, color = c.t3)
        BasicTextField(
            field, { new -> field = new; if (new.text != value) onChange(new.text) },
            textStyle = BrainType.body.copy(color = c.t1), cursorBrush = SolidColor(c.t1), modifier = Modifier.fillMaxWidth(),
        )
    }
}
