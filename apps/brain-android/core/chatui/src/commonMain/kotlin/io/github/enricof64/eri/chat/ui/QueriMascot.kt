// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.layout.size
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import io.github.enricof64.eri.chat.code.QueriPixels

/** QuERI drawn cell by cell ([px] per cell): crisp, no bitmap. */
@Composable
fun QueriMascot(modifier: Modifier = Modifier, px: Dp = 3.dp) {
    val side = px * QueriPixels.SIZE
    Canvas(modifier.size(side).semantics { contentDescription = "QuERI" }) {
        val cell = size.width / QueriPixels.SIZE
        for (y in 0 until QueriPixels.SIZE) for (x in 0 until QueriPixels.SIZE) {
            val c = QueriPixels.color(x, y) ?: continue
            // a hair over one cell: no seams between squares at fractional densities
            drawRect(Color(c), Offset(x * cell, y * cell), Size(cell + 0.6f, cell + 0.6f))
        }
    }
}
