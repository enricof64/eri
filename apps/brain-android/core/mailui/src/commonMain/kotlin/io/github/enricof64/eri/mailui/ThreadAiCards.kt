// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.ui.theme.Radii
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.RepliesUi
import io.github.enricof64.eri.mail.SummaryAction
import io.github.enricof64.eri.mail.SummaryUi
import io.github.enricof64.eri.mail.ThreadAiController
import io.github.enricof64.eri.mail.ThreadSummary
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * «Summarise this conversation» at the top of a long thread: key points, open questions and what is asked of whom. A summary the server
 * already stored for this version of the thread is shown at once without asking a model; the button asks one. The person can hide it.
 */
@Composable
internal fun SummaryCard(ai: ThreadAiController) {
    val colors = BrainTheme.colors
    LaunchedEffect(ai) { ai.peek() }
    val s by ai.summary.collectAsState()
    Column(Modifier.fillMaxWidth().padding(Space.margin).clip(RoundedCornerShape(Radii.field)).background(colors.s2).padding(Space.md)) {
        when (val st = s) {
            SummaryUi.Idle -> TextButton(onClick = { ai.summarize() }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_summarize), color = colors.t1) }
            SummaryUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
            }
            is SummaryUi.Ready -> {
                Text(stringResource(Res.string.assist_summary_title), style = BrainType.label, color = colors.t2)
                SummaryBody(st.summary)
                if (st.cached) Text(stringResource(Res.string.summary_saved), style = BrainType.meta, color = colors.t3, modifier = Modifier.padding(top = Space.xs))
                Row {
                    TextButton(onClick = { ai.summarize(force = true) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_regenerate)) }
                    TextButton(onClick = ai::dismissSummary, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_dismiss)) }
                }
            }
            is SummaryUi.Skipped -> {
                Text(stringResource(skippedText(st.reason)), style = BrainType.bodySmall, color = colors.t1)
                TextButton(onClick = ai::dismissSummary, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_dismiss)) }
            }
            is SummaryUi.Failed -> {
                Text(
                    when {
                        st.cloudNotAllowed -> stringResource(Res.string.summary_cloud_off)
                        st.unavailable -> stringResource(Res.string.assist_unavailable)
                        else -> stringResource(Res.string.assist_failed, st.code)
                    }, style = BrainType.bodySmall, color = colors.t1,
                )
                Row { TextButton(onClick = { ai.summarize() }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.thread_retry)) }; TextButton(onClick = ai::dismissSummary, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_dismiss)) } }
            }
        }
    }
}

@Composable
private fun SummaryBody(s: ThreadSummary) {
    val colors = BrainTheme.colors
    SelectionContainer {
        Column(Modifier.padding(top = Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            s.bullets.forEach { Text("• $it", style = BrainType.bodySmall, color = colors.t1) }
            if (s.openQuestions.isNotEmpty()) {
                Text(stringResource(Res.string.summary_questions), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
                s.openQuestions.forEach { Text("? $it", style = BrainType.bodySmall, color = colors.t1) }
            }
            if (s.actions.isNotEmpty()) {
                Text(stringResource(Res.string.summary_actions), style = BrainType.label, color = colors.t2, modifier = Modifier.padding(top = Space.xs))
                s.actions.forEach { a -> Text("→ " + actionLine(a), style = BrainType.bodySmall, color = colors.t1) }
            }
        }
    }
}

@Composable
private fun actionLine(a: SummaryAction): String {
    val who = when (a.owner) { "me" -> stringResource(Res.string.summary_owner_me); "them" -> stringResource(Res.string.summary_owner_them); else -> "" }
    val due = if (a.due.isNotBlank()) stringResource(Res.string.summary_due, a.due) else ""
    return listOf(a.text, who, due).filter { it.isNotBlank() }.joinToString(" · ")
}

private fun skippedText(reason: String) = when (reason) {
    "short" -> Res.string.summary_skipped_short; "budget" -> Res.string.summary_skipped_budget; "empty" -> Res.string.summary_skipped_empty; else -> Res.string.summary_skipped_off
}

/** Up to three one-line replies for the newest message. They are proposals: a tap opens a reply with the text in it and nothing is sent. */
@Composable
internal fun SmartRepliesRow(ai: ThreadAiController, onPick: (String) -> Unit) {
    val colors = BrainTheme.colors
    val r by ai.replies.collectAsState()
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs)) {
        when (val st = r) {
            RepliesUi.Idle -> TextButton(onClick = ai::suggestReplies, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.replies_suggest), color = colors.t2) }
            RepliesUi.Loading -> Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm), modifier = Modifier.heightIn(min = 48.dp)) {
                CircularProgressIndicator(color = colors.t2, strokeWidth = 2.dp, modifier = Modifier.size(18.dp)); Text(stringResource(Res.string.assist_loading), style = BrainType.meta, color = colors.t2)
            }
            is RepliesUi.Ready -> {
                Text(stringResource(Res.string.replies_title), style = BrainType.label, color = colors.t2)
                st.replies.forEach { text -> OutlinedButton(onClick = { onPick(text) }, modifier = Modifier.fillMaxWidth().heightIn(min = 48.dp)) { Text(text, color = colors.t1) } }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(stringResource(Res.string.replies_note), style = BrainType.meta, color = colors.t3, modifier = Modifier.weight(1f))
                    TextButton(onClick = ai::dismissReplies, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_dismiss)) }
                }
            }
            is RepliesUi.Nothing -> Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(if (st.reason == "last_is_mine") Res.string.replies_last_mine else Res.string.replies_none), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.weight(1f))
                TextButton(onClick = ai::dismissReplies, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.assist_dismiss)) }
            }
            is RepliesUi.Failed -> Row(verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.replies_failed, st.code), style = BrainType.bodySmall, color = colors.t1, modifier = Modifier.weight(1f))
                TextButton(onClick = ai::suggestReplies, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.thread_retry)) }
            }
        }
    }
}
