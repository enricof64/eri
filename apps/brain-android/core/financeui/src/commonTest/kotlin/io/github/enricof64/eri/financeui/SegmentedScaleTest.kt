// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class SegmentedScaleTest {
    @Test fun normalSizeSharesTheWidth() = assertFalse(segmentedScrolls(1f))

    @Test fun largeSizesScrollInsteadOfCuttingWords() {
        assertTrue(segmentedScrolls(1.5f))
        assertTrue(segmentedScrolls(3.1f))
    }

    @Test fun aLongStripScrollsEvenAtNormalSize() {
        assertFalse(segmentedScrolls(1f, 3))
        assertTrue(segmentedScrolls(1f, 4))
        assertTrue(segmentedScrolls(1f, 6))
    }

    @Test fun cuesShowOnlyTheEdgeThatHidesSomething() {
        assertTrue(scrollCues(0, 100) == (false to true))
        assertTrue(scrollCues(40, 100) == (true to true))
        assertTrue(scrollCues(100, 100) == (true to false))
        assertTrue(scrollCues(0, 0) == (false to false))
    }
}
