// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.max
import kotlin.math.min

/**
 * Pure maths of the corner editor's two precision aids: the magnifier (loupe) shown while a corner is dragged, and the arrow
 * buttons that move one corner by a fixed number of photo pixels (the way to place a corner exactly without a finger, and the
 * only way with a screen reader). Nothing here touches the screen.
 */
object CornerAdjust {
    /** A fine arrow press moves a corner by this many pixels of the photo. */
    const val FINE_PX = 1.0

    /** A coarse arrow press moves a corner by this many pixels of the photo. */
    const val COARSE_PX = 10.0

    /** How many times larger than the editor's own view the loupe shows the picture. */
    const val ZOOM = 3.0

    /** Which corner an arrow press moves: 0..3 = TL, TR, BR, BL. */
    enum class Dir(val dx: Int, val dy: Int) { LEFT(-1, 0), RIGHT(1, 0), UP(0, -1), DOWN(0, 1) }

    /**
     * [q] with corner [index] moved by [steps] x [stepPx] photo pixels towards [dir]. [photoW] x [photoH] is the size of the upright
     * photo in pixels. The corner stays inside the photo; when the move would make the outline concave or flip it, [q] is returned
     * unchanged (the caller can tell by comparing).
     */
    fun nudged(q: Quad, index: Int, dir: Dir, stepPx: Double, photoW: Int, photoH: Int, steps: Int = 1): Quad {
        if (index !in 0..3 || photoW <= 0 || photoH <= 0) return q
        val p = q.points[index]
        val moved = Pt(
            (p.x + dir.dx * stepPx * steps / photoW).coerceIn(0.0, 1.0),
            (p.y + dir.dy * stepPx * steps / photoH).coerceIn(0.0, 1.0),
        )
        val out = q.with(index, moved)
        return if (out.isConvex()) out else q
    }

    /**
     * The square of the displayed picture the loupe shows: a window of [sideBitmapPx] pixels of the bitmap centred on [center]
     * (fractions of the picture), slid back inside the bitmap when the corner is near an edge so the loupe never shows blank space.
     * [crossX] and [crossY] say where the corner falls inside the window (0..1), i.e. where the crosshair goes.
     */
    class Window(val left: Int, val top: Int, val side: Int, val crossX: Float, val crossY: Float)

    fun window(center: Pt, bitmapW: Int, bitmapH: Int, sideBitmapPx: Int): Window? {
        if (bitmapW <= 0 || bitmapH <= 0 || sideBitmapPx <= 0) return null
        val side = min(sideBitmapPx, min(bitmapW, bitmapH))
        val cx = center.x * bitmapW; val cy = center.y * bitmapH
        val left = (cx - side / 2.0).toInt().coerceIn(0, max(0, bitmapW - side))
        val top = (cy - side / 2.0).toInt().coerceIn(0, max(0, bitmapH - side))
        return Window(left, top, side, ((cx - left) / side).toFloat().coerceIn(0f, 1f), ((cy - top) / side).toFloat().coerceIn(0f, 1f))
    }

    /** True when the loupe should sit at the bottom of the editor: the corner being dragged is in the upper part, where the loupe would cover it. */
    fun loupeAtBottom(cornerY: Double): Boolean = cornerY < 0.38
}
