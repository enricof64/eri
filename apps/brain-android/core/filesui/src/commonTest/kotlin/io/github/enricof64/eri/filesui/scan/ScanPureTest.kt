// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

class ScanPureTest {
    @Test fun detectsSkewedSheetOnNoisyBackground() {
        val sc = SceneGenerator(7).scene()
        val q = assertNotNull(SobelDocumentDetector.detect(sc.image.toGray()))
        val err = cornerError(q, sc.truth, 640, 480)
        assertTrue(err < 0.025, "corner error $err")
    }

    @Test fun flatPictureHasNoSheet() {
        val flat = GrayImage(200, 150, IntArray(200 * 150) { 120 })
        assertEquals(null, SobelDocumentDetector.detect(flat))
    }

    @Test fun noiseOnlyHasNoSheet() {
        val g = SceneGenerator(3)
        val sc = g.scene(contrast = 0, noise = 14.0)
        // contrast 0: the "sheet" is the same colour as the table, there is only noise to see
        assertEquals(null, SobelDocumentDetector.detect(sc.image.toGray()))
    }

    @Test fun warpStraightensTheSheet() {
        val sc = SceneGenerator(11).scene(maxTurnDeg = 20.0)
        val out = PerspectiveWarp.warp(sc.image, sc.truth, 800)
        assertTrue(maxOf(out.width, out.height) <= 800)
        // the border ring of the straightened page is paper (bright), the table (dark) is cut away
        var bright = 0; var n = 0
        for (x in 4 until out.width - 4 step 3) for (y in listOf(6, out.height - 7)) { n++; if (luma(out.argb[y * out.width + x]) > 120) bright++ }
        assertTrue(bright.toDouble() / n > 0.9, "border share bright ${bright.toDouble() / n}")
    }

    @Test fun homographyMapsCornersExactly() {
        val h = assertNotNull(PerspectiveWarp.homography(doubleArrayOf(0.0, 0.0, 10.0, 0.0, 10.0, 20.0, 0.0, 20.0), doubleArrayOf(5.0, 5.0, 90.0, 12.0, 80.0, 95.0, 2.0, 70.0)))
        fun map(u: Double, v: Double): Pt { val d = h[6] * u + h[7] * v + 1; return Pt((h[0] * u + h[1] * v + h[2]) / d, (h[3] * u + h[4] * v + h[5]) / d) }
        assertTrue(map(10.0, 20.0).dist(Pt(80.0, 95.0)) < 1e-6)
        assertTrue(map(0.0, 0.0).dist(Pt(5.0, 5.0)) < 1e-6)
    }

    @Test fun outputSizeIsCapped() {
        val (w, h) = PerspectiveWarp.outputSize(Quad.fullFrame(), 6000, 4000, 2480)
        assertEquals(2480, w); assertTrue(h in 1650..1655)
    }

    // ---- filters ----

    /** A page lit unevenly (dark to light left to right) with a dark text bar on it. */
    private fun page(): PixelImage {
        val w = 200; val h = 100
        val px = IntArray(w * h) { i -> val x = i % w; val y = i / w; val paper = 120 + x * 130 / w; val v = if (y in 48..52 && x in 30..170) (paper * 0.25).toInt() else paper; (0xFF shl 24) or (v shl 16) or (v shl 8) or v }
        return PixelImage(w, h, px)
    }

    @Test fun blackWhiteIsBinaryAndKeepsInkAcrossUnevenLight() {
        val out = ScanFilters.blackWhite(page())
        assertTrue(out.argb.all { it == 0xFF000000.toInt() || it == 0xFFFFFFFF.toInt() })
        // ink on the dark side and on the bright side are both black, the paper on both sides is white
        assertEquals(0xFF000000.toInt(), out.argb[50 * 200 + 40]); assertEquals(0xFF000000.toInt(), out.argb[50 * 200 + 160])
        assertEquals(0xFFFFFFFF.toInt(), out.argb[10 * 200 + 20]); assertEquals(0xFFFFFFFF.toInt(), out.argb[10 * 200 + 190])
    }

    @Test fun enhancedMakesPaperWhite() {
        val out = ScanFilters.enhanced(page())
        assertTrue(luma(out.argb[10 * 200 + 20]) > 235); assertTrue(luma(out.argb[10 * 200 + 190]) > 235)
        assertTrue(luma(out.argb[50 * 200 + 100]) < 100)
    }

    @Test fun grayscaleHasEqualChannels() {
        val src = PixelImage(2, 1, intArrayOf(0xFFFF8000.toInt(), 0xFF204060.toInt()))
        val out = ScanFilters.grayscale(src)
        for (p in out.argb) { assertEquals((p shr 16) and 0xFF, (p shr 8) and 0xFF); assertEquals((p shr 8) and 0xFF, p and 0xFF) }
    }

    @Test fun originalIsUntouched() {
        val p = page(); assertTrue(ScanFilters.apply(p, ScanFilter.ORIGINAL) === p)
    }

    @Test fun rotateTurnsClockwise() {
        // 2x1: A B  ->  one turn clockwise: A over B (1 wide, 2 tall)
        val src = PixelImage(2, 1, intArrayOf(1, 2))
        val r = ScanFilters.rotate(src, 1)
        assertEquals(1, r.width); assertEquals(2, r.height); assertEquals(listOf(1, 2), r.argb.toList())
        val r2 = ScanFilters.rotate(src, 2); assertEquals(listOf(2, 1), r2.argb.toList())
        val r3 = ScanFilters.rotate(src, 3); assertEquals(listOf(2, 1), r3.argb.toList()); assertEquals(1, r3.width)
        assertEquals(src.argb.toList(), ScanFilters.rotate(src, 4).argb.toList())
    }

    // ---- geometry, frames, session, pdf ----

    @Test fun quadRotationRoundTrips() {
        val q = Quad(Pt(0.1, 0.2), Pt(0.9, 0.1), Pt(0.8, 0.9), Pt(0.2, 0.8))
        var r = q; repeat(4) { r = r.rotatedCw() }
        assertTrue(q.maxShift(r) < 1e-9)
        assertTrue(q.isConvex())
        assertTrue(!Quad(Pt(0.1, 0.1), Pt(0.9, 0.9), Pt(0.9, 0.1), Pt(0.1, 0.9)).isConvex())
    }

    @Test fun lumaPlaneRotation() {
        // 3 wide x 2 tall plane, values 1..6 row by row
        val plane = byteArrayOf(1, 2, 3, 4, 5, 6)
        val up = sampleLuma(plane, 3, 2, 3, 1, 90, 100)
        assertEquals(2, up.width); assertEquals(3, up.height)
        assertEquals(listOf(4, 1, 5, 2, 6, 3), up.data.toList())
        assertEquals(listOf(6, 5, 4, 3, 2, 1), sampleLuma(plane, 3, 2, 3, 1, 180, 100).data.toList())
    }

    @Test fun stabilityFiresAfterHold() {
        val t = StabilityTracker(1000, 0.02)
        val q = Quad.fullFrame(0.1)
        assertTrue(!t.update(q, 0)); assertTrue(!t.update(q, 500)); assertTrue(t.update(q, 1000))
        assertTrue(!t.update(q, 1100))
        val moved = q.with(0, Pt(0.2, 0.2))
        assertTrue(!t.update(moved, 2000)); assertTrue(!t.update(q, 2500))
    }

    @Test fun sessionOps() {
        fun p(n: String) = ScanPage(n, Quad.fullFrame())
        var s = ScanSession().add(p("a")).add(p("b")).add(p("c"))
        s = s.move(0, 1); assertEquals(listOf("b", "a", "c"), s.pages.map { it.file })
        s = s.move(2, -5); assertEquals(listOf("c", "b", "a"), s.pages.map { it.file })
        s = s.move(0, -1); assertEquals(listOf("c", "b", "a"), s.pages.map { it.file })
        s = s.remove(1); assertEquals(listOf("c", "a"), s.pages.map { it.file })
        s = s.replace(0, s.pages[0].turnedCw()); assertEquals(1, s.pages[0].quarterTurns)
    }

    @Test fun sessionSurvivesEncodeDecodeAndIgnoresDamage() {
        val s = ScanSession(listOf(
            ScanPage("p1.jpg", Quad(Pt(0.1, 0.2), Pt(0.9, 0.1), Pt(0.8, 0.9), Pt(0.2, 0.8)), 3, ScanFilter.BLACK_WHITE),
            ScanPage("p2.jpg", Quad.fullFrame(0.05), 0, ScanFilter.ORIGINAL)))
        assertEquals(s, ScanSession.decode(s.encode()))
        val damaged = s.encode() + "../evil.jpg|0,0,1,0,1,1,0,1|0|ORIGINAL\nbroken line\nx.jpg|a,b|0|ORIGINAL\n"
        assertEquals(s, ScanSession.decode(damaged))
        assertEquals(ScanSession(), ScanSession.decode("garbage"))
    }

    @Test fun pdfHasRightPageCountAndOrder() {
        val pages = listOf("AAAA", "BBBB", "CCCC").map { PdfJpegPage(("ÿØ" + it + "ÿÙ").encodeToByteArray(), 100, 140) }
        val pdf = ScanPdf.build(pages)
        assertEquals(3, ScanPdf.pageCount(pdf))
        assertTrue(pdf.decodeToString().startsWith("%PDF-1.4"))
        val a = ScanPdf.find(pdf, "AAAA").single(); val b = ScanPdf.find(pdf, "BBBB").single(); val c = ScanPdf.find(pdf, "CCCC").single()
        assertTrue(a < b && b < c)
        val text = pdf.decodeToString()
        assertTrue("/Count 3" in text); assertTrue("/MediaBox [0 0 595 833]" in text)
        // every xref offset points at "N 0 obj"
        val xref = text.substringAfter("xref\n").lines().drop(2).take(1 + 2 + 9 - 1).filter { it.endsWith(" n ") }
        assertEquals(11, xref.size)
        xref.forEachIndexed { i, line -> assertTrue(line.take(10).toInt() in ScanPdf.find(pdf, "${i + 1} 0 obj\n"), "xref $i") }
        assertFailsWith<IllegalArgumentException> { ScanPdf.build(emptyList()) }
    }

    @Test fun fileNames() {
        assertEquals("InvoiceMay.pdf", ScanNames.fileName("  Invoice/May: ", "x"))
        assertEquals("Scan.pdf", ScanNames.fileName(" ..", "Scan"))
        assertEquals("a.pdf", ScanNames.fileName("a.PDF", "x"))
    }

    @Test fun oldFourFieldSessionLinesStillLoad() {
        val old = "eri-scan 1\np1.jpg|0.1,0.2,0.9,0.1,0.8,0.9,0.2,0.8|3|BLACK_WHITE\n"
        val s = ScanSession.decode(old)
        assertEquals(1, s.pages.size)
        assertEquals(false, s.pages[0].needsCheck)
        assertEquals(ScanFilter.BLACK_WHITE, s.pages[0].filter)
        // a page that is not flagged is written exactly as before: four fields
        assertEquals(old, s.encode())
        val flagged = ScanSession(listOf(s.pages[0].copy(needsCheck = true, filter = ScanFilter.AUTO)))
        assertTrue("|check" in flagged.encode())
        assertEquals(flagged, ScanSession.decode(flagged.encode()))
    }

    @Test fun fallbackDetectorOnlyAnswersWhenThePrimaryThrows() {
        val scene = SceneGenerator(11).scene()
        val boom = object : DocumentDetector { override val name = "boom"; override fun detect(frame: PixelImage): Quad? = error("native library missing") }
        val none = object : DocumentDetector { override val name = "none"; override fun detect(frame: PixelImage): Quad? = null }
        val viaFallback = FallbackDocumentDetector(boom, SobelDocumentDetector).detect(scene.image)
        assertNotNull(viaFallback)
        assertEquals(SobelDocumentDetector.detect(scene.image), viaFallback)
        // "nothing found" is an answer: it is not overruled by the weaker detector
        assertEquals(null, FallbackDocumentDetector(none, SobelDocumentDetector).detect(scene.image))
        assertEquals("boom+sobel", FallbackDocumentDetector(boom, SobelDocumentDetector).name)
        DocumentDetectors.install(null)
        assertEquals("sobel", DocumentDetectors.current().name)
    }

    @Test fun pureDetectorTakesColourFramesToo() {
        val sc = SceneGenerator(5).scene(contrast = 90)
        val q = assertNotNull(SobelDocumentDetector.detect(sc.image))
        assertTrue(q.maxShift(sc.truth) < 0.04)
    }

    @Test fun autoFilterPicksBlackWhiteForDenseInkAndDocumentForSparse() {
        fun page(inkFraction: Double): PixelImage {
            val w = 200; val h = 200
            val px = IntArray(w * h) { i -> if ((i % 100) < inkFraction * 100) 0xFF202020.toInt() else 0xFFF0F0F0.toInt() }
            return PixelImage(w, h, px)
        }
        assertEquals(ScanFilter.BLACK_WHITE, ScanFilters.autoChoice(page(0.4)))
        assertEquals(ScanFilter.ENHANCED, ScanFilters.autoChoice(page(0.05)))
        val flat = PixelImage(50, 50, IntArray(2500) { 0xFFEEEEEE.toInt() })
        assertEquals(ScanFilter.ENHANCED, ScanFilters.autoChoice(flat))
        val out = ScanFilters.apply(page(0.4), ScanFilter.AUTO)
        assertTrue(out.argb.all { it == 0xFF000000.toInt() || it == 0xFFFFFFFF.toInt() })
    }
}
