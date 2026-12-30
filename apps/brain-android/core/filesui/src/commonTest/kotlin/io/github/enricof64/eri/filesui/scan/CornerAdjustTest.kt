// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui.scan

import kotlin.math.abs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CornerAdjustTest {
    private val q = Quad(Pt(0.2, 0.2), Pt(0.8, 0.2), Pt(0.8, 0.8), Pt(0.2, 0.8))

    @Test fun oneAndTenPixelStepsAreMeasuredInPhotoPixels() {
        val a = CornerAdjust.nudged(q, 0, CornerAdjust.Dir.RIGHT, CornerAdjust.FINE_PX, 4000, 3000)
        assertEquals(0.2 + 1.0 / 4000, a.tl.x, 1e-12); assertEquals(0.2, a.tl.y, 1e-12)
        val b = CornerAdjust.nudged(q, 2, CornerAdjust.Dir.DOWN, CornerAdjust.COARSE_PX, 4000, 3000)
        assertEquals(0.8 + 10.0 / 3000, b.br.y, 1e-12); assertEquals(0.8, b.br.x, 1e-12)
        // the other three corners do not move
        assertEquals(q.tr, a.tr); assertEquals(q.br, a.br); assertEquals(q.bl, a.bl)
        assertEquals(1.0, CornerAdjust.FINE_PX); assertEquals(10.0, CornerAdjust.COARSE_PX)
    }

    @Test fun fourDirectionsAreOpposites() {
        var r = q
        for (d in listOf(CornerAdjust.Dir.LEFT, CornerAdjust.Dir.UP, CornerAdjust.Dir.RIGHT, CornerAdjust.Dir.DOWN)) r = CornerAdjust.nudged(r, 1, d, 10.0, 1000, 1000)
        assertTrue(abs(r.tr.x - q.tr.x) < 1e-12 && abs(r.tr.y - q.tr.y) < 1e-12)
    }

    @Test fun cornerStaysInsideThePhoto() {
        val edge = Quad(Pt(0.0, 0.0), Pt(1.0, 0.0), Pt(1.0, 1.0), Pt(0.0, 1.0))
        val r = CornerAdjust.nudged(edge, 0, CornerAdjust.Dir.LEFT, 10.0, 100, 100)
        assertEquals(0.0, r.tl.x)
        assertEquals(1.0, CornerAdjust.nudged(edge, 2, CornerAdjust.Dir.DOWN, 10.0, 100, 100).br.y)
    }

    @Test fun aMoveThatMakesTheOutlineConcaveIsRefused() {
        // pushing the top-left corner far down and right, past the diagonal, would fold the quad
        val r = CornerAdjust.nudged(q, 0, CornerAdjust.Dir.DOWN, 1.0, 100, 100, steps = 90)
        assertEquals(q, r)
        // a small safe move is accepted
        assertTrue(CornerAdjust.nudged(q, 0, CornerAdjust.Dir.DOWN, 1.0, 100, 100, steps = 5) != q)
    }

    @Test fun badArgumentsChangeNothing() {
        assertEquals(q, CornerAdjust.nudged(q, 7, CornerAdjust.Dir.UP, 1.0, 100, 100))
        assertEquals(q, CornerAdjust.nudged(q, 0, CornerAdjust.Dir.UP, 1.0, 0, 100))
    }

    @Test fun loupeWindowIsCentredOnTheCorner() {
        val w = assertNotNull(CornerAdjust.window(Pt(0.5, 0.5), 1000, 800, 100))
        assertEquals(450, w.left); assertEquals(350, w.top); assertEquals(100, w.side)
        assertEquals(0.5f, w.crossX, 1e-3f); assertEquals(0.5f, w.crossY, 1e-3f)
    }

    @Test fun loupeWindowSlidesInsideAtTheEdgesAndTheCrosshairFollows() {
        val tl = assertNotNull(CornerAdjust.window(Pt(0.0, 0.0), 1000, 800, 100))
        assertEquals(0, tl.left); assertEquals(0, tl.top); assertEquals(0f, tl.crossX); assertEquals(0f, tl.crossY)
        val br = assertNotNull(CornerAdjust.window(Pt(1.0, 1.0), 1000, 800, 100))
        assertEquals(900, br.left); assertEquals(700, br.top); assertEquals(1f, br.crossX); assertEquals(1f, br.crossY)
        assertTrue(br.left + br.side <= 1000 && br.top + br.side <= 800)
    }

    @Test fun loupeWindowNeverExceedsASmallPicture() {
        val w = assertNotNull(CornerAdjust.window(Pt(0.3, 0.3), 60, 40, 100))
        assertEquals(40, w.side); assertTrue(w.left >= 0 && w.top >= 0 && w.left + w.side <= 60)
        assertNull(CornerAdjust.window(Pt(0.3, 0.3), 0, 40, 100))
        assertNull(CornerAdjust.window(Pt(0.3, 0.3), 60, 40, 0))
    }

    @Test fun loupeParksAwayFromTheFinger() {
        assertTrue(CornerAdjust.loupeAtBottom(0.1)); assertTrue(!CornerAdjust.loupeAtBottom(0.9))
    }
}

class ScanGuidanceTest {
    private val ok = Quad(Pt(0.2, 0.2), Pt(0.8, 0.2), Pt(0.8, 0.8), Pt(0.2, 0.8))

    @Test fun lightHasHysteresis() {
        assertTrue(ScanGuidance.tooDark(40, false))
        assertTrue(!ScanGuidance.tooDark(60, false))   // not dark enough to start warning
        assertTrue(ScanGuidance.tooDark(60, true))     // but already warning: keep until clearly brighter
        assertTrue(!ScanGuidance.tooDark(75, true))
        assertTrue(ScanGuidance.tooDark(null, true)); assertTrue(!ScanGuidance.tooDark(null, false))
    }

    @Test fun hintOrderIsDarkThenMissingThenCutOffThenMovingThenFound() {
        assertEquals(ScanHint.MORE_LIGHT, ScanGuidance.hint(true, ok, 0.0, false))
        assertEquals(ScanHint.FIND, ScanGuidance.hint(false, null, 0.0, false))
        val cut = Quad(Pt(0.0, 0.1), Pt(0.9, 0.1), Pt(0.9, 0.9), Pt(0.1, 0.9))
        assertEquals(ScanHint.SHOW_CORNERS, ScanGuidance.hint(false, cut, 0.0, false))
        assertEquals(ScanHint.HOLD_STEADY, ScanGuidance.hint(false, ok, 0.05, false))
        assertEquals(ScanHint.HOLD_STILL_AUTO, ScanGuidance.hint(false, ok, 0.0, true))
        assertEquals(ScanHint.FOUND, ScanGuidance.hint(false, ok, 0.0, false))
    }

    @Test fun cornersAtEdgeCountsEachTouchingCorner() {
        assertEquals(0, ScanGuidance.cornersAtEdge(ok))
        assertEquals(4, ScanGuidance.cornersAtEdge(Quad.fullFrame()))
        assertEquals(2, ScanGuidance.cornersAtEdge(Quad(Pt(0.0, 0.2), Pt(1.0, 0.2), Pt(0.9, 0.8), Pt(0.1, 0.8))))
    }

    @Test fun meanLumaSamplesTheGrid() {
        assertEquals(255, ScanGuidance.meanLuma(100, 100) { _, _ -> 0xFFFFFFFF.toInt() })
        assertEquals(0, ScanGuidance.meanLuma(100, 100) { _, _ -> 0xFF000000.toInt() })
        // left half white, right half black: about half
        val m = ScanGuidance.meanLuma(100, 100) { x, _ -> if (x < 50) 0xFFFFFFFF.toInt() else 0xFF000000.toInt() }
        assertTrue(m in 120..135)
        assertEquals(0, ScanGuidance.meanLuma(0, 0) { _, _ -> 0 })
    }
}

class HintDebouncerTest {
    @Test fun firstHintIsShownAtOnceAndFlickerIsIgnored() {
        val d = HintDebouncer(3)
        assertEquals(ScanHint.FOUND, d.update(ScanHint.FOUND))
        // hand shake: Hold steady, Found, Hold steady, Found ... never three in a row, so nothing changes
        for (i in 0 until 10) assertEquals(ScanHint.FOUND, d.update(if (i % 2 == 0) ScanHint.HOLD_STEADY else ScanHint.FOUND))
    }

    @Test fun aHintThatLastsIsShownAfterTheHoldFrames() {
        val d = HintDebouncer(3)
        d.update(ScanHint.FIND)
        assertEquals(ScanHint.FIND, d.update(ScanHint.MORE_LIGHT))
        assertEquals(ScanHint.FIND, d.update(ScanHint.MORE_LIGHT))
        assertEquals(ScanHint.MORE_LIGHT, d.update(ScanHint.MORE_LIGHT))
        // and it stays
        assertEquals(ScanHint.MORE_LIGHT, d.update(ScanHint.MORE_LIGHT))
    }

    @Test fun twoDifferentNewHintsDoNotAddUp() {
        val d = HintDebouncer(3)
        d.update(ScanHint.FOUND)
        d.update(ScanHint.HOLD_STEADY); d.update(ScanHint.SHOW_CORNERS); d.update(ScanHint.HOLD_STEADY)
        assertEquals(ScanHint.FOUND, d.update(ScanHint.SHOW_CORNERS))
    }
}
