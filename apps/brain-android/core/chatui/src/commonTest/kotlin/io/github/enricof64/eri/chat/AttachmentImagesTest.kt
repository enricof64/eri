// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.AttachmentImageLoader
import io.github.enricof64.eri.chat.ui.showsThumb
import io.github.enricof64.eri.chat.ui.thumbRatio
import io.github.enricof64.eri.shared.history.HistoryAttachment
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §666: which sent attachments are drawn as pictures, and the loader's failure behaviour. */
class AttachmentImagesTest {
    private val img = HistoryAttachment(id = "a", name = "p.jpg", kind = "image", available = true, thumb = true, width = 400, height = 300)

    @Test fun onlyAStoredRasterImageWithThumbAndSizeIsAPicture() {
        assertTrue(img.showsThumb())
        assertFalse(img.copy(thumb = false).showsThumb())
        assertFalse(img.copy(available = false).showsThumb())
        assertFalse(img.copy(width = null).showsThumb())
        assertFalse(img.copy(kind = "pdf").showsThumb())
        assertFalse(img.copy(id = null).showsThumb())
    }

    @Test fun ratioFollowsTheSizeWithinABand() {
        assertEquals(4f / 3f, img.thumbRatio())
        assertEquals(2.2f, img.copy(width = 3000, height = 100).thumbRatio())
        assertEquals(0.5f, img.copy(width = 100, height = 3000).thumbRatio())
    }

    @Test fun aFailedFetchOrUndecodableBytesGiveNullNotACrash() = runTest {
        assertNull(AttachmentImageLoader { _, _ -> error("404") }.load("a", thumb = true))
        assertNull(AttachmentImageLoader { _, _ -> byteArrayOf(1, 2, 3) }.load("a", thumb = false))
    }
}
