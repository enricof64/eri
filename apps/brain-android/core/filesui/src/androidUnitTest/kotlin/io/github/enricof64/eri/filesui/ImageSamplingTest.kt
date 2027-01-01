// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ImageSamplingTest {
    @Test fun aSmallPictureIsDecodedWhole() = assertEquals(1, ImageSampling.sampleSize(1600, 1200))

    @Test fun aHugePhotoIsShrunkToTheScreenRange() {
        val s = ImageSampling.sampleSize(12_000, 9_000)   // about 108 megapixels
        assertEquals(2, s)
        assertTrue(12_000 / s >= ImageSampling.DEFAULT_MAX_SIDE, "still room to zoom")
        assertTrue(12_000 / s < 2 * ImageSampling.DEFAULT_MAX_SIDE)
    }

    @Test fun aPanoramaIsJudgedByItsLongSide() = assertEquals(2, ImageSampling.sampleSize(16_000, 1_000, 4096))

    @Test fun aSquarePictureOnTheLimitIsNotShrunk() = assertEquals(1, ImageSampling.sampleSize(4096, 4096))
}
