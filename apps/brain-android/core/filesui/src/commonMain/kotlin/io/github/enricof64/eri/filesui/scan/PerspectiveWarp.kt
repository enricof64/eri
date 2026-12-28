// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.abs
import kotlin.math.max
import kotlin.math.roundToInt

/** Straightens a quadrilateral of a picture into an upright rectangle (a homography with bilinear sampling), in plain Kotlin. */
object PerspectiveWarp {
    const val MAX_SIDE = 2480

    /** The size of the straightened page: the longer of each pair of opposite sides, scaled so the long side is at most [maxSide]. */
    fun outputSize(q: Quad, srcW: Int, srcH: Int, maxSide: Int = MAX_SIDE): Pair<Int, Int> {
        fun d(a: Pt, b: Pt) = Pt(a.x * srcW, a.y * srcH).dist(Pt(b.x * srcW, b.y * srcH))
        val w = max(d(q.tl, q.tr), d(q.bl, q.br)); val h = max(d(q.tl, q.bl), d(q.tr, q.br))
        val long = max(w, h)
        val f = if (long > maxSide) maxSide / long else 1.0
        return max(1, (w * f).roundToInt()) to max(1, (h * f).roundToInt())
    }

    fun warp(src: PixelImage, q: Quad, maxSide: Int = MAX_SIDE): PixelImage {
        val (ow, oh) = outputSize(q, src.width, src.height, maxSide)
        val h = homography(
            doubleArrayOf(0.0, 0.0, ow.toDouble(), 0.0, ow.toDouble(), oh.toDouble(), 0.0, oh.toDouble()),
            doubleArrayOf(q.tl.x * src.width, q.tl.y * src.height, q.tr.x * src.width, q.tr.y * src.height,
                q.br.x * src.width, q.br.y * src.height, q.bl.x * src.width, q.bl.y * src.height),
        ) ?: return PixelImage(src.width, src.height, src.argb)
        val out = IntArray(ow * oh)
        val sw = src.width; val sh = src.height; val px = src.argb
        for (y in 0 until oh) {
            val v = y + 0.5
            for (x in 0 until ow) {
                val u = x + 0.5
                val den = h[6] * u + h[7] * v + 1.0
                val sx = (h[0] * u + h[1] * v + h[2]) / den - 0.5
                val sy = (h[3] * u + h[4] * v + h[5]) / den - 0.5
                out[y * ow + x] = bilinear(px, sw, sh, sx, sy)
            }
        }
        return PixelImage(ow, oh, out)
    }

    /** Solves the 3x3 matrix (8 numbers, the last is 1) that sends the four [from] points to the four [to] points; null if degenerate. */
    internal fun homography(from: DoubleArray, to: DoubleArray): DoubleArray? {
        val a = Array(8) { DoubleArray(9) }
        for (i in 0 until 4) {
            val x = from[2 * i]; val y = from[2 * i + 1]; val u = to[2 * i]; val v = to[2 * i + 1]
            a[2 * i] = doubleArrayOf(x, y, 1.0, 0.0, 0.0, 0.0, -u * x, -u * y, u)
            a[2 * i + 1] = doubleArrayOf(0.0, 0.0, 0.0, x, y, 1.0, -v * x, -v * y, v)
        }
        for (c in 0 until 8) {
            var p = c
            for (r in c + 1 until 8) if (abs(a[r][c]) > abs(a[p][c])) p = r
            if (abs(a[p][c]) < 1e-12) return null
            val t = a[c]; a[c] = a[p]; a[p] = t
            for (r in 0 until 8) {
                if (r == c) continue
                val f = a[r][c] / a[c][c]
                if (f == 0.0) continue
                for (k in c until 9) a[r][k] -= f * a[c][k]
            }
        }
        return DoubleArray(8) { a[it][8] / a[it][it] }
    }

    private fun bilinear(px: IntArray, w: Int, h: Int, x: Double, y: Double): Int {
        val xc = x.coerceIn(0.0, (w - 1).toDouble()); val yc = y.coerceIn(0.0, (h - 1).toDouble())
        val x0 = xc.toInt(); val y0 = yc.toInt()
        val x1 = if (x0 + 1 < w) x0 + 1 else x0; val y1 = if (y0 + 1 < h) y0 + 1 else y0
        val fx = xc - x0; val fy = yc - y0
        val p00 = px[y0 * w + x0]; val p10 = px[y0 * w + x1]; val p01 = px[y1 * w + x0]; val p11 = px[y1 * w + x1]
        var out = 0xFF shl 24
        var shift = 16
        while (shift >= 0) {
            val a = (p00 shr shift) and 0xFF; val b = (p10 shr shift) and 0xFF; val c = (p01 shr shift) and 0xFF; val d = (p11 shr shift) and 0xFF
            val top = a + (b - a) * fx; val bot = c + (d - c) * fx
            out = out or ((top + (bot - top) * fy + 0.5).toInt().coerceIn(0, 255) shl shift)
            shift -= 8
        }
        return out
    }
}
