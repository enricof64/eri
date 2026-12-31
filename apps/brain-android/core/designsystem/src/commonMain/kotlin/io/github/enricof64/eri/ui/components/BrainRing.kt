// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.ui.components

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp

/** A thin progress ring: a faint [track] and an arc of [progress] (0..1) starting at 12 o'clock. Decorative: the text beside it says what it means. */
@Composable
fun BrainRing(progress: Float, color: Color, track: Color, modifier: Modifier = Modifier, size: Dp = 20.dp, stroke: Dp = 2.5.dp) {
    Canvas(modifier.size(size)) {
        val w = stroke.toPx()
        val inset = w / 2
        val box = Size(this.size.width - w, this.size.height - w)
        drawArc(track, 0f, 360f, false, Offset(inset, inset), box, style = Stroke(w))
        drawArc(color, -90f, 360f * progress.coerceIn(0f, 1f), false, Offset(inset, inset), box, style = Stroke(w, cap = StrokeCap.Round))
    }
}
