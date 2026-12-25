// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.assistantLabel
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.shared.history.ChatFeedback
import io.github.enricof64.eri.shared.history.ChatFeedbacks
import io.github.enricof64.eri.shared.history.FeedbackVerdict
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

private const val POLL_MS = 4000L
private const val POLL_MAX = 90

/**
 * «Non va» on an answer (SPEC §152): the optional one-line note, then the
 * automatic diagnosis (polled while open; a push arrives anyway) and its ticket.
 * [load] / [send] call the server and answer (report or null, error text or null).
 */
@Composable
fun FeedbackDialog(
    load: ((ChatFeedback?, String?) -> Unit) -> Unit,
    send: (String, (ChatFeedback?, String?) -> Unit) -> Unit,
    onNotice: (String) -> Unit,
    onDismiss: () -> Unit,
) {
    var loaded by remember { mutableStateOf(false) }
    var fb by remember { mutableStateOf<ChatFeedback?>(null) }
    var editing by remember { mutableStateOf(false) }
    var note by rememberSaveable { mutableStateOf("") }
    var polls by remember { mutableIntStateOf(0) }
    val onResult: (ChatFeedback?, String?) -> Unit = { f, err ->
        if (err != null) { onNotice(err); if (!loaded) onDismiss() } else { fb = f; editing = f == null || f.failed; loaded = true }
    }
    LaunchedEffect(Unit) { load(onResult) }
    LaunchedEffect(fb?.status, polls) {
        val f = fb
        if (f != null && f.pending && polls < POLL_MAX) {
            delay(POLL_MS)
            load { r, err -> if (err == null && r != null) { fb = r; polls++ } }
        }
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(stringResource(Res.string.feedback_title)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                val f = fb
                when {
                    !loaded -> CircularProgressIndicator()
                    editing -> {
                        if (f?.failed == true) Text(stringResource(Res.string.feedback_failed), color = MaterialTheme.colorScheme.error)
                        OutlinedTextField(note, { note = it.take(ChatFeedbacks.NOTE_MAX) }, singleLine = true,
                            label = { Text(stringResource(Res.string.feedback_note_label)) },
                            placeholder = { Text(stringResource(Res.string.feedback_note_placeholder)) })
                        Text(stringResource(Res.string.feedback_intro, assistantLabel()), style = MaterialTheme.typography.bodySmall)
                    }
                    f != null && f.pending -> {
                        Text(stringResource(Res.string.feedback_pending))
                        if (f.note.isNotBlank()) Text("«${f.note}»", style = MaterialTheme.typography.bodySmall)
                    }
                    f != null -> {
                        f.verdict?.let { VerdictView(it) }
                        Text(when {
                            f.ticket?.key != null -> stringResource(Res.string.feedback_ticket, f.ticket?.key.orEmpty())
                            f.ticketSkipped == "no_project" -> stringResource(Res.string.feedback_no_project)
                            else -> stringResource(Res.string.feedback_no_ticket)
                        }, style = MaterialTheme.typography.bodySmall)
                    }
                }
            }
        },
        confirmButton = {
            if (editing) TextButton(onClick = { send(note, onResult) }) { Text(stringResource(Res.string.feedback_send)) }
            else TextButton(onClick = onDismiss) { Text(stringResource(Res.string.close)) }
        },
        dismissButton = { if (editing) TextButton(onClick = onDismiss) { Text(stringResource(Res.string.cancel)) } },
    )
}

@Composable
private fun VerdictView(v: FeedbackVerdict) {
    @Composable
    fun row(label: org.jetbrains.compose.resources.StringResource, value: String) {
        if (value.isBlank()) return
        Text(stringResource(label), fontWeight = FontWeight.SemiBold)
        Text(value)
    }
    row(Res.string.feedback_what, v.whatWentWrong)
    row(Res.string.feedback_cause, v.cause)
    if (v.evidence.isNotEmpty()) row(Res.string.feedback_evidence, v.evidence.joinToString("\n") { "• $it" })
    row(Res.string.feedback_fix, v.fix)
    Text(listOf(categoryLabel(v.category),
        stringResource(Res.string.feedback_severity, levelLabel(v.severity)),
        stringResource(Res.string.feedback_confidence, levelLabel(v.confidence))).joinToString(" · "),
        style = MaterialTheme.typography.bodySmall)
}

@Composable
private fun categoryLabel(c: String): String = stringResource(when (c) {
    "retrieval" -> Res.string.feedback_cat_retrieval
    "tool_error" -> Res.string.feedback_cat_tool_error
    "timeout" -> Res.string.feedback_cat_timeout
    "prompt" -> Res.string.feedback_cat_prompt
    "ux" -> Res.string.feedback_cat_ux
    "data" -> Res.string.feedback_cat_data
    else -> Res.string.feedback_cat_reasoning
})

@Composable
private fun levelLabel(l: String): String = stringResource(when (l) {
    "low" -> Res.string.feedback_level_low
    "high" -> Res.string.feedback_level_high
    else -> Res.string.feedback_level_medium
})
