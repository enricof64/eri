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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.mail.MailOp
import io.github.enricof64.eri.mail.QueueState
import io.github.enricof64.eri.mail.QueuedMessageOp
import io.github.enricof64.eri.mailui.resources.*
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import org.jetbrains.compose.resources.stringResource

/**
 * The star / «unread from here» changes of this conversation that the server has not taken yet: one line each with its state (waiting, sent,
 * refused) and a way to cancel it (or try a refused one again). Nothing is lost silently.
 */
@Composable
internal fun MessageQueueBanner(entries: List<QueuedMessageOp>, onCancel: (String) -> Unit, onRetry: (String) -> Unit, onDismiss: (String) -> Unit) {
    if (entries.isEmpty()) return
    val colors = BrainTheme.colors
    Column(Modifier.fillMaxWidth().padding(horizontal = Space.margin, vertical = Space.xs), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
        entries.forEach { e ->
            val op = when (e.mailOp) { MailOp.STAR -> Res.string.queue_op_star; MailOp.UNSTAR -> Res.string.queue_op_unstar; MailOp.UNREAD -> Res.string.queue_op_unread; else -> Res.string.queue_op_other }
            val state = when (e.state) {
                QueueState.PENDING -> stringResource(Res.string.queue_state_pending)
                QueueState.SENT -> stringResource(Res.string.queue_state_sent)
                QueueState.FAILED -> stringResource(Res.string.queue_state_failed, e.code)
            }
            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(Radii.iconTile)).background(colors.s2).padding(horizontal = Space.md, vertical = Space.xs), verticalAlignment = Alignment.CenterVertically) {
                Text(stringResource(Res.string.queue_line, stringResource(op), state), style = BrainType.meta,
                    color = if (e.state == QueueState.FAILED) colors.rose else colors.t1, modifier = Modifier.weight(1f))
                when (e.state) {
                    QueueState.PENDING -> TextButton(onClick = { onCancel(e.id) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.queue_cancel), style = BrainType.label, color = colors.t1) }
                    QueueState.FAILED -> {
                        TextButton(onClick = { onRetry(e.id) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.queue_retry), style = BrainType.label, color = colors.t1) }
                        TextButton(onClick = { onDismiss(e.id) }, modifier = Modifier.heightIn(min = 48.dp)) { Text(stringResource(Res.string.action_dismiss), style = BrainType.label, color = colors.t2) }
                    }
                    QueueState.SENT -> Unit
                }
            }
        }
    }
}

/** The name of a two-letter language code in the app's language (the translate bar and the «translated from» line). */
@Composable
internal fun languageName(code: String): String = stringResource(when (code) {
    "en" -> Res.string.lang_en; "it" -> Res.string.lang_it; "fr" -> Res.string.lang_fr; "de" -> Res.string.lang_de; "es" -> Res.string.lang_es; else -> Res.string.lang_other
})
