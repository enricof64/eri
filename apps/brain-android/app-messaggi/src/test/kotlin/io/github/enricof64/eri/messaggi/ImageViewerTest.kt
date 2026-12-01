// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.ui.imageViewerItems
import io.github.enricof64.eri.messaggi.ui.initialPageIndexFor
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** [imageViewerItems]/[initialPageIndexFor] (WhatsApp-parity image viewer restyle: swipe between
 * photos without closing the viewer) — the "pure core" half of [io.github.enricof64.eri.messaggi.
 * ui.ImageViewerDialog]'s "pure core + thin Android wrapper" split, same reasoning
 * [io.github.enricof64.eri.messaggi.data.ProximityEarpieceRouter]'s own `isNearProximity` already
 * documents for this module. Plain/pure, same Robolectric-free reasoning [ChatMediaGalleryTest]
 * already gives for [sharedMediaMessages] — no Compose, no `android.*`. */
class ImageViewerTest {
    private fun message(
        eventId: String = "\$1",
        msgtype: String = "m.image",
        mediaUrl: String? = "mxc://example.org/a",
        timestampMillis: Long = 0L,
    ) = ChatMessage(
        eventId = eventId, roomId = "!room:example.org", sender = "@alice:example.org", senderName = "Alice",
        body = "", timestampMillis = timestampMillis, mine = false, msgtype = msgtype, mediaUrl = mediaUrl,
    )

    // ── imageViewerItems ──

    @Test fun keepsOnlyImagesWithARealMediaUrl() {
        val image = message(eventId = "\$1", msgtype = "m.image", mediaUrl = "mxc://example.org/a")
        val video = message(eventId = "\$2", msgtype = "m.video", mediaUrl = "mxc://example.org/b")
        val imageNoUrl = message(eventId = "\$3", msgtype = "m.image", mediaUrl = null)
        val text = message(eventId = "\$4", msgtype = "m.text", mediaUrl = null)
        assertEquals(listOf(image), imageViewerItems(listOf(image, video, imageNoUrl, text)))
    }

    @Test fun preservesTheCallersOwnOrderRatherThanSorting() {
        // Deliberately NOT timestamp order — the two real call sites feed different orders on
        // purpose (see this function's own doc), so re-sorting here would silently override
        // whichever one the caller actually wanted.
        val newer = message(eventId = "\$new", mediaUrl = "mxc://example.org/new", timestampMillis = 99L)
        val older = message(eventId = "\$old", mediaUrl = "mxc://example.org/old", timestampMillis = 1L)
        assertEquals(listOf(newer, older), imageViewerItems(listOf(newer, older)))
    }

    // ── initialPageIndexFor ──

    @Test fun findsTheTappedImageByItsMxcUrl() {
        val first = message(eventId = "\$1", mediaUrl = "mxc://example.org/a")
        val second = message(eventId = "\$2", mediaUrl = "mxc://example.org/b")
        val third = message(eventId = "\$3", mediaUrl = "mxc://example.org/c")
        val images = listOf(first, second, third)
        assertEquals(1, initialPageIndexFor(images, "mxc://example.org/b"))
    }

    @Test fun fallsBackToTheFirstPageWhenTheUrlIsNotFound() {
        val images = listOf(message(mediaUrl = "mxc://example.org/a"))
        assertEquals(0, initialPageIndexFor(images, "mxc://example.org/does-not-exist"))
    }

    @Test fun fallsBackToZeroOnAnEmptyList() {
        assertTrue(initialPageIndexFor(emptyList(), "mxc://example.org/a") == 0)
    }
}
