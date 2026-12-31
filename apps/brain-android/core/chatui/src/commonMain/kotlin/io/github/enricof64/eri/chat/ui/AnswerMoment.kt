// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat.ui

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chatui.resources.*
import kotlinx.coroutines.delay
import org.jetbrains.compose.resources.stringResource
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.rememberBrainHaptics
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import io.github.enricof64.eri.ui.theme.BrainTheme

/** Pure maths of the answer moment (unit-tested). */
object AnswerMoment {
    /** Fraction of the approval window left: 1 at the start, 0 at the deadline; an unknown window reads as full. */
    fun remainingFraction(remainingMs: Long, totalMs: Long): Float =
        if (totalMs <= 0L) 1f else (remainingMs.toFloat() / totalMs.toFloat()).coerceIn(0f, 1f)

    /** The «answer ready» state is announced once, when a streaming answer with text ends without an error. */
    fun shouldAnnounce(wasStreaming: Boolean, streaming: Boolean, hasText: Boolean, isError: Boolean): Boolean =
        wasStreaming && !streaming && hasText && !isError

    /** How long the announcement node stays in the tree (long enough for the screen reader to pick it up). */
    const val ANNOUNCE_MS = 4_000L

    /** Caret opacity at [phase] 0..1 of the soft pulse: between 0.35 and 1. */
    fun caretAlpha(phase: Float): Float = 0.35f + 0.65f * phase.coerceIn(0f, 1f)
}

/**
 * A soft trailing caret under a streaming answer. Purely visual (no semantics: TalkBack gets the finished text, never a
 * per-token update). Static under reduce-motion. When the stream ends the caret goes away and a tick haptic fires once.
 */
@Composable
fun StreamingCaret(streaming: Boolean, modifier: Modifier = Modifier) {
    val haptics = rememberBrainHaptics()
    var wasStreaming by remember { mutableStateOf(false) }
    LaunchedEffect(streaming) {
        if (wasStreaming && !streaming) haptics.tick()
        wasStreaming = streaming
    }
    if (!streaming) return
    val reduce = rememberReduceMotion()
    val phase = if (reduce) 1f else {
        val t = rememberInfiniteTransition(label = "caret")
        val p by t.animateFloat(0f, 1f, infiniteRepeatable(tween(700, easing = LinearEasing), RepeatMode.Reverse), label = "caretPhase")
        p
    }
    Box(modifier.padding(top = 4.dp).size(8.dp).alpha(AnswerMoment.caretAlpha(phase)).clip(CircleShape).background(BrainTheme.colors.t2))
}

/** The thin countdown ring of an approval card: the share of the window still open. */
@Composable
fun ApprovalCountdownRing(remainingMs: Long, totalMs: Long, modifier: Modifier = Modifier) {
    BrainRing(AnswerMoment.remainingFraction(remainingMs, totalMs), BrainTheme.colors.amber, modifier, size = 20.dp, stroke = 2.dp)
}

/**
 * A polite live region that tells TalkBack the answer is finished («Nova: answer ready») the moment a streaming answer ends.
 * Invisible (1 dp, no drawing), present for a few seconds, and silent when the answer was not seen streaming (history, scroll).
 */
@Composable
fun AnswerReadyAnnouncer(streaming: Boolean, hasText: Boolean, isError: Boolean, assistantName: String) {
    var wasStreaming by remember { mutableStateOf(streaming) }
    var announce by remember { mutableStateOf(false) }
    LaunchedEffect(streaming) {
        val fire = AnswerMoment.shouldAnnounce(wasStreaming, streaming, hasText, isError)
        wasStreaming = streaming
        if (fire) { announce = true; delay(AnswerMoment.ANNOUNCE_MS); announce = false }
    }
    if (!announce) return
    val text = stringResource(Res.string.answer_ready, io.github.enricof64.eri.shared.model.AssistantNames.isolate(assistantName))
    Box(Modifier.size(1.dp).semantics { liveRegion = LiveRegionMode.Polite; contentDescription = text })
}
