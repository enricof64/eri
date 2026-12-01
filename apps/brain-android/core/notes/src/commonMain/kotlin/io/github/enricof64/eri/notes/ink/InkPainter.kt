// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ink

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Canvas
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.CanvasDrawScope
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.LayoutDirection

/**
 * Draws ink strokes with Compose (the common twin of Android's `InkRender`): the same code paints the live sheet and the
 * offscreen bitmap whose PNG every other Notes client shows, so what is saved looks like what was drawn.
 */
fun DrawScope.drawInkStrokes(strokes: List<InkStroke>, scale: Float) {
    for (s in strokes) drawInkStroke(s, scale)
}

fun DrawScope.drawInkStroke(s: InkStroke, scale: Float) {
    val n = s.count
    if (n == 0) return
    val base = Color(InkPalette.argb(s.color) ?: 0xFF1C1C1E.toInt())
    val highlighter = s.inkTool == InkTool.HIGHLIGHTER
    val color = if (highlighter) base.copy(alpha = InkPalette.HIGHLIGHTER_ALPHA) else base
    if (n == 1) {
        drawCircle(color, radius = s.width(0) * scale / 2, center = Offset(s.x(0) * scale, s.y(0) * scale))
        return
    }
    if (highlighter) {
        // one path, one width, see-through: overlaps inside a stroke do not darken
        val path = Path()
        path.moveTo(s.x(0) * scale, s.y(0) * scale)
        for (i in 1 until n) {
            val x0 = s.x(i - 1) * scale
            val y0 = s.y(i - 1) * scale
            path.quadraticTo(x0, y0, (x0 + s.x(i) * scale) / 2, (y0 + s.y(i) * scale) / 2)
        }
        path.lineTo(s.x(n - 1) * scale, s.y(n - 1) * scale)
        drawPath(path, color, style = Stroke(width = s.size * scale, cap = StrokeCap.Square, join = StrokeJoin.Round))
        return
    }
    // pen: pressure changes the width along the stroke, piece by piece (midpoint quads, round caps)
    var mx = s.x(0) * scale
    var my = s.y(0) * scale
    for (i in 1 until n) {
        val x0 = s.x(i - 1) * scale
        val y0 = s.y(i - 1) * scale
        val x1 = s.x(i) * scale
        val y1 = s.y(i) * scale
        val nx = (x0 + x1) / 2
        val ny = (y0 + y1) / 2
        val path = Path()
        path.moveTo(mx, my)
        path.quadraticTo(x0, y0, nx, ny)
        if (i == n - 1) path.lineTo(x1, y1)
        drawPath(path, color, style = Stroke(width = (s.width(i - 1) + s.width(i)) / 2 * scale, cap = StrokeCap.Round, join = StrokeJoin.Round))
        mx = nx
        my = ny
    }
}

/** The whole sheet on its paper, [scale] px per sheet unit (the PNG saved next to the note is [PNG_SCALE]). */
fun renderInkSheet(doc: InkDoc, scale: Float = PNG_SCALE): ImageBitmap {
    val w = (doc.width * scale).toInt().coerceAtLeast(1)
    val h = (doc.height * scale).toInt().coerceAtLeast(1)
    val bmp = ImageBitmap(w, h)
    CanvasDrawScope().draw(Density(1f), LayoutDirection.Ltr, Canvas(bmp), Size(w.toFloat(), h.toFloat())) {
        drawRect(Color(InkPalette.argb(doc.background) ?: -1))
        drawInkStrokes(doc.strokes, scale)
    }
    return bmp
}

/** 1.6 px per sheet unit (1600 px): sharp on a phone and small enough to sync (same as Android). */
const val PNG_SCALE = 1.6f
