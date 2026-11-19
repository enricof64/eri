package io.github.enricof64.eri.chatui.phone

import androidx.compose.foundation.BorderStroke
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import io.github.enricof64.eri.chatui.resources.Res
import io.github.enricof64.eri.chatui.resources.phone_timer_cancel
import io.github.enricof64.eri.chatui.resources.phone_timer_cancelled
import io.github.enricof64.eri.chatui.resources.phone_timer_done
import io.github.enricof64.eri.chatui.resources.phone_timer_hint_phone
import io.github.enricof64.eri.chatui.resources.phone_timer_hint_refused
import io.github.enricof64.eri.chatui.resources.phone_timer_hint_server
import io.github.enricof64.eri.chatui.resources.phone_timer_label
import io.github.enricof64.eri.chatui.resources.phone_timer_paused
import io.github.enricof64.eri.chatui.resources.phone_timer_running
import io.github.enricof64.eri.shared.history.ChatTimer
import io.github.enricof64.eri.shared.history.ChatTimers
import io.github.enricof64.eri.ui.theme.BrainFonts
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.BrainType
import io.github.enricof64.eri.ui.theme.Space
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource

/**
 * The timer card of an answer (SPEC §33, §400): label, big countdown, progress, state and «Cancel». A view of the timer: on iOS the
 * notification ERI Chat scheduled is what rings ([ChatTimer.phone] = true), the app never rings on its own. Port of Android's `TimerCard`.
 */
@Composable
fun TimerCard(timer: ChatTimer, onCancel: ((ChatTimer) -> Unit)?, modifier: Modifier = Modifier, nowSeconds: () -> Double = ::deviceNowSeconds) {
    val c = BrainTheme.colors
    var now by remember { mutableDoubleStateOf(nowSeconds()) }
    val state = ChatTimers.state(timer, now)
    LaunchedEffect(timer.id, timer.state, timer.endsAt) {
        while (ChatTimers.state(timer, nowSeconds()) == ChatTimer.RUNNING) {
            now = nowSeconds()
            delay(1000)
        }
        now = nowSeconds()
    }
    val left = ChatTimers.remaining(timer, now)
    val stateText = when (state) {
        ChatTimer.RUNNING -> stringResource(Res.string.phone_timer_running)
        ChatTimer.PAUSED -> stringResource(Res.string.phone_timer_paused)
        ChatTimer.CANCELLED -> stringResource(Res.string.phone_timer_cancelled)
        else -> stringResource(Res.string.phone_timer_done)
    }
    val label = timer.label.ifBlank { stringResource(Res.string.phone_timer_label) }
    val ended = state == ChatTimer.DONE || state == ChatTimer.CANCELLED
    Surface(
        shape = RoundedCornerShape(20.dp), color = c.s1,
        border = BorderStroke(1.dp, if (state == ChatTimer.DONE) c.t1 else c.line),
        modifier = modifier.widthIn(max = 360.dp).fillMaxWidth().semantics { contentDescription = "$label: $stateText" },
    ) {
        Column(Modifier.padding(horizontal = Space.lg, vertical = Space.md), verticalArrangement = Arrangement.spacedBy(Space.xs)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Icon(Icons.Rounded.Timer, null, Modifier.size(18.dp), tint = c.t1)
                Spacer(Modifier.width(Space.sm))
                Text(label, style = BrainType.body, fontWeight = FontWeight.SemiBold, color = c.t1, maxLines = 1,
                    overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
                Text(stateText.uppercase(), style = BrainType.overline, color = c.t3)
            }
            Text(
                if (state == ChatTimer.DONE) stringResource(Res.string.phone_timer_done) else ChatTimers.clock(left),
                style = BrainType.bigNumber.copy(fontFamily = BrainFonts.GeistMono, fontSize = 32.sp, lineHeight = 36.sp),
                color = if (state == ChatTimer.RUNNING || state == ChatTimer.DONE) c.t1 else c.t3,
                textDecoration = if (state == ChatTimer.CANCELLED) TextDecoration.LineThrough else null,
            )
            LinearProgressIndicator(progress = { ChatTimers.progress(timer, now) }, modifier = Modifier.fillMaxWidth(), color = c.amber, trackColor = c.s3)
            if (timer.note.isNotBlank()) Text(timer.note, style = BrainType.bodySmall, color = c.t3)
            val hint = when {
                ended -> null
                timer.phone == true -> stringResource(Res.string.phone_timer_hint_phone)
                timer.phone == false -> stringResource(Res.string.phone_timer_hint_refused)
                else -> stringResource(Res.string.phone_timer_hint_server)
            }
            hint?.let { Text(it, style = BrainType.meta, color = c.t3) }
            if (onCancel != null && ChatTimers.cancellable(timer, now)) {
                TextButton(onClick = { onCancel(timer) }, modifier = Modifier.align(Alignment.End)) {
                    Text(stringResource(Res.string.phone_timer_cancel), color = c.t1)
                }
            }
        }
    }
}

/** The device clock in epoch seconds; the server's `ends_at` is UTC epoch seconds too (phones are time-synced). */
internal fun deviceNowSeconds(): Double = kotlin.time.Clock.System.now().toEpochMilliseconds() / 1000.0
