// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.AssistController
import io.github.enricof64.eri.mail.AssistMode
import io.github.enricof64.eri.mail.AssistPreset
import io.github.enricof64.eri.mail.AssistRequest
import io.github.enricof64.eri.mail.AssistState
import io.github.enricof64.eri.mail.AssistTone
import io.github.enricof64.eri.mail.AskUi
import io.github.enricof64.eri.mail.ThreadAskController
import io.github.enricof64.eri.mail.ThreadDraftController
import io.github.enricof64.eri.mail.ThreadDraftUi
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.components.BrainChip
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Ask ERI» about the open conversation: a few ready questions and a free one. The server reads the whole thread (the summarise mode of the
 * writing assistant); the answer is shown here and kept nowhere, and nothing is sent.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ThreadAskSheet(ask: AssistController, dialogue: ThreadAskController?, mailbox: String, lastMessageId: String, tone: AssistTone, onDraft: (() -> Unit)? = null, onClose: () -> Unit) {
    val colors = BrainTheme.colors
    val st by ask.state.collectAsState()
    var question by remember { mutableStateOf("") }
    // with the server's question route (read-only, follows up on earlier turns) a chip is a question; without it the summarise mode takes the wish as its instruction
    fun run(instruction: String, asQuestion: String = instruction) {
        if (dialogue != null) dialogue.ask(asQuestion) else ask.run(AssistRequest(mailbox, AssistMode.SUMMARIZE, lastMessageId, instruction.take(400), tone))
    }
    val dlg by (dialogue?.state ?: kotlinx.coroutines.flow.MutableStateFlow<AskUi>(AskUi.Idle)).collectAsState()
    val chipEmail = stringResource(Res.string.thread_ai_chip_email)
    val chipThread = stringResource(Res.string.thread_ai_chip_thread)
    val chipTodo = stringResource(Res.string.thread_ai_chip_todo)
    ModalBottomSheet(onDismissRequest = { ask.dismiss(); onClose() }, containerColor = colors.s2) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = Space.margin).padding(bottom = Space.lg).verticalScroll(rememberScrollState())) {
            Text(stringResource(Res.string.thread_ai_title), style = BrainType.cardTitle, color = colors.t1)
            FlowRow(Modifier.padding(top = Space.sm), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                BrainChip(chipEmail, selected = false, onClick = { run("Summarise the newest message only, in a few short lines.", "Summarise the newest message in a few short lines.") })
                BrainChip(chipThread, selected = false, onClick = { run("Summarise the whole conversation: who said what and where it stands now.") })
                BrainChip(chipTodo, selected = false, onClick = { run("List what the owner has to do next, with any date or deadline mentioned.") })
                if (onDraft != null) BrainChip(stringResource(Res.string.draft_ai_button), selected = false, onClick = { ask.dismiss(); onDraft() })
            }
            OutlinedTextField(question, { question = it.take(400) }, placeholder = { Text(stringResource(Res.string.thread_ai_prompt)) }, minLines = 1, maxLines = 4, modifier = Modifier.fillMaxWidth().padding(top = Space.sm))
            Button(onClick = { if (question.isNotBlank()) { run("Answer this question about the conversation, using only what it says: " + question.trim(), question.trim()); question = "" } }, enabled = question.isNotBlank() && st !is AssistState.Loading && dlg !is AskUi.Loading, modifier = Modifier.padding(top = Space.xs).heightIn(min = 48.dp)) {
                Text(stringResource(Res.string.thread_ai_ask))
            }
            if (dialogue != null) when (val d = dlg) {
                AskUi.Idle -> Unit
                is AskUi.Loading -> { Turns(d.turns); Row(Modifier.padding(top = Space.md), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
                } }
                is AskUi.Ready -> { Turns(d.turns); if (d.warnings.isNotEmpty()) Text(stringResource(Res.string.draft_ai_check, d.warnings.joinToString(", ")), style = BrainType.meta, color = colors.amber) }
                is AskUi.Skipped -> { Turns(d.turns); Text(stringResource(if (d.reason == "off") Res.string.draft_ai_off else Res.string.assist_unavailable), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.padding(top = Space.md)) }
                is AskUi.Failed -> { Turns(d.turns); Text(stringResource(Res.string.assist_failed, d.code), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.padding(top = Space.md)) }
            } else when (val x = st) {
                is AssistState.Loading -> Row(Modifier.padding(top = Space.md), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
                }
                is AssistState.Result -> SelectionContainer { Text(x.text, style = BrainType.body, color = colors.t1, modifier = Modifier.padding(top = Space.md)) }
                is AssistState.Failed -> Column(Modifier.padding(top = Space.md)) {
                    Text(if (x.unavailable) stringResource(Res.string.assist_unavailable) else stringResource(Res.string.assist_failed, x.error.code), style = BrainType.bodySmall, color = colors.t1)
                    TextButton(onClick = ask::regenerate) { Text(stringResource(Res.string.thread_retry)) }
                }
                AssistState.Idle -> Unit
            }
            Text(stringResource(Res.string.thread_ai_note), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.md))
        }
    }
}

/**
 * «AI draft» from the conversation. The server reads the WHOLE thread and proposes variants; the person picks one, which opens a reply with the
 * text in it, editable. Follow-ups («shorter», «more formal») ask again. [onUse] receives the text and whether it is a reply to all.
 */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
internal fun ThreadDraftSheet(draft: ThreadDraftController, defaultTone: AssistTone, canReplyAll: Boolean, onUse: (text: String, replyAll: Boolean) -> Unit, onClose: () -> Unit) {
    val colors = BrainTheme.colors
    val st by draft.state.collectAsState()
    var instruction by remember { mutableStateOf("") }
    var tone by remember(defaultTone) { mutableStateOf(defaultTone) }
    var replyAll by remember { mutableStateOf(false) }
    ModalBottomSheet(onDismissRequest = { draft.dismiss(); onClose() }, containerColor = colors.s2) {
        Column(Modifier.fillMaxWidth().navigationBarsPadding().padding(horizontal = Space.margin).padding(bottom = Space.lg).verticalScroll(rememberScrollState())) {
            Text(stringResource(Res.string.draft_ai_title), style = BrainType.cardTitle, color = colors.t1)
            Text(stringResource(Res.string.draft_ai_reads), style = BrainType.meta, color = colors.t3)
            OutlinedTextField(instruction, { instruction = it.take(400) }, placeholder = { Text(stringResource(Res.string.assist_instruction_hint)) }, minLines = 2, modifier = Modifier.fillMaxWidth().padding(top = Space.sm))
            FlowRow(Modifier.padding(top = Space.xs), horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                AssistPreset.entries.forEach { p -> BrainChip(stringResource(presetLabel(p)), selected = instruction == p.instruction, onClick = { instruction = p.instruction }) }
            }
            Text(stringResource(Res.string.assist_tone), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.md, bottom = Space.xs))
            FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                AssistTone.entries.forEach { t -> BrainChip(stringResource(toneText(t)), selected = tone == t, onClick = { tone = t }) }
                if (canReplyAll) BrainChip(stringResource(Res.string.action_reply_all), selected = replyAll, onClick = { replyAll = !replyAll })
            }
            Button(onClick = { draft.run(instruction, tone) }, enabled = st !is ThreadDraftUi.Loading, modifier = Modifier.padding(top = Space.sm).heightIn(min = 48.dp)) { Text(stringResource(Res.string.draft_ai_create)) }
            when (val x = st) {
                ThreadDraftUi.Idle -> Unit
                ThreadDraftUi.Loading -> Row(Modifier.padding(top = Space.md), verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                    CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
                }
                is ThreadDraftUi.Skipped -> Text(stringResource(if (x.reason == "off") Res.string.draft_ai_off else Res.string.assist_unavailable), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.padding(top = Space.md))
                is ThreadDraftUi.Failed -> Column(Modifier.padding(top = Space.md)) {
                    Text(if (x.unavailable) stringResource(Res.string.assist_unavailable) else stringResource(Res.string.assist_failed, x.code), style = BrainType.bodySmall, color = colors.t1)
                    TextButton(onClick = { draft.run(instruction, tone) }) { Text(stringResource(Res.string.thread_retry)) }
                }
                is ThreadDraftUi.Ready -> Column(Modifier.padding(top = Space.md), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
                    x.variants.forEach { v ->
                        Column {
                            SelectionContainer { Text(v.body, style = BrainType.body, color = colors.t1) }
                            val figures = v.warnings.filter { it.startsWith("unverified:") }.map { it.removePrefix("unverified:") }
                            if (figures.isNotEmpty()) Text(stringResource(Res.string.draft_ai_check, figures.joinToString(", ")), style = BrainType.meta, color = colors.amber)
                            OutlinedButton(onClick = { draft.dismiss(); onUse(v.body, replyAll) }, modifier = Modifier.padding(top = Space.xs).heightIn(min = 48.dp)) { Text(stringResource(Res.string.draft_ai_use)) }
                        }
                    }
                    FlowRow(horizontalArrangement = Arrangement.spacedBy(Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
                        BrainChip(stringResource(Res.string.draft_ai_shorter), selected = false, onClick = { draft.refine("Make it shorter.", shorter = true) })
                        BrainChip(stringResource(Res.string.draft_ai_formal), selected = false, onClick = { draft.refine("Make it more formal.") })
                        BrainChip(stringResource(Res.string.draft_ai_friendlier), selected = false, onClick = { draft.refine("Make it friendlier.") })
                    }
                    if (x.used.isNotEmpty()) Text(stringResource(Res.string.draft_ai_used, x.used.joinToString(", ") { it.label.ifBlank { it.kind } }), style = BrainType.meta, color = colors.t3)
                    Text(stringResource(Res.string.draft_ai_never_sent), style = BrainType.meta, color = colors.t3)
                }
            }
        }
    }
}

@Composable
private fun Turns(turns: List<io.github.enricof64.eri.mail.AskTurn>) {
    val colors = BrainTheme.colors
    Column(Modifier.padding(top = Space.md), verticalArrangement = Arrangement.spacedBy(Space.sm)) {
        turns.forEach { t ->
            if (t.role == "user") Text(t.text, style = BrainType.label, color = colors.t2)
            else SelectionContainer { Text(t.text, style = BrainType.body, color = colors.t1) }
        }
    }
}
