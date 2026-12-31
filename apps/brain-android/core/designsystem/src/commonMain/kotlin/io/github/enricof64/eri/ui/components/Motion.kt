// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.EnterTransition
import androidx.compose.animation.ExitTransition
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInHorizontally
import androidx.compose.animation.slideOutHorizontally
import androidx.compose.foundation.lazy.LazyItemScope
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.Dur
import io.github.enricof64.eri.ui.theme.Motion

/**
 * The reduce-motion switch every animation reads. `null` (the default) means «ask the system»
 * ([reducedMotion]); a screen test or a preview may provide `true`/`false` to pin it.
 */
val LocalReduceMotion = compositionLocalOf<Boolean?> { null }

/** True when animations must be off: durations become 0 and infinite transitions stand still. */
@Composable
fun rememberReduceMotion(): Boolean = LocalReduceMotion.current ?: remember { reducedMotion() }

/**
 * The motion spec of the apps, as values. Every function takes [reduce] (from [rememberReduceMotion]);
 * when it is set the duration is 0, so the change still happens but nothing travels.
 */
object BrainMotion {
    /** Distance a pushed screen travels on the x axis while it fades in. */
    val PushTravel = 24.dp
    const val PUSH_ENTER_MS = Dur.BASE
    const val PUSH_EXIT_MS = 200
    /** Loading → content crossfade. */
    const val SWAP_MS = 180
    const val ITEM_FADE_MS = 120

    fun ms(base: Int, reduce: Boolean): Int = if (reduce) 0 else base

    /** Push screen (thread, detail, settings): slide-x 24 dp + fade, 250 ms, EmphasizedDecelerate. */
    fun pushEnter(travelPx: Int, reduce: Boolean): EnterTransition {
        val d = ms(PUSH_ENTER_MS, reduce)
        return fadeIn(tween(d, easing = Motion.EmphasizedDecelerate)) +
            slideInHorizontally(tween(d, easing = Motion.EmphasizedDecelerate)) { if (reduce) 0 else travelPx }
    }

    /** Leaving the pushed screen: 200 ms, Emphasized. */
    fun pushExit(travelPx: Int, reduce: Boolean): ExitTransition {
        val d = ms(PUSH_EXIT_MS, reduce)
        return fadeOut(tween(d, easing = Motion.Emphasized)) +
            slideOutHorizontally(tween(d, easing = Motion.Emphasized)) { if (reduce) 0 else travelPx }
    }
}

/**
 * An overlay screen (today an instant `if (x) Screen()`) that arrives with the push spec of [BrainMotion].
 * Back/predictive-back progress is left to the host; this only replaces the pop-in.
 */
@Composable
fun BrainPushVisibility(visible: Boolean, modifier: Modifier = Modifier, content: @Composable () -> Unit) {
    val reduce = rememberReduceMotion()
    val travel = with(LocalDensity.current) { BrainMotion.PushTravel.roundToPx() }
    AnimatedVisibility(
        visible = visible,
        modifier = modifier,
        enter = BrainMotion.pushEnter(travel, reduce),
        exit = BrainMotion.pushExit(travel, reduce),
    ) { content() }
}

/**
 * List changes (archive, pin, new row): fade in 120 ms, placement with [Motion.soft]. Under reduce-motion
 * rows still reorder, instantly. Rows must have stable keys for this to work.
 */
@Composable
fun LazyItemScope.brainAnimateItem(): Modifier {
    val reduce = rememberReduceMotion()
    return if (reduce) Modifier else Modifier.animateItem(
        fadeInSpec = tween(BrainMotion.ITEM_FADE_MS),
        placementSpec = Motion.soft(),
        fadeOutSpec = tween(BrainMotion.ITEM_FADE_MS),
    )
}

/** Kinds of feedback the apps use, and when. */
enum class BrainHapticKind {
    /** A swipe crosses its threshold, or a segmented control changes. */
    Tick,
    /** Send, archive, upload done. */
    Confirm,
    /** Selection starts. */
    LongPress,
    /** A write is refused. */
    Reject,
}

/** Haptics that follow the system touch-feedback setting (a user who turned it off feels nothing). */
class BrainHaptics internal constructor(private val fire: (BrainHapticKind) -> Unit) {
    fun tick() = fire(BrainHapticKind.Tick)
    fun confirm() = fire(BrainHapticKind.Confirm)
    fun longPress() = fire(BrainHapticKind.LongPress)
    fun reject() = fire(BrainHapticKind.Reject)
}

@Composable
internal expect fun rememberHapticPerformer(): (BrainHapticKind) -> Unit

@Composable
fun rememberBrainHaptics(): BrainHaptics {
    val perform = rememberHapticPerformer()
    return remember(perform) { BrainHaptics(perform) }
}
