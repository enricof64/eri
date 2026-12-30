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
    private const val MIN_STEP = 48
    private const val MERGE_DEG = 10.0
    private const val SENSITIVE_MIN_STEP = 24

    override val name: String get() = "sobel"

    override fun detect(frame: PixelImage): Quad? = detect(frame.toGray())

    /** One scored candidate: the quad, its area and how much of its outline edges back. [score] = area x support squared. */
    internal class Candidate(val quad: Quad, val area: Double, val support: Double) { val score: Double get() = area * support * support }

    fun detect(src: GrayImage): Quad? {
        val g = src.shrunk(WORK_SIDE)
        if (g.width < 24 || g.height < 24) return null
        // First the normal pass. Only when it finds nothing is a second, more sensitive one tried (a sheet almost as light as the table
        // has edges of a few grey levels that the normal threshold calls noise); the support test still has to pass, so a picture of
        // pure noise stays empty.
        return candidates(g, MIN_STEP, 5, 1, false).maxByOrNull { it.score }?.quad
            ?: candidates(g, SENSITIVE_MIN_STEP, 3, 3, true).maxByOrNull { it.score }?.quad
    }

    /**
     * Every quad found in [g] (already at most [WORK_SIDE]) that passes the shape and support tests, for edge threshold
     * `max(minStep, medianFactor x median gradient)`. Edge pixels are joined into one group when closer than about 2 x [joinSteps] pixels;
     * with [tightHull] the hull is taken over the real edge pixels only, not the grown ones (a wider join would otherwise inflate it).
     */
    internal fun candidates(g: GrayImage, minStep: Int, medianFactor: Int, joinSteps: Int, tightHull: Boolean): List<Candidate> {
        val w = g.width; val h = g.height
        val sm = boxBlur(boxBlur(g.data, w, h, 2), w, h, 1)
        val mask = edgeMask(sm, w, h, minStep, medianFactor)
        val near = dilate(dilate(mask, w, h), w, h)           // for outline support: edges within 2 px
        var joined = mask                                     // grown to close gaps before grouping
        repeat(joinSteps) { joined = dilate(joined, w, h) }
        val comps = components(joined, w, h, if (tightHull) mask else null).sortedByDescending { it.count }.take(6)
        val out = ArrayList<Candidate>()
        for (c in comps) {
            if (c.count < max(30, (w + h) / 6)) continue
            val hull = Visvalingam.simplify(convexHull(c.extremes(w, h)), 40)
            if (hull.size < 4) continue
            // Two readings of the same outline: the four hull vertices that enclose the most area (a clean sheet: the most accurate), and
            // the four longest sides extended until they meet. The second is the answer only when the first does not hold up: a thumb
            // over one corner chamfers the hull there, the vertex quad then has a side across the gap that no edge backs, and the
            // extended sides put the hidden corner back where they cross.
            val largest = largestQuad(hull)?.let { toQuad(it, w, h, strict = false) }?.let { score(it, near, w, h) }
            val best = largest ?: sidesQuad(hull)?.let { toQuad(it, w, h, strict = true) }?.let { score(it, near, w, h) }
            if (best != null) out.add(best)
        }
        return out
    }

    private fun toQuad(q: List<Pt>, w: Int, h: Int, strict: Boolean): Quad? {
        // strict: a corner found far outside the picture means the lines met somewhere meaningless, not at a corner
        if (strict && q.any { it.x < -0.03 * w || it.x > 1.03 * w || it.y < -0.03 * h || it.y > 1.03 * h }) return null
        return Quad(Pt((q[0].x + 0.5) / w, (q[0].y + 0.5) / h), Pt((q[1].x + 0.5) / w, (q[1].y + 0.5) / h),
            Pt((q[2].x + 0.5) / w, (q[2].y + 0.5) / h), Pt((q[3].x + 0.5) / w, (q[3].y + 0.5) / h)).clamped()
    }

    private fun score(norm: Quad, near: BooleanArray, w: Int, h: Int): Candidate? {
        val ar = norm.area()
        if (ar < MIN_AREA || ar > MAX_AREA || !plausible(norm, w, h)) return null
        val sup = support(norm, near, w, h) ?: return null
        return Candidate(norm, ar, sup)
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

    internal fun edgeMask(p: IntArray, w: Int, h: Int, minStep: Int = MIN_STEP, medianFactor: Int = 5): BooleanArray {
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
        // the threshold follows the picture's noise: [medianFactor] x the median gradient, never below [minStep] (a 12-level step for 48)
        val hist = IntArray(2100)
        for (m in mag) hist[min(m, 2099)]++
        var acc = 0; var median = 0
        for (v in hist.indices) { acc += hist[v]; if (acc * 2 >= mag.size) { median = v; break } }
        val thr = max(minStep, medianFactor * median)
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

    /** Groups the set pixels of [m] (8-connected). With [keep], only pixels set in [keep] count towards a group's size and extremes (the rest only connect). */
    internal fun components(m: BooleanArray, w: Int, h: Int, keep: BooleanArray? = null): List<Component> {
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
                if (keep == null || keep[i]) {
                    count++
                    if (x < minX[y]) minX[y] = x
                    if (x > maxX[y]) maxX[y] = x
                    if (y < minY[x]) minY[x] = y
                    if (y > maxY[x]) maxY[x] = y
                }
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
        return ordered(listOf(hull[bi], hull[bj], hull[bk], hull[bl]))
    }

    /** Clockwise on screen (y down), starting at the corner nearest the top-left. */
    private fun ordered(corners: List<Pt>): List<Pt> {
        var q = corners
        var s = 0.0
        for (i in 0 until 4) { val a = q[i]; val b = q[(i + 1) % 4]; s += a.x * b.y - b.x * a.y }
        if (s < 0) q = q.reversed()
        val start = q.indices.minByOrNull { q[it].x + q[it].y } ?: 0
        return List(4) { q[(start + it) % 4] }
    }

    /**
     * The four longest sides of the convex [hull] (neighbouring edges that run within [MERGE_DEG] degrees of each other count as one
     * side), each as a straight line, and the points where neighbouring lines cross. Unlike [largestQuad] it can return a corner that
     * is not on the hull: when a thumb covers one corner the hull is chamfered there, and the lines of the two sides still meet at
     * the real corner. Null when fewer than four sides exist or two neighbouring sides are nearly parallel.
     */
    internal fun sidesQuad(hull: List<Pt>): List<Pt>? {
        val n = hull.size
        if (n < 4) return null
        // winding-independent: walk the hull as given (it is convex and consistently wound)
        class Side(var from: Pt, var to: Pt)
        val sides = ArrayList<Side>()
        for (i in 0 until n) sides.add(Side(hull[i], hull[(i + 1) % n]))
        fun ang(s: Side) = kotlin.math.atan2(s.to.y - s.from.y, s.to.x - s.from.x)
        fun diff(a: Double, b: Double): Double { var d = abs(a - b); if (d > kotlin.math.PI) d = 2 * kotlin.math.PI - d; return d * 180 / kotlin.math.PI }
        var merged = true
        while (merged && sides.size > 4) {
            merged = false
            for (i in sides.indices) {
                val a = sides[i]; val b = sides[(i + 1) % sides.size]
                if (diff(ang(a), ang(b)) < MERGE_DEG) {
                    a.to = b.to; sides.remove(b); merged = true; break
                }
            }
        }
        if (sides.size < 4) return null
        val longest = sides.withIndex().sortedByDescending { it.value.from.dist(it.value.to) }.take(4).sortedBy { it.index }.map { it.value }
        val pts = ArrayList<Pt>(4)
        for (i in 0 until 4) {
            val a = longest[i]; val b = longest[(i + 1) % 4]
            val d1x = a.to.x - a.from.x; val d1y = a.to.y - a.from.y
            val d2x = b.to.x - b.from.x; val d2y = b.to.y - b.from.y
            val den = d1x * d2y - d1y * d2x
            if (abs(den) < 1e-6 * kotlin.math.hypot(d1x, d1y) * kotlin.math.hypot(d2x, d2y)) return null
            val t = ((b.from.x - a.from.x) * d2y - (b.from.y - a.from.y) * d2x) / den
            pts.add(Pt(a.from.x + t * d1x, a.from.y + t * d1y))
        }
        // pts[i] is where side i meets side i+1; the four corners in hull order
        return ordered(pts)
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
