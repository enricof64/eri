// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.gestures.waitForUpOrCancellation
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.input.pointer.PointerEventTimeoutCancellationException
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.onLongClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.ui.theme.OrbAccent
import kotlinx.coroutines.withTimeout

/** Hold time of the nav orb before it counts as «talk to ERI» (ms): the same 450 as Android's shell. */
const val NAV_ORB_LONG_PRESS_MS = 450L

/**
 * The orb of the nav bar as a button (the common twin of Android's `NavOrb` in `HomeScreen`, for the iOS shell): tap → [onTap],
 * hold → [onLongPress] with a haptic tick (the system's long-press haptic on Android). A finger on it swells the core (press), no pull
 * and no ripples: it is a button, not the interactive hero. [bias] is the time-of-day colour bias (`TimeOfDay.bias`).
 */
@Composable
fun NavOrb(
    visuals: VoiceVisuals,
    onTap: () -> Unit,
    onLongPress: () -> Unit,
    modifier: Modifier = Modifier,
    size: Int = 84,
    bias: OrbAccent? = null,
    description: String = "ERI",
    tapLabel: String? = null,
    longPressLabel: String? = null,
) {
    val tap by rememberUpdatedState(onTap)
    val long by rememberUpdatedState(onLongPress)
    val tick = rememberLongPressTick()
    VoiceOrb(
        visuals,
        size = size.dp,
        style = OrbStyle.Nav.copy(bias = bias),
        modifier = modifier
            .clip(CircleShape)
            .semantics {
                role = Role.Button
                contentDescription = description
                onClick(tapLabel) { tap(); true }
                onLongClick(longPressLabel) { long(); true }
            }
            .pointerInput(visuals) {
                awaitEachGesture {
                    awaitFirstDown()
                    visuals.pressDown(withRipple = false)
                    try {
                        var held = false
                        val up = try {
                            withTimeout(NAV_ORB_LONG_PRESS_MS) { waitForUpOrCancellation() }
                        } catch (_: PointerEventTimeoutCancellationException) {
                            held = true
                            null
                        }
                        if (held) {
                            // still held after 450 ms: talk
                            tick()
                            long()
                            waitForUpOrCancellation()?.consume()
                        } else if (up != null) {
                            up.consume()
                            tap()
                        }
                    } finally {
                        visuals.release()
                    }
                }
            },
    )
}
