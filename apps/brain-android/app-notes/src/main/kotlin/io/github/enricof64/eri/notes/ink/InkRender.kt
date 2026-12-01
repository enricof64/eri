// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes.ink

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import java.io.ByteArrayOutputStream

/**
 * Draws strokes with android.graphics: the same code for the live sheet (on
 * the editor's canvas), the cached layer of finished strokes and the PNG that
 * other clients show, so what is saved looks like what was drawn.
 */
class InkRender {

    private val pen = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
    }
    private val dot = Paint(Paint.ANTI_ALIAS_FLAG).apply { style = Paint.Style.FILL }
    private val path = Path()

    /** [strokes] on [canvas], sheet units × [scale] = pixels. One [InkRender] per thread (it reuses its paints). */
    fun draw(canvas: Canvas, strokes: List<InkStroke>, scale: Float) {
        for (s in strokes) stroke(canvas, s, scale)
    }

    fun stroke(canvas: Canvas, s: InkStroke, scale: Float) {
        val argb = InkPalette.argb(s.color) ?: 0xFF1C1C1E.toInt()
        val n = s.count
        if (n == 0) return
        if (n == 1) {
            dot.color = argb
            dot.alpha = if (s.inkTool == InkTool.HIGHLIGHTER) (255 * InkPalette.HIGHLIGHTER_ALPHA).toInt() else 255
            canvas.drawCircle(s.x(0) * scale, s.y(0) * scale, s.width(0) * scale / 2, dot)
            return
        }
        pen.color = argb
        if (s.inkTool == InkTool.HIGHLIGHTER) {
            // one path, one width, see-through: overlaps inside a stroke do not darken
            pen.alpha = (255 * InkPalette.HIGHLIGHTER_ALPHA).toInt()
            pen.strokeWidth = s.size * scale
            pen.strokeCap = Paint.Cap.SQUARE
            smooth(s, scale)
            canvas.drawPath(path, pen)
            pen.strokeCap = Paint.Cap.ROUND
            return
        }
        // pen: pressure changes the width along the stroke, piece by piece (midpoint quads, round caps)
        pen.alpha = 255
        var mx = s.x(0) * scale
        var my = s.y(0) * scale
        for (i in 1 until n) {
            val x0 = s.x(i - 1) * scale
            val y0 = s.y(i - 1) * scale
            val x1 = s.x(i) * scale
            val y1 = s.y(i) * scale
            val nx = (x0 + x1) / 2
            val ny = (y0 + y1) / 2
            path.reset()
            path.moveTo(mx, my)
            path.quadTo(x0, y0, nx, ny)
            if (i == n - 1) path.lineTo(x1, y1)
            pen.strokeWidth = (s.width(i - 1) + s.width(i)) / 2 * scale
            canvas.drawPath(path, pen)
            mx = nx
            my = ny
        }
    }

    /** The stroke's points as one smoothed path (midpoint quads). */
    private fun smooth(s: InkStroke, scale: Float) {
        path.reset()
        path.moveTo(s.x(0) * scale, s.y(0) * scale)
        for (i in 1 until s.count) {
            val x0 = s.x(i - 1) * scale
            val y0 = s.y(i - 1) * scale
            path.quadTo(x0, y0, (x0 + s.x(i) * scale) / 2, (y0 + s.y(i) * scale) / 2)
        }
        path.lineTo(s.x(s.count - 1) * scale, s.y(s.count - 1) * scale)
    }

    companion object {
        /** PNG width: 1.6 px per sheet unit (1600 px), sharp on a phone and small enough to sync. */
        const val PNG_SCALE = 1.6f

        /** The whole sheet on its paper, [scale] px per unit. */
        fun bitmap(doc: InkDoc, scale: Float): Bitmap {
            val w = (doc.width * scale).toInt().coerceAtLeast(1)
            val h = (doc.height * scale).toInt().coerceAtLeast(1)
            val bmp = Bitmap.createBitmap(w, h, Bitmap.Config.ARGB_8888)
            val c = Canvas(bmp)
            c.drawColor(InkPalette.argb(doc.background) ?: -1)
            InkRender().draw(c, doc.strokes, scale)
            return bmp
        }

        /** The PNG saved next to the note (what Nextcloud Notes and every other client shows). */
        fun png(doc: InkDoc): ByteArray {
            val bmp = bitmap(doc, PNG_SCALE)
            val out = ByteArrayOutputStream()
            bmp.compress(Bitmap.CompressFormat.PNG, 100, out)
            bmp.recycle()
            return out.toByteArray()
        }
    }
}
