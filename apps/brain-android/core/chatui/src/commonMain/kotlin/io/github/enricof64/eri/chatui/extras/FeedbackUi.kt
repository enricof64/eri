package io.github.enricof64.eri.chatui.extras

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import io.github.enricof64.eri.shared.history.ChatFeedback
import io.github.enricof64.eri.shared.history.ChatFeedbacks
import io.github.enricof64.eri.shared.history.FeedbackVerdict
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

private const val POLL_MS = 4000L
private const val POLL_MAX = 90

/**
 * «Not right» on an answer (SPEC §152, §391): the optional one-line note, then the automatic diagnosis (polled while the dialog is
 * open) and its ticket. [load] / [send] call the server and answer (report or null, error text or null). Port of Android's dialog.
 */
@Composable
fun FeedbackDialog(
    load: ((ChatFeedback?, String?) -> Unit) -> Unit,
    send: (String, (ChatFeedback?, String?) -> Unit) -> Unit,
    onDismiss: () -> Unit,
) {
    val c = BrainTheme.colors
    var loaded by remember { mutableStateOf(false) }
    var fb by remember { mutableStateOf<ChatFeedback?>(null) }
    var editing by remember { mutableStateOf(false) }
    var note by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    var polls by remember { mutableIntStateOf(0) }
    val onResult: (ChatFeedback?, String?) -> Unit = { f, err ->
        if (err != null) { error = err; if (!loaded) { loaded = true; editing = true } }
        else { error = null; fb = f; editing = f == null || f.failed; loaded = true }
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
                error?.let { Text(it, style = BrainType.bodySmall, color = c.rose) }
                when {
                    !loaded -> CircularProgressIndicator()
                    editing -> {
                        if (f?.failed == true) Text(stringResource(Res.string.feedback_failed), style = BrainType.bodySmall, color = c.rose)
                        OutlinedTextField(note, { note = it.take(ChatFeedbacks.NOTE_MAX) }, singleLine = true,
                            label = { Text(stringResource(Res.string.feedback_note_label)) },
                            placeholder = { Text(stringResource(Res.string.feedback_note_placeholder)) })
                        Text(stringResource(Res.string.feedback_intro), style = BrainType.bodySmall)
                    }
                    f != null && f.pending -> {
                        Text(stringResource(Res.string.feedback_pending))
                        if (f.note.isNotBlank()) Text("«${f.note}»", style = BrainType.bodySmall)
                    }
                    f != null -> {
                        f.verdict?.let { VerdictView(it) }
                        Text(when {
                            f.ticket?.key != null -> stringResource(Res.string.feedback_ticket, f.ticket?.key.orEmpty())
                            f.ticketSkipped == "no_project" -> stringResource(Res.string.feedback_no_project)
                            else -> stringResource(Res.string.feedback_no_ticket)
                        }, style = BrainType.bodySmall)
                    }
                }
            }
        },
        confirmButton = {
            if (editing && loaded) TextButton(onClick = { send(note, onResult) }) { Text(stringResource(Res.string.feedback_send)) }
            else TextButton(onClick = onDismiss) { Text(stringResource(Res.string.feedback_close)) }
        },
        dismissButton = { if (editing && loaded) TextButton(onClick = onDismiss) { Text(stringResource(Res.string.chat_cancel)) } },
    )
}

@Composable
private fun VerdictView(v: FeedbackVerdict) {
    @Composable
    fun row(label: String, value: String) {
        if (value.isBlank()) return
        Text(label, fontWeight = FontWeight.SemiBold)
        Text(value)
    }
    row(stringResource(Res.string.feedback_what), v.whatWentWrong)
    row(stringResource(Res.string.feedback_cause), v.cause)
    if (v.evidence.isNotEmpty()) row(stringResource(Res.string.feedback_evidence), v.evidence.joinToString("\n") { "• $it" })
    row(stringResource(Res.string.feedback_fix), v.fix)
    Text(listOf(categoryLabel(v.category),
        stringResource(Res.string.feedback_severity, levelLabel(v.severity)),
        stringResource(Res.string.feedback_confidence, levelLabel(v.confidence))).joinToString(" · "),
        style = BrainType.bodySmall)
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
