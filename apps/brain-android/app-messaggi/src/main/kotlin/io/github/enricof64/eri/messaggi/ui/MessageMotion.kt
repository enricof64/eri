// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.Dur
import io.github.enricof64.eri.ui.theme.Motion

/** A message counts as «just arrived» (and gets the rise) for this long after its timestamp. */
internal const val ARRIVAL_WINDOW_MILLIS = 4_000L

/** True when a bubble with [timestampMillis] should rise in: it is fresh, so it is not a page of history. */
internal fun isFreshArrival(timestampMillis: Long, nowMillis: Long): Boolean =
    nowMillis - timestampMillis in 0..ARRIVAL_WINDOW_MILLIS

/**
 * Send/arrival micro-motion: the bubble rises 8 dp while it fades in, over [Dur.FAST]. Does nothing when
 * [enabled] is false (history, or reduce-motion), so the bubble simply appears.
 */
@Composable
internal fun Modifier.riseOnArrival(enabled: Boolean): Modifier {
    if (!enabled) return this
    val progress = remember { Animatable(0f) }
    LaunchedEffect(Unit) { progress.animateTo(1f, tween(Dur.FAST, easing = Motion.EmphasizedDecelerate)) }
    val rise = with(LocalDensity.current) { 8.dp.toPx() }
    return graphicsLayer {
        alpha = progress.value
        translationY = (1f - progress.value) * rise
    }
}

/** Reaction pop: scale 0.8 to 1 with the soft spring each time [key] changes after the first composition. */
@Composable
internal fun Modifier.reactionPop(key: Any, reduce: Boolean): Modifier {
    val scale = remember { Animatable(1f) }
    val first = remember { booleanArrayOf(true) }
    LaunchedEffect(key) {
        if (first[0]) { first[0] = false; return@LaunchedEffect }
        if (reduce) return@LaunchedEffect
        scale.snapTo(0.8f)
        scale.animateTo(1f, Motion.soft())
    }
    return graphicsLayer { scaleX = scale.value; scaleY = scale.value }
}
