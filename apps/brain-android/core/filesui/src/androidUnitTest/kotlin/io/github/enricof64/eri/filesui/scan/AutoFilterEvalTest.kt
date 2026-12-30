// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import io.github.enricof64.eri.scanengine.AutoPick
import io.github.enricof64.eri.scanengine.FilterPixels

import java.io.File
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.ln
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt
import kotlin.test.Test
import kotlin.test.assertTrue

/**
 * Should "Auto" (Document or black-and-white, chosen per page by [FilterPixels.pickAuto]) be the default filter instead of "Document"?
 *
 * Decided on generated pages only: every page is invented (text blocks, tables, a picture, a cast shadow, faded print) with its true
 * ink and paper masks known, lit unevenly with a colour cast and noise. Each look is scored by objective numbers, no opinion:
 * paper whiteness and uniformity, ink contrast, text legibility (F1 of the ink found by a threshold against the true ink) and, for the
 * picture page, how well the picture survives (correlation with the clean picture). The table is written to
 * `build/reports/scan-auto-eval.txt` and copied into docs/dev/eri-files-scanner.md.
 */
class AutoFilterEvalTest {
    private enum class Kind { TEXT, TABLE, PHOTO, SHADOW, FAINT, DENSE }

    private class Page(val kind: Kind, val w: Int, val h: Int, val argb: IntArray, val ink: BooleanArray, val paper: BooleanArray, val photo: BooleanArray, val idealLum: IntArray)

    private class Rng(seed: Long) {
        private var s = seed * 6364136223846793005L + 1442695040888963407L
        fun next(): Double { s = s * 6364136223846793005L + 1442695040888963407L; return ((s ushr 11).toDouble() / (1L shl 53).toDouble()) }
        fun range(a: Double, b: Double) = a + (b - a) * next()
        fun int(a: Int, b: Int) = a + (next() * (b - a)).toInt()
        fun gauss(): Double { val u = next().coerceAtLeast(1e-9); return sqrt(-2 * ln(u)) * cos(2 * PI * next()) }
    }

    private fun make(kind: Kind, seed: Long): Page {
        val r = Rng(seed)
        val w = 600; val h = 800
        val n = w * h
        val ink = BooleanArray(n); val photo = BooleanArray(n)
        val paperLevel = when (kind) { Kind.FAINT -> 178.0; else -> r.range(225.0, 244.0) }
        val inkLevel = when (kind) { Kind.FAINT -> 132.0; else -> r.range(25.0, 60.0) }
        // clean luminance: paper everywhere, then ink and picture drawn on it
        val clean = DoubleArray(n) { paperLevel }
        fun textRow(y0: Int, x0: Int, x1: Int, glyphH: Int, duty: Double) {
            var x = x0
            while (x < x1 - 6) {
                val word = r.int(18, 70)
                var gx = x
                while (gx < min(x + word, x1)) {
                    if (r.next() < duty) for (yy in y0 until y0 + glyphH) for (xx in gx until min(gx + 3, x1)) if (yy < h) { ink[yy * w + xx] = true }
                    gx += 4
                }
                x += word + 9
            }
        }
        when (kind) {
            Kind.TEXT, Kind.SHADOW, Kind.FAINT -> { var y = 50; while (y < h - 60) { textRow(y, 50, w - 50, 9, 0.75); y += if (r.next() < 0.12) 34 else 18 } }
            Kind.DENSE -> { var y = 30; while (y < h - 30) { textRow(y, 30, w - 30, 12, 0.95); y += 15 } }
            Kind.TABLE -> {
                val cols = 4; val rows = 14
                val x0 = 40; val x1 = w - 40; val y0 = 60; val y1 = h - 60
                for (c in 0..cols) { val x = x0 + (x1 - x0) * c / cols; for (y in y0..y1) for (d in 0..1) ink[y * w + min(w - 1, x + d)] = true }
                for (q in 0..rows) { val y = y0 + (y1 - y0) * q / rows; for (x in x0..x1) for (d in 0..1) ink[min(h - 1, y + d) * w + x] = true }
                for (q in 0 until rows) for (c in 0 until cols) { val cx0 = x0 + (x1 - x0) * c / cols + 8; val cx1 = x0 + (x1 - x0) * (c + 1) / cols - 8; textRow(y0 + (y1 - y0) * q / rows + 8, cx0, cx1, 7, 0.7) }
            }
            Kind.PHOTO -> {
                textRow(60, 50, w - 50, 9, 0.75); textRow(80, 50, w - 50, 9, 0.75)
                for (y in 130 until 620) for (x in 50 until w - 50) photo[y * w + x] = true
                // a smooth colourful-ish picture: sum of a few low-frequency waves, dark to bright, with some dark areas
                val ph = List(6) { listOf(r.range(0.004, 0.02), r.range(0.004, 0.02), r.range(0.0, 6.28), r.range(25.0, 70.0)) }
                for (y in 130 until 620) for (x in 50 until w - 50) {
                    var v = 120.0
                    for ((fx, fy, p, a) in ph) v += a * sin(fx * x * 6.28 + fy * y * 6.28 + p)
                    clean[y * w + x] = v.coerceIn(10.0, 245.0)
                }
                textRow(650, 50, w - 50, 9, 0.75)
            }
        }
        for (i in 0 until n) if (ink[i]) clean[i] = inkLevel
        val gx = r.range(-0.25, 0.25); val gy = r.range(-0.25, 0.25)
        val cast = doubleArrayOf(1.0, r.range(0.9, 0.98), r.range(0.75, 0.92)) // warm light: blue falls
        val sx = r.range(0.2, 0.5); val sw = r.range(60.0, 120.0)
        val px = IntArray(n); val ideal = IntArray(n); val paper = BooleanArray(n)
        for (y in 0 until h) for (x in 0 until w) {
            val i = y * w + x
            var light = 0.85 + gx * (x / w.toDouble() - 0.5) + gy * (y / h.toDouble() - 0.5)
            if (kind == Kind.SHADOW) { // a soft-edged diagonal cast shadow (a hand or a phone)
                val d = (x - (sx * w + y * 0.4)) / sw
                light *= 1.0 - 0.45 / (1.0 + kotlin.math.exp(-d * 3))
            }
            val noise = r.gauss() * 4.0
            val c = IntArray(3) { ((clean[i] * light * cast[it]) + noise).toInt().coerceIn(0, 255) }
            px[i] = (0xFF shl 24) or (c[0] shl 16) or (c[1] shl 8) or c[2]
            ideal[i] = clean[i].toInt()
            paper[i] = !ink[i] && !photo[i]
        }
        return Page(kind, w, h, px, ink, paper, photo, ideal)
    }

    private class Score(val whiteness: Double, val uniformity: Double, val contrast: Double, val legibility: Double, val fidelity: Double?) {
        /** Equal weights on what a reader needs: paper clean, ink visible, text recoverable, picture kept (picture pages only). */
        val composite: Double get() = listOfNotNull(whiteness, uniformity, contrast, legibility, fidelity).average()
    }

    private fun lum(p: Int) = FilterPixels.luminance(p)

    private fun score(pg: Page, out: IntArray): Score {
        val l = IntArray(out.size) { lum(out[it]) }
        // paper: how bright (target 235 and above counts as white) and how even (coefficient of variation of the paper pixels)
        var s = 0.0; var s2 = 0.0; var np = 0
        for (i in l.indices) if (pg.paper[i]) { s += l[i]; s2 += l[i].toDouble() * l[i]; np++ }
        val mean = s / np; val sd = sqrt(max(0.0, s2 / np - mean * mean))
        val whiteness = (mean / 235.0).coerceIn(0.0, 1.0)
        val uniformity = (1.0 - (sd / max(1.0, mean)) / 0.15).coerceIn(0.0, 1.0)
        // ink contrast: paper minus ink, relative to the paper level, so a flat grey page scores 0
        var si = 0.0; var ni = 0
        for (i in l.indices) if (pg.ink[i]) { si += l[i]; ni++ }
        val inkMean = si / max(1, ni)
        val contrast = ((mean - inkMean) / max(1.0, mean)).coerceIn(0.0, 1.0)
        // legibility: threshold halfway between the output's paper and ink levels, F1 against the true ink (picture area excluded)
        val thr = (mean + inkMean) / 2
        var tp = 0; var fp = 0; var fn = 0
        for (i in l.indices) {
            if (pg.photo[i]) continue
            val pred = l[i] < thr
            if (pred && pg.ink[i]) tp++ else if (pred) fp++ else if (pg.ink[i]) fn++
        }
        val f1 = if (tp == 0) 0.0 else 2.0 * tp / (2 * tp + fp + fn)
        var fid: Double? = null
        if (pg.kind == Kind.PHOTO) {
            var sa = 0.0; var sb = 0.0; var saa = 0.0; var sbb = 0.0; var sab = 0.0; var k = 0
            for (i in l.indices) if (pg.photo[i]) { val a = l[i].toDouble(); val b = pg.idealLum[i].toDouble(); sa += a; sb += b; saa += a * a; sbb += b * b; sab += a * b; k++ }
            val cov = sab / k - (sa / k) * (sb / k)
            val va = saa / k - (sa / k) * (sa / k); val vb = sbb / k - (sb / k) * (sb / k)
            fid = if (va <= 1e-9 || vb <= 1e-9) 0.0 else (cov / sqrt(va * vb)).coerceIn(0.0, 1.0)
        }
        return Score(whiteness, uniformity, contrast, f1, fid)
    }

    /** Exactly what the app renders for the chip of that name ([ScanLook], the code `renderPixels` calls). */
    private fun apply(name: String, pg: Page): IntArray {
        val img = PixelImage(pg.w, pg.h, pg.argb)
        val filter = when (name) { "original" -> ScanFilter.ORIGINAL; "document" -> ScanFilter.ENHANCED; "bw" -> ScanFilter.BLACK_WHITE; else -> ScanFilter.AUTO }
        return ScanLook.apply(img, filter).argb
    }

    @Test fun autoVersusDocumentOnGeneratedPages() {
        val looks = listOf("original", "document", "bw", "auto")
        val perKind = 6
        val sb = StringBuilder()
        sb.appendLine("page kind  n  look       composite  white  even  contrast  legible  picture  auto->B/W")
        val byLook = looks.associateWith { ArrayList<Double>() }
        val kindMeans = HashMap<Pair<Kind, String>, Double>()
        val photoFidelity = HashMap<String, Double>()
        for (kind in Kind.values()) {
            val pages = List(perKind) { make(kind, 1000L * kind.ordinal + it) }
            val bwShare = pages.count { FilterPixels.pickAuto(it.argb) == AutoPick.BLACK_WHITE }
            for (look in looks) {
                val sc = pages.map { score(it, apply(look, it)) }
                for (s in sc) byLook[look]!!.add(s.composite)
                kindMeans[kind to look] = sc.map { it.composite }.average()
                val fid = sc.mapNotNull { it.fidelity }
                if (fid.isNotEmpty()) photoFidelity[look] = fid.average()
                sb.appendLine(String.format("%-9s %2d  %-9s  %8.3f  %5.3f  %4.3f  %7.3f  %7.3f  %7s  %s", kind, perKind, look, sc.map { it.composite }.average(), sc.map { it.whiteness }.average(),
                    sc.map { it.uniformity }.average(), sc.map { it.contrast }.average(), sc.map { it.legibility }.average(), if (fid.isEmpty()) "-" else String.format("%.3f", fid.average()), if (look == "auto") "$bwShare/$perKind" else ""))
            }
        }
        sb.appendLine()
        for (look in looks) sb.appendLine(String.format("ALL pages  %-9s mean composite %.3f", look, byLook[look]!!.average()))
        val doc = byLook["document"]!!.average(); val auto = byLook["auto"]!!.average()
        val worstKind = Kind.values().minOf { (kindMeans[it to "auto"]!! - kindMeans[it to "document"]!!) }
        // The composite is blind to a destroyed picture (black and white scores perfectly on the paper around it), so the picture
        // gets a veto of its own: Auto must keep the picture as well as Document does, within 0.05.
        val pictureLoss = photoFidelity["document"]!! - photoFidelity["auto"]!!
        sb.appendLine(String.format("picture fidelity (correlation with the clean picture): document %.3f, auto %.3f", photoFidelity["document"], photoFidelity["auto"]))
        val autoWinsClearly = auto >= doc + 0.02 && worstKind > -0.05 && pictureLoss <= 0.05
        sb.appendLine(String.format("Auto minus Document: overall %+.3f, worst page kind %+.3f -> %s", auto - doc, worstKind, if (autoWinsClearly) "Auto may become the default" else "keep Document as the default"))
        val out = File("build/reports"); out.mkdirs()
        File(out, "scan-auto-eval.txt").writeText(sb.toString())
        println(sb)
        // The cleaned looks must beat the untouched photo, otherwise the scores measure nothing.
        assertTrue(doc > byLook["original"]!!.average() + 0.05, "Document must beat Original")
        assertTrue(abs(auto - doc) < 1.0)
    }
}
