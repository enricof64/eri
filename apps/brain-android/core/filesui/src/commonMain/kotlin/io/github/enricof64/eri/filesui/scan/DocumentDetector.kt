// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.abs
import kotlin.math.acos
import kotlin.math.max
import kotlin.math.min

/**
 * Something that finds the sheet in a picture. [detect] answers the four corners as fractions of the frame (see [Quad]), or null
 * when nothing convincing is found (the caller then offers the whole frame). Two implementations: [SobelDocumentDetector], plain
 * Kotlin that runs everywhere (JVM tests, desktop, iOS, phones without the native engine), and the OpenCV one in `androidMain`
 * (module `:core:scanengine`). The screens only ever talk to this interface; see [DocumentDetectors] for how one is chosen.
 */
interface DocumentDetector {
    /** Short label for logs and the quality report. */
    val name: String

    fun detect(frame: PixelImage): Quad?
}

/**
 * [primary] answers; when it throws (the native library missing or failing on this phone), [fallback] answers instead. A null
 * answer from [primary] is an answer, not a failure: it is not second-guessed by the weaker detector.
 */
class FallbackDocumentDetector(private val primary: DocumentDetector, private val fallback: DocumentDetector) : DocumentDetector {
    override val name: String get() = "${primary.name}+${fallback.name}"

    override fun detect(frame: PixelImage): Quad? = try { primary.detect(frame) } catch (_: Throwable) { fallback.detect(frame) }
}

/** The detector the screens use. A platform may install a better one at start-up; until then the pure-Kotlin one answers. */
object DocumentDetectors {
    private var installed: DocumentDetector? = null

    /** The pure-Kotlin detector: always there, the reference for the tests. */
    val pure: DocumentDetector get() = SobelDocumentDetector

    fun install(detector: DocumentDetector?) { installed = detector }

    fun current(): DocumentDetector = installed ?: SobelDocumentDetector
}

/**
 * The pure-Kotlin detector. Finds the sheet in a picture, on-device and without any library: shrink, grey, blur, Sobel gradient, thin the ridges,
 * keep the strong ones (the threshold follows the picture's own noise), group them into connected edge sets, take the
 * convex hull of each set, cut it down to the largest quadrilateral and score it by how much of its outline is really backed
 * by edge pixels. The best-scoring quad wins; when nothing convincing is found the answer is null (the caller then
 * offers the whole frame). No part of this allocates more than a few small arrays of the shrunk picture.
 */
object SobelDocumentDetector : DocumentDetector {
    const val WORK_SIDE = 320
    private const val MIN_AREA = 0.08
    private const val MAX_AREA = 0.995

    override val name: String get() = "sobel"

    override fun detect(frame: PixelImage): Quad? = detect(frame.toGray())

    fun detect(src: GrayImage): Quad? {
        val g = src.shrunk(WORK_SIDE)
        val w = g.width; val h = g.height
        if (w < 24 || h < 24) return null
        val sm = boxBlur(boxBlur(g.data, w, h, 2), w, h, 1)
        val mask = edgeMask(sm, w, h)
        val near = dilate(dilate(mask, w, h), w, h)           // for outline support: edges within 2 px
        val joined = dilate(mask, w, h)                       // closes 1-px gaps before grouping
        val comps = components(joined, w, h).sortedByDescending { it.count }.take(6)
        var best: Quad? = null
        var bestScore = 0.0
        for (c in comps) {
            if (c.count < max(30, (w + h) / 6)) continue
            val hull = Visvalingam.simplify(convexHull(c.extremes(w, h)), 40)
            if (hull.size < 4) continue
            val q = largestQuad(hull) ?: continue
            val norm = Quad(Pt((q[0].x + 0.5) / w, (q[0].y + 0.5) / h), Pt((q[1].x + 0.5) / w, (q[1].y + 0.5) / h),
                Pt((q[2].x + 0.5) / w, (q[2].y + 0.5) / h), Pt((q[3].x + 0.5) / w, (q[3].y + 0.5) / h)).clamped()
            val ar = norm.area()
            if (ar < MIN_AREA || ar > MAX_AREA || !plausible(norm, w, h)) continue
            val sup = support(norm, near, w, h)
            if (sup == null) continue
            val score = ar * sup * sup
            if (score > bestScore) { bestScore = score; best = norm }
        }
        return best
    }

    // ---- steps (internal for tests) ----

    internal fun boxBlur(a: IntArray, w: Int, h: Int, r: Int): IntArray {
        val tmp = IntArray(a.size); val out = IntArray(a.size)
        val n = 2 * r + 1
        for (y in 0 until h) {
            val row = y * w
            var s = 0
            for (k in -r..r) s += a[row + k.coerceIn(0, w - 1)]
            for (x in 0 until w) {
                tmp[row + x] = s / n
                s += a[row + (x + r + 1).coerceAtMost(w - 1)] - a[row + (x - r).coerceAtLeast(0)]
            }
        }
        for (x in 0 until w) {
            var s = 0
            for (k in -r..r) s += tmp[k.coerceIn(0, h - 1) * w + x]
            for (y in 0 until h) {
                out[y * w + x] = s / n
                s += tmp[(y + r + 1).coerceAtMost(h - 1) * w + x] - tmp[(y - r).coerceAtLeast(0) * w + x]
            }
        }
        return out
    }

    internal fun edgeMask(p: IntArray, w: Int, h: Int): BooleanArray {
        val gx = IntArray(w * h); val gy = IntArray(w * h); val mag = IntArray(w * h)
        for (y in 1 until h - 1) for (x in 1 until w - 1) {
            val i = y * w + x
            val a = p[i - w - 1]; val b = p[i - w]; val c = p[i - w + 1]
            val d = p[i - 1]; val f = p[i + 1]
            val g = p[i + w - 1]; val hh = p[i + w]; val k = p[i + w + 1]
            val sx = (c + 2 * f + k) - (a + 2 * d + g)
            val sy = (g + 2 * hh + k) - (a + 2 * b + c)
            gx[i] = sx; gy[i] = sy; mag[i] = abs(sx) + abs(sy)
        }
        // the threshold follows the picture's noise: 5x the median gradient, never below a 12-level step
        val hist = IntArray(2100)
        for (m in mag) hist[min(m, 2099)]++
        var acc = 0; var median = 0
        for (v in hist.indices) { acc += hist[v]; if (acc * 2 >= mag.size) { median = v; break } }
        val thr = max(48, 5 * median)
        val out = BooleanArray(w * h)
        for (y in 1 until h - 1) for (x in 1 until w - 1) {
            val i = y * w + x
            val m = mag[i]
            if (m < thr) continue
            val keep = if (abs(gx[i]) >= abs(gy[i])) m >= mag[i - 1] && m > mag[i + 1] else m >= mag[i - w] && m > mag[i + w]
            if (keep) out[i] = true
        }
        return out
    }

    internal fun dilate(m: BooleanArray, w: Int, h: Int): BooleanArray {
        val tmp = BooleanArray(m.size); val out = BooleanArray(m.size)
        for (y in 0 until h) for (x in 0 until w) {
            val i = y * w + x
            tmp[i] = m[i] || (x > 0 && m[i - 1]) || (x < w - 1 && m[i + 1])
        }
        for (y in 0 until h) for (x in 0 until w) {
            val i = y * w + x
            out[i] = tmp[i] || (y > 0 && tmp[i - w]) || (y < h - 1 && tmp[i + w])
        }
        return out
    }

    internal class Component(val count: Int, val minX: IntArray, val maxX: IntArray, val minY: IntArray, val maxY: IntArray) {
        /** Row and column extremes: enough points to get the same hull as all the pixels. */
        fun extremes(w: Int, h: Int): List<Pt> {
            val pts = ArrayList<Pt>()
            for (y in 0 until h) if (minX[y] <= maxX[y]) { pts.add(Pt(minX[y].toDouble(), y.toDouble())); pts.add(Pt(maxX[y].toDouble(), y.toDouble())) }
            for (x in 0 until w) if (minY[x] <= maxY[x]) { pts.add(Pt(x.toDouble(), minY[x].toDouble())); pts.add(Pt(x.toDouble(), maxY[x].toDouble())) }
            return pts
        }
    }

    internal fun components(m: BooleanArray, w: Int, h: Int): List<Component> {
        val seen = BooleanArray(m.size)
        val stack = IntArray(m.size)
        val out = ArrayList<Component>()
        for (start in m.indices) {
            if (!m[start] || seen[start]) continue
            val minX = IntArray(h) { Int.MAX_VALUE }; val maxX = IntArray(h) { -1 }
            val minY = IntArray(w) { Int.MAX_VALUE }; val maxY = IntArray(w) { -1 }
            var sp = 0; var count = 0
            stack[sp++] = start; seen[start] = true
            while (sp > 0) {
                val i = stack[--sp]
                val x = i % w; val y = i / w
                count++
                if (x < minX[y]) minX[y] = x
                if (x > maxX[y]) maxX[y] = x
                if (y < minY[x]) minY[x] = y
                if (y > maxY[x]) maxY[x] = y
                for (dy in -1..1) for (dx in -1..1) {
                    if (dx == 0 && dy == 0) continue
                    val nx = x + dx; val ny = y + dy
                    if (nx < 0 || ny < 0 || nx >= w || ny >= h) continue
                    val j = ny * w + nx
                    if (m[j] && !seen[j]) { seen[j] = true; stack[sp++] = j }
                }
            }
            out.add(Component(count, minX, maxX, minY, maxY))
        }
        return out
    }

    /** Andrew's monotone chain; result is in a consistent winding. */
    internal fun convexHull(points: List<Pt>): List<Pt> {
        val pts = points.distinct().sortedWith(compareBy({ it.x }, { it.y }))
        if (pts.size < 3) return pts
        fun cross(o: Pt, a: Pt, b: Pt) = (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x)
        val lower = ArrayList<Pt>()
        for (p in pts) { while (lower.size >= 2 && cross(lower[lower.size - 2], lower[lower.size - 1], p) <= 0) lower.removeAt(lower.size - 1); lower.add(p) }
        val upper = ArrayList<Pt>()
        for (p in pts.asReversed()) { while (upper.size >= 2 && cross(upper[upper.size - 2], upper[upper.size - 1], p) <= 0) upper.removeAt(upper.size - 1); upper.add(p) }
        lower.removeAt(lower.size - 1); upper.removeAt(upper.size - 1)
        return lower + upper
    }

    /** The four hull vertices with the largest area, ordered top-left, top-right, bottom-right, bottom-left (in pixels). */
    internal fun largestQuad(hull: List<Pt>): List<Pt>? {
        val n = hull.size
        if (n < 4) return null
        fun tri(a: Pt, b: Pt, c: Pt) = abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)) / 2
        var best = -1.0; var bi = 0; var bj = 0; var bk = 0; var bl = 0
        for (i in 0 until n) for (k in i + 2 until n) {
            var m1 = -1.0; var j1 = -1
            for (j in i + 1 until k) { val a = tri(hull[i], hull[j], hull[k]); if (a > m1) { m1 = a; j1 = j } }
            var m2 = -1.0; var l1 = -1
            for (l in k + 1 until n + i) { val ll = l % n; val a = tri(hull[k], hull[ll], hull[i]); if (a > m2) { m2 = a; l1 = ll } }
            if (j1 < 0 || l1 < 0) continue
            if (m1 + m2 > best) { best = m1 + m2; bi = i; bj = j1; bk = k; bl = l1 }
        }
        if (best <= 0) return null
        var q = listOf(hull[bi], hull[bj], hull[bk], hull[bl])
        var s = 0.0
        for (i in 0 until 4) { val a = q[i]; val b = q[(i + 1) % 4]; s += a.x * b.y - b.x * a.y }
        if (s < 0) q = q.reversed()                        // make it clockwise on screen (y down)
        val start = q.indices.minByOrNull { q[it].x + q[it].y } ?: 0
        return List(4) { q[(start + it) % 4] }
    }

    private fun plausible(q: Quad, w: Int, h: Int): Boolean {
        if (!q.isConvex()) return false
        val p = q.points
        val side = max(w, h).toDouble()
        for (i in 0 until 4) {
            val a = p[i]; val b = p[(i + 1) % 4]; val c = p[(i + 3) % 4]
            val v1x = (b.x - a.x) * w; val v1y = (b.y - a.y) * h
            val v2x = (c.x - a.x) * w; val v2y = (c.y - a.y) * h
            val l1 = kotlin.math.hypot(v1x, v1y); val l2 = kotlin.math.hypot(v2x, v2y)
            if (l1 < 0.12 * side || l2 < 0.12 * side) return false
            val ang = acos(((v1x * v2x + v1y * v2y) / (l1 * l2)).coerceIn(-1.0, 1.0)) * 180 / kotlin.math.PI
            if (ang < 40 || ang > 140) return false
        }
        return true
    }

    /** Mean fraction of the outline backed by edge pixels, or null if any side is mostly unsupported. Frame borders count as backed. */
    private fun support(q: Quad, near: BooleanArray, w: Int, h: Int): Double? {
        val p = q.points
        var total = 0.0
        for (i in 0 until 4) {
            val a = p[i]; val b = p[(i + 1) % 4]
            val len = kotlin.math.hypot((b.x - a.x) * w, (b.y - a.y) * h)
            val n = max(8, (len / 2).toInt())
            var hit = 0
            for (s in 0..n) {
                val t = s.toDouble() / n
                val x = ((a.x + (b.x - a.x) * t) * w).toInt().coerceIn(0, w - 1)
                val y = ((a.y + (b.y - a.y) * t) * h).toInt().coerceIn(0, h - 1)
                if (x <= 3 || y <= 3 || x >= w - 4 || y >= h - 4 || near[y * w + x]) hit++
            }
            val f = hit.toDouble() / (n + 1)
            if (f < 0.5) return null
            total += f
        }
        val mean = total / 4
        return if (mean < 0.65) null else mean
    }
}

/** Removes the vertices that change the shape least until [target] remain (on a convex polygon the result stays convex). */
internal object Visvalingam {
    fun simplify(poly: List<Pt>, target: Int): List<Pt> {
        val pts = poly.toMutableList()
        fun area(i: Int): Double {
            val a = pts[(i + pts.size - 1) % pts.size]; val b = pts[i]; val c = pts[(i + 1) % pts.size]
            return abs((b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y)) / 2
        }
        while (pts.size > target) {
            var bi = 0; var ba = Double.MAX_VALUE
            for (i in pts.indices) { val a = area(i); if (a < ba) { ba = a; bi = i } }
            pts.removeAt(bi)
        }
        return pts
    }
}
