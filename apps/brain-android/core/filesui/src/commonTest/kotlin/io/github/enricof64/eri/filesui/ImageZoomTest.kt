// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.unit.IntSize
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The arithmetic of the image viewer: the pan stays inside the picture, and one finger is the pager's until the picture is zoomed. */
class ImageZoomTest {
    private val view = IntSize(1000, 600)

    @Test fun panIsZeroAtOneTimes() {
        assertEquals(Offset.Zero, ImageZoom.clampOffset(Offset(80f, -40f), 1f, view))
    }

    @Test fun panStopsAtHalfOfTheExtraSize() {
        assertEquals(Offset(500f, 300f), ImageZoom.clampOffset(Offset(9000f, 9000f), 2f, view))
        assertEquals(Offset(-500f, -300f), ImageZoom.clampOffset(Offset(-9000f, -9000f), 2f, view))
        assertEquals(Offset(10f, -20f), ImageZoom.clampOffset(Offset(10f, -20f), 2f, view))
    }

    @Test fun scaleBeyondTheLimitIsClampedBeforeThePan() {
        assertEquals(Offset(1500f, 900f), ImageZoom.clampOffset(Offset(99999f, 99999f), 40f, view))
    }

    @Test fun oneFingerBelongsToThePagerUntilZoomed() {
        assertFalse(ImageZoom.owns(1, 1f))
        assertTrue(ImageZoom.owns(2, 1f))
        assertTrue(ImageZoom.owns(1, 2.5f))
    }
}
