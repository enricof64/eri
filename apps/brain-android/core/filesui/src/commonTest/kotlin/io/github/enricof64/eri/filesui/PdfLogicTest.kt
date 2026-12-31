// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.graphics.ImageBitmap
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The pure parts of the PDF viewer: zoom, render width, the page field, the page cache and the failure state. */
class PdfLogicTest {
    @Test fun zoomIsClampedAndDoubleTapToggles() {
        assertEquals(1f, PdfZoom.clamp(0.2f)); assertEquals(4f, PdfZoom.clamp(9f)); assertEquals(2f, PdfZoom.clamp(2f))
        assertEquals(1f, PdfZoom.clamp(Float.NaN))
        assertEquals(2.5f, PdfZoom.doubleTap(1f)); assertEquals(1f, PdfZoom.doubleTap(2.5f))
    }

    @Test fun renderWidthStepsUpAndStaysUnderThePixelCap() {
        assertEquals(1024, PdfZoom.renderWidth(1000, 1f)) // rounded up to a step, so a small pinch does not re-render
        assertEquals(PdfZoom.renderWidth(1000, 1f), PdfZoom.renderWidth(1020, 1f))
        assertTrue(PdfZoom.renderWidth(1000, 2f) > PdfZoom.renderWidth(1000, 1f))
        for (ratio in listOf(0.7f, 1.414f, 3f)) {
            val w = PdfZoom.renderWidth(1440, 4f, ratio)
            assertTrue(w.toLong() * (w * ratio).toLong() <= PdfZoom.MAX_PIXELS_PER_PAGE + 100_000, "ratio $ratio gave $w")
        }
        assertTrue(PdfZoom.renderWidth(0, 1f) >= 1); assertTrue(PdfZoom.renderWidth(500, 1f, Float.NaN) >= 1)
    }

    @Test fun pageFieldAcceptsOnlyRealPages() {
        assertEquals(0, PageJump.parse("1", 10)); assertEquals(9, PageJump.parse(" 10 ", 10))
        assertNull(PageJump.parse("0", 10)); assertNull(PageJump.parse("11", 10)); assertNull(PageJump.parse("", 10)); assertNull(PageJump.parse("3x", 10))
        assertNull(PageJump.parse("-2", 10)); assertNull(PageJump.parse("99999999999", 10))
        assertEquals(1, PageJump.current(-4, 10)); assertEquals(10, PageJump.current(99, 10)); assertEquals(4, PageJump.current(3, 10)); assertEquals(0, PageJump.current(0, 0))
    }

    private fun cache(budget: Long) = PageCache<String>(budget) { it.length.toLong() }

    @Test fun cacheEvictsTheLeastRecentlyUsedWithinTheByteBudget() {
        val c = cache(10)
        c.put(PageKey(1, 100), "aaaa"); c.put(PageKey(2, 100), "bbbb")
        assertEquals("aaaa", c.get(PageKey(1, 100))) // page 1 is now the most recent
        c.put(PageKey(3, 100), "cccc") // 12 bytes: page 2 (the oldest) goes
        assertNull(c.get(PageKey(2, 100))); assertEquals("aaaa", c.get(PageKey(1, 100))); assertEquals("cccc", c.get(PageKey(3, 100)))
        assertEquals(8, c.usedBytes); assertEquals(2, c.size)
    }

    @Test fun cacheReplacesInPlaceAndRefusesWhatCanNeverFit() {
        val c = cache(10)
        c.put(PageKey(1, 1), "aaaaaa"); c.put(PageKey(1, 1), "bb")
        assertEquals(2, c.usedBytes)
        c.put(PageKey(2, 1), "x".repeat(11)) // bigger than the whole budget: not kept, nothing evicted for it
        assertNull(c.get(PageKey(2, 1))); assertEquals("bb", c.get(PageKey(1, 1)))
        c.clear(); assertEquals(0, c.usedBytes); assertEquals(0, c.size)
    }

    @Test fun nearestGivesABlurryPageRatherThanNone() {
        val c = cache(100)
        c.put(PageKey(4, 256), "small"); c.put(PageKey(4, 1024), "big"); c.put(PageKey(5, 512), "other")
        assertEquals("big", c.nearest(4, 900)); assertEquals("small", c.nearest(4, 300)); assertNull(c.nearest(6, 300))
        assertEquals("other", c.nearest(5, 9999))
    }

    private class FakeDoc(override val pageCount: Int) : PdfDocument {
        var closed = false
        override suspend fun render(index: Int, widthPx: Int): ImageBitmap = error("not drawn in a pure test")
        override fun close() { closed = true }
    }

    private class FakeEngine(val result: PdfOpenResult) : PdfEngine { override fun open(path: String) = result }

    @Test fun aDocumentWithNoPagesIsAFailureAndIsClosed() {
        val empty = FakeDoc(0)
        assertEquals(PdfOpenResult.Failed(PdfFailure.NO_PAGES), FakeEngine(PdfOpenResult.Opened(empty)).openChecked("x"))
        assertTrue(empty.closed)
        val ok = FakeDoc(3)
        assertEquals(ok, assertIs<PdfOpenResult.Opened>(FakeEngine(PdfOpenResult.Opened(ok)).openChecked("x")).doc); assertTrue(!ok.closed)
        assertEquals(PdfOpenResult.Failed(PdfFailure.PASSWORD), FakeEngine(PdfOpenResult.Failed(PdfFailure.PASSWORD)).openChecked("x"))
    }

    @Test fun canDrawIsTrueOnlyForADocumentWithPagesAndClosesTheProbe() {
        val ok = FakeDoc(2)
        assertTrue(FakeEngine(PdfOpenResult.Opened(ok)).canDraw("x")); assertTrue(ok.closed)
        assertTrue(!FakeEngine(PdfOpenResult.Opened(FakeDoc(0))).canDraw("x"))
        assertTrue(!FakeEngine(PdfOpenResult.Failed(PdfFailure.DAMAGED)).canDraw("x"))
    }
}

class PdfSearchTest {
    @Test fun nextAndPreviousWrapAround() {
        assertEquals(-1, PdfSearch.step(0, -1, true))
        assertEquals(0, PdfSearch.step(3, -1, true))
        assertEquals(2, PdfSearch.step(3, -1, false))
        assertEquals(1, PdfSearch.step(3, 0, true))
        assertEquals(0, PdfSearch.step(3, 2, true))
        assertEquals(2, PdfSearch.step(3, 0, false))
        assertEquals(0, PdfSearch.step(1, 0, true))
    }

    @Test fun aTooShortQueryIsNotRun() {
        assertTrue(!PdfSearch.runnable(" a "))
        assertTrue(!PdfSearch.runnable(""))
        assertTrue(PdfSearch.runnable("ab"))
    }
}
