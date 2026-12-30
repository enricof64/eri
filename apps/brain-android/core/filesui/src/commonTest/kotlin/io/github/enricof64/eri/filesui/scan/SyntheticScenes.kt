// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.sin
import kotlin.math.sqrt

/** A generated picture of a sheet on a background, with the true corners. No real document is involved. */
class Scene(val image: PixelImage, val truth: Quad, val label: String)

/**
 * Generates test scenes: a sheet turned up to +-[maxTurnDeg] and given a perspective skew, with text-like bars on it, on a noisy,
 * unevenly lit background. [contrast] is how much brighter the sheet is than the table (levels 0..255).
 */
class SceneGenerator(seed: Long) {
    private var s = seed * 6364136223846793005L + 1442695040888963407L
    private fun next(): Double { s = s * 6364136223846793005L + 1442695040888963407L; return ((s ushr 11).toDouble() / (1L shl 53).toDouble()) }
    private fun range(a: Double, b: Double) = a + (b - a) * next()
    private fun gauss(): Double { val u = next().coerceAtLeast(1e-9); val v = next(); return sqrt(-2 * kotlin.math.ln(u)) * cos(2 * PI * v) }

    /**
     * [turnDeg] fixes the turn (otherwise a random one up to +-[maxTurnDeg]); [bgLevel] fixes the table brightness (otherwise 50..130);
     * [fit] shrinks the sheet about its centre until all four corners are inside the picture (a sheet turned 45 degrees would otherwise
     * be cut by the frame and the "truth" would lie outside it); [occludeCorner] covers one corner of the sheet with a table-coloured
     * blob (a thumb) of that radius as a fraction of the sheet's short side, without changing the true corners.
     */
    fun scene(w: Int = 640, h: Int = 480, contrast: Int = 90, noise: Double = 8.0, maxTurnDeg: Double = 25.0, skew: Double = 0.05, sheetFill: Double = 0.7,
              turnDeg: Double? = null, bgLevel: Double? = null, fit: Boolean = false, occludeCorner: Double = 0.0): Scene {
        val cx = w * range(0.45, 0.55); val cy = h * range(0.45, 0.55)
        val sw = w * sheetFill * range(0.8, 1.0) * 0.7; val sh = h * sheetFill * range(0.85, 1.0)
        val a = (turnDeg ?: range(-maxTurnDeg, maxTurnDeg)) * PI / 180
        var corners = listOf(-1 to -1, 1 to -1, 1 to 1, -1 to 1).map { (ux, uy) ->
            val x = ux * sw / 2 + range(-skew, skew) * w; val y = uy * sh / 2 + range(-skew, skew) * h
            Pt(cx + x * cos(a) - y * sin(a), cy + x * sin(a) + y * cos(a))
        }
        if (fit) {
            val m = 0.02
            val f = corners.minOf { p -> minOf(
                if (p.x > cx) (w * (1 - m) - cx) / (p.x - cx) else (cx - w * m) / (cx - p.x + 1e-9),
                if (p.y > cy) (h * (1 - m) - cy) / (p.y - cy) else (cy - h * m) / (cy - p.y + 1e-9)) }.coerceAtMost(1.0)
            corners = corners.map { Pt(cx + (it.x - cx) * f, cy + (it.y - cy) * f) }
        }
        val bg = bgLevel ?: range(50.0, 130.0); val paper = (bg + contrast).coerceAtMost(245.0)
        val blobAt = if (occludeCorner > 0) corners[(next() * 4).toInt().coerceIn(0, 3)] else corners[0]   // no draw unless asked: existing seeds keep their scenes
        val blobR = occludeCorner * minOf(sw, sh)
        val px = IntArray(w * h)
        val gradX = range(-0.25, 0.25); val gradY = range(-0.25, 0.25)
        val q = corners
        val bars = List(14) { range(0.12, 0.88) to range(0.15, 0.85) }   // text-like bars in sheet coordinates
        for (y in 0 until h) for (x in 0 until w) {
            val light = 1.0 + gradX * (x / w.toDouble() - 0.5) + gradY * (y / h.toDouble() - 0.5)
            var v = bg * light
            if (inside(q, x + 0.5, y + 0.5)) {
                v = paper * light
                val (u, t) = unmap(q, x + 0.5, y + 0.5)
                for ((bu, bt) in bars) if (abs(u - bu) < 0.18 && abs(t - bt) < 0.012) v = paper * 0.3 * light
                if (blobR > 0 && Pt(x + 0.5, y + 0.5).dist(blobAt) < blobR) v = bg * light
            }
            px[y * w + x] = clamp(v + gauss() * noise)
        }
        return Scene(PixelImage(w, h, px), Quad(Pt(q[0].x / w, q[0].y / h), Pt(q[1].x / w, q[1].y / h), Pt(q[2].x / w, q[2].y / h), Pt(q[3].x / w, q[3].y / h)),
            "contrast=$contrast noise=$noise turn<=$maxTurnDeg")
    }

    private fun clamp(v: Double): Int { val i = v.toInt().coerceIn(0, 255); return (0xFF shl 24) or (i shl 16) or (i shl 8) or i }

    private fun inside(q: List<Pt>, x: Double, y: Double): Boolean {
        var pos = 0; var neg = 0
        for (i in 0 until 4) {
            val a = q[i]; val b = q[(i + 1) % 4]
            val c = (b.x - a.x) * (y - a.y) - (b.y - a.y) * (x - a.x)
            if (c > 0) pos++ else neg++
        }
        return pos == 4 || neg == 4
    }

    /** Sheet coordinates (u across, t down, 0..1) of a point, by a few Newton steps of the bilinear map. */
    private fun unmap(q: List<Pt>, x: Double, y: Double): Pair<Double, Double> {
        var u = 0.5; var t = 0.5
        repeat(8) {
            fun px(u: Double, t: Double) = (1 - u) * (1 - t) * q[0].x + u * (1 - t) * q[1].x + u * t * q[2].x + (1 - u) * t * q[3].x
            fun py(u: Double, t: Double) = (1 - u) * (1 - t) * q[0].y + u * (1 - t) * q[1].y + u * t * q[2].y + (1 - u) * t * q[3].y
            val fx = px(u, t) - x; val fy = py(u, t) - y
            val e = 1e-4
            val dxu = (px(u + e, t) - px(u, t)) / e; val dxt = (px(u, t + e) - px(u, t)) / e
            val dyu = (py(u + e, t) - py(u, t)) / e; val dyt = (py(u, t + e) - py(u, t)) / e
            val det = dxu * dyt - dxt * dyu
            if (abs(det) < 1e-9) return u to t
            u -= (fx * dyt - fy * dxt) / det; t -= (dxu * fy - dyu * fx) / det
        }
        return u to t
    }
}

/** Mean corner distance between two quads as a fraction of the picture diagonal (aspect-aware). */
fun cornerError(a: Quad, b: Quad, w: Int, h: Int): Double {
    val diag = sqrt((w * w + h * h).toDouble())
    return a.points.zip(b.points).map { (p, r) -> Pt(p.x * w, p.y * h).dist(Pt(r.x * w, r.y * h)) }.average() / diag
}

/**
 * [cornerError] that does not care which corner is called "top-left": the smallest error over the four cyclic relabellings. A sheet
 * turned about 45 degrees has no top, so the detector's first corner may be any of its four; the page is the same.
 */
fun cornerErrorAnyLabel(a: Quad, truth: Quad, w: Int, h: Int): Double {
    val t = truth.points
    return (0 until 4).minOf { shift -> cornerError(a, Quad(t[shift % 4], t[(shift + 1) % 4], t[(shift + 2) % 4], t[(shift + 3) % 4]), w, h) }
}
