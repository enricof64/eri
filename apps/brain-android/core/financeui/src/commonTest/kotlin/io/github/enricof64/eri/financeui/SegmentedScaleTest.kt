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
}
