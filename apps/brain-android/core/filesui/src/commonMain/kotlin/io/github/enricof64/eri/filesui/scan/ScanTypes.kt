// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.abs
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min

/** A grey picture, one value 0..255 per pixel. Pure data: the scanner maths never touches `android.graphics`. */
class GrayImage(val width: Int, val height: Int, val data: IntArray) {
    init { require(width > 0 && height > 0 && data.size == width * height) { "bad gray image" } }
    fun at(x: Int, y: Int): Int = data[y * width + x]
}

/** A colour picture, one ARGB int per pixel (alpha ignored). */
class PixelImage(val width: Int, val height: Int, val argb: IntArray) {
    init { require(width > 0 && height > 0 && argb.size == width * height) { "bad pixel image" } }
}

data class Pt(val x: Double, val y: Double) {
    fun dist(o: Pt): Double = hypot(x - o.x, y - o.y)
}

/**
 * The four corners of a sheet, in the order top-left, top-right, bottom-right, bottom-left (clockwise on screen), as fractions
 * of the picture (0..1 on both axes), so the same quad fits a thumbnail and the full-size photo.
 */
data class Quad(val tl: Pt, val tr: Pt, val br: Pt, val bl: Pt) {
    val points: List<Pt> get() = listOf(tl, tr, br, bl)

    fun with(index: Int, p: Pt): Quad = when (index) {
        0 -> copy(tl = p)
        1 -> copy(tr = p)
        2 -> copy(br = p)
        else -> copy(bl = p)
    }

    fun clamped(): Quad = Quad(tl.c(), tr.c(), br.c(), bl.c())
    private fun Pt.c() = Pt(x.coerceIn(0.0, 1.0), y.coerceIn(0.0, 1.0))

    /** Shoelace area, in the same (fractional) units. */
    fun area(): Double {
        val p = points
        var s = 0.0
        for (i in 0 until 4) { val a = p[i]; val b = p[(i + 1) % 4]; s += a.x * b.y - b.x * a.y }
        return abs(s) / 2
    }

    /** True when the four corners make a convex, non-degenerate quadrilateral (a hand-dragged handle can cross over). */
    fun isConvex(): Boolean {
        val p = points
        var sign = 0
        for (i in 0 until 4) {
            val a = p[i]; val b = p[(i + 1) % 4]; val c = p[(i + 2) % 4]
            val cr = (b.x - a.x) * (c.y - b.y) - (b.y - a.y) * (c.x - b.x)
            if (abs(cr) < 1e-9) return false
            val s = if (cr > 0) 1 else -1
            if (sign == 0) sign = s else if (s != sign) return false
        }
        return true
    }

    /** The quad of the same picture turned 90 degrees clockwise (x' = 1 - y, y' = x), corners relabelled. */
    fun rotatedCw(): Quad {
        fun r(p: Pt) = Pt(1.0 - p.y, p.x)
        return Quad(tl = r(bl), tr = r(tl), br = r(tr), bl = r(br))
    }

    /** Largest distance between corresponding corners of two quads. */
    fun maxShift(o: Quad): Double = points.zip(o.points).maxOf { (a, b) -> max(abs(a.x - b.x), abs(a.y - b.y)) }

    fun lerp(o: Quad, t: Double): Quad {
        fun l(a: Pt, b: Pt) = Pt(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t)
        return Quad(l(tl, o.tl), l(tr, o.tr), l(br, o.br), l(bl, o.bl))
    }

    companion object {
        /** The whole picture, optionally pulled in by [inset] on each side: what a page gets when no edge was found. */
        fun fullFrame(inset: Double = 0.0): Quad {
            val i = inset.coerceIn(0.0, 0.4); val j = 1.0 - i
            return Quad(Pt(i, i), Pt(j, i), Pt(j, j), Pt(i, j))
        }
    }
}

/** Box-average shrink so the long side is at most [maxSide] (never enlarges). */
fun GrayImage.shrunk(maxSide: Int): GrayImage {
    val long = max(width, height)
    if (long <= maxSide) return this
    val f = long.toDouble() / maxSide
    val nw = max(1, (width / f).toInt()); val nh = max(1, (height / f).toInt())
    val out = IntArray(nw * nh)
    for (y in 0 until nh) {
        val y0 = (y * f).toInt(); val y1 = min(height, max(y0 + 1, ((y + 1) * f).toInt()))
        for (x in 0 until nw) {
            val x0 = (x * f).toInt(); val x1 = min(width, max(x0 + 1, ((x + 1) * f).toInt()))
            var s = 0; var n = 0
            for (yy in y0 until y1) { val row = yy * width; for (xx in x0 until x1) { s += data[row + xx]; n++ } }
            out[y * nw + x] = s / n
        }
    }
    return GrayImage(nw, nh, out)
}

fun PixelImage.toGray(): GrayImage {
    val out = IntArray(argb.size)
    for (i in argb.indices) out[i] = luma(argb[i])
    return GrayImage(width, height, out)
}

/** Rec. 601 luma of an ARGB int, 0..255 (integer maths). */
fun luma(p: Int): Int = (((p shr 16) and 0xFF) * 299 + ((p shr 8) and 0xFF) * 587 + (p and 0xFF) * 114) / 1000

/**
 * Turns the Y plane of a camera frame into a small upright grey picture: samples every [maxSide]-th pixel, then turns it
 * [rotationDegrees] (0, 90, 180, 270 = how far the sensor image must be turned clockwise to be upright).
 */
fun sampleLuma(plane: ByteArray, width: Int, height: Int, rowStride: Int, pixelStride: Int, rotationDegrees: Int, maxSide: Int): GrayImage {
    val step = max(1, (max(width, height) + maxSide - 1) / maxSide)
    val sw = width / step; val sh = height / step
    fun s(x: Int, y: Int): Int = plane[(y * step) * rowStride + (x * step) * pixelStride].toInt() and 0xFF
    val turns = ((rotationDegrees % 360) + 360) % 360 / 90
    val ow = if (turns % 2 == 0) sw else sh
    val oh = if (turns % 2 == 0) sh else sw
    val out = IntArray(ow * oh)
    for (y in 0 until oh) for (x in 0 until ow) {
        out[y * ow + x] = when (turns) {
            0 -> s(x, y)
            1 -> s(y, sh - 1 - x)
            2 -> s(sw - 1 - x, sh - 1 - y)
            else -> s(sw - 1 - y, x)
        }
    }
    return GrayImage(ow, oh, out)
}

/** Fires once the sheet outline has stayed put for [holdMs] (the auto-shutter); call [update] for every analysed frame. */
class StabilityTracker(private val holdMs: Long = 1100L, private val tolerance: Double = 0.025) {
    private var ref: Quad? = null
    private var since = 0L

    fun update(q: Quad?, nowMs: Long): Boolean {
        if (q == null) { ref = null; return false }
        val r = ref
        if (r == null || r.maxShift(q) > tolerance) { ref = q; since = nowMs; return false }
        if (nowMs - since >= holdMs) { ref = null; return true }
        return false
    }

    fun reset() { ref = null }
}
