// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.Snackbar
import androidx.compose.material3.SnackbarData
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import io.github.enricof64.eri.ui.components.BrainRing
import io.github.enricof64.eri.ui.components.rememberReduceMotion
import io.github.enricof64.eri.ui.theme.BrainTheme
import io.github.enricof64.eri.ui.theme.Space

/**
 * The app's snackbar. While a sent message is inside its undo window ([window] = deadline and total length, in ms) a small ring empties
 * towards the moment it goes out; with reduce-motion it stays full and the text and the Undo button carry the meaning.
 */
@Composable
internal fun UndoSnackbar(data: SnackbarData, window: Pair<Long, Long>?, nowMs: () -> Long) {
    val colors = BrainTheme.colors
    val reduce = rememberReduceMotion()
    val label = data.visuals.actionLabel
    // only the Indefinite snackbar is the send one; the others last a few seconds and need no ring
    val sending = window != null && data.visuals.duration == androidx.compose.material3.SnackbarDuration.Indefinite
    Snackbar(
        modifier = Modifier.padding(Space.md),
        action = label?.let { l -> { TextButton(onClick = { data.performAction() }) { Text(l) } } },
    ) {
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(Space.sm)) {
            if (sending && window != null) {
                val left = remember(window) { Animatable(MailPolish.undoLeft(nowMs(), window.first, window.second)) }
                LaunchedEffect(window, reduce) {
                    if (reduce) left.snapTo(1f)
                    else left.animateTo(0f, tween(maxOf(window.first - nowMs(), 0L).toInt(), easing = LinearEasing))
                }
                BrainRing(left.value, colors.aqua, colors.line)
            }
            Text(data.visuals.message)
        }
    }
}
