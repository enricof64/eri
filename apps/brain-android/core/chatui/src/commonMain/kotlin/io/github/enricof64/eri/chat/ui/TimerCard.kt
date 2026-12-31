// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import io.github.enricof64.eri.ui.theme.Radii
import io.github.enricof64.eri.ui.theme.BrainFontSize
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Timer
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.ChatTimers
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.chatui.resources.*

/**
 * The timer card of an answer (SPEC §33): label, big countdown, progress,
 * state and «Annulla». VISUAL ONLY: the phone's Clock app rings for a timer
 * set from this app ([ChatTimer.phone] = true); a timer started from the web
 * ends with the server's push. The app never rings on its own (one alarm).
 */
@Composable
fun TimerCard(timer: ChatTimer, onCancel: ((ChatTimer) -> Unit)?) {
    var now by remember { mutableDoubleStateOf(nowSeconds()) }
    val state = ChatTimers.state(timer, now)
    LaunchedEffect(timer.id, timer.state, timer.endsAt) {
        while (ChatTimers.state(timer, nowSeconds()) == ChatTimer.RUNNING) {
            now = nowSeconds()
            delay(1000L - (kotlin.time.Clock.System.now().toEpochMilliseconds() % 1000L))
        }
        now = nowSeconds()
    }
    val left = ChatTimers.remaining(timer, now)
    val stateText = when (state) {
        ChatTimer.RUNNING -> stringResource(Res.string.timer_running)
        ChatTimer.PAUSED -> stringResource(Res.string.timer_paused)
        ChatTimer.CANCELLED -> stringResource(Res.string.timer_cancelled)
        else -> stringResource(Res.string.timer_done)
    }
    val label = timer.label.ifBlank { stringResource(Res.string.timer_label) }
    val ended = state == ChatTimer.DONE || state == ChatTimer.CANCELLED
    Surface(
        shape = RoundedCornerShape(Radii.tile),
        color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.s1,
        border = androidx.compose.foundation.BorderStroke(1.dp,
            if (state == ChatTimer.DONE) io.github.enricof64.eri.ui.theme.BrainTheme.colors.t1 else io.github.enricof64.eri.ui.theme.BrainTheme.colors.line),
        modifier = Modifier.widthIn(max = 360.dp).fillMaxWidth()
            .semantics { contentDescription = "$label: $stateText" },
    ) {
        Column(Modifier.padding(horizontal = Space.lg, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Timer, null, Modifier.size(18.dp), tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.width(Space.sm))
                Text(label, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold,
                    maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Text(stateText.uppercase(), style = MaterialTheme.typography.labelSmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            Text(
                if (state == ChatTimer.DONE) stringResource(Res.string.timer_done) else ChatTimers.clock(left),
                style = io.github.enricof64.eri.ui.theme.BrainType.bigNumber.copy(fontFamily = io.github.enricof64.eri.ui.theme.BrainFonts.GeistMono, fontSize = BrainFontSize.s32, lineHeight = 36.sp),
                color = when (state) {
                    ChatTimer.DONE -> MaterialTheme.colorScheme.primary
                    ChatTimer.RUNNING -> MaterialTheme.colorScheme.onSurface
                    else -> MaterialTheme.colorScheme.onSurfaceVariant
                },
                textDecoration = if (state == ChatTimer.CANCELLED) TextDecoration.LineThrough else null,
            )
            LinearProgressIndicator(progress = { ChatTimers.progress(timer, now) }, modifier = Modifier.fillMaxWidth(),
                color = io.github.enricof64.eri.ui.theme.BrainTheme.colors.amber, trackColor = io.github.enricof64.eri.ui.theme.BrainTheme.colors.s3)
            if (timer.note.isNotBlank()) {
                Text(timer.note, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            val hint = when {
                timer.phone == true && state == ChatTimer.CANCELLED -> stringResource(Res.string.timer_phone_cancelled)
                timer.phone == true && !ended -> stringResource(Res.string.timer_phone_hint)
                timer.phoneState == "deferred" && !ended -> stringResource(Res.string.timer_deferred_hint)
                timer.phone != true && !ended -> stringResource(Res.string.timer_push_hint)
                else -> null
            }
            hint?.let {
                Text(it, style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
            if (onCancel != null && ChatTimers.cancellable(timer, now)) {
                TextButton(onClick = { onCancel(timer) }, modifier = Modifier.align(Alignment.End)) {
                    Text(stringResource(Res.string.timer_cancel))
                }
            }
        }
    }
}

private fun nowSeconds(): Double = kotlin.time.Clock.System.now().toEpochMilliseconds() / 1000.0
