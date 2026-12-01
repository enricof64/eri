// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.ui.extractSharedLinks
import io.github.enricof64.eri.messaggi.ui.sharedDocumentMessages
import io.github.enricof64.eri.messaggi.ui.sharedMediaMessages
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** Feature request ("Media, link e documenti" per-chat gallery). Plain/pure, same
 * Robolectric-free reasoning [MediaBubblesTest] already documents for [fileKindFor] — no Compose,
 * no `android.*`. */
class ChatMediaGalleryTest {
    private fun message(
        eventId: String = "\$1",
        body: String = "",
        msgtype: String = "m.text",
        timestampMillis: Long = 0L,
        mediaUrl: String? = null,
        mediaMimeType: String? = null,
        mediaFilename: String? = null,
        senderName: String = "Alice",
    ) = ChatMessage(
        eventId = eventId, roomId = "!room:example.org", sender = "@alice:example.org", senderName = senderName,
        body = body, timestampMillis = timestampMillis, mine = false, msgtype = msgtype,
        mediaUrl = mediaUrl, mediaMimeType = mediaMimeType, mediaFilename = mediaFilename,
    )

    // ── sharedMediaMessages ──

    @Test fun keepsImagesAndVideosWithARealMediaUrl() {
        val image = message(eventId = "\$1", msgtype = "m.image", mediaUrl = "mxc://example.org/a", timestampMillis = 1L)
        val video = message(eventId = "\$2", msgtype = "m.video", mediaUrl = "mxc://example.org/b", timestampMillis = 2L)
        assertEquals(listOf(video, image), sharedMediaMessages(listOf(image, video)))
    }

    @Test fun excludesNonMediaMsgtypes() {
        val text = message(msgtype = "m.text", body = "ciao")
        val file = message(msgtype = "m.file", mediaUrl = "mxc://example.org/doc")
        assertTrue(sharedMediaMessages(listOf(text, file)).isEmpty())
    }

    @Test fun excludesAMediaMessageWithNoMediaUrl() {
        // Verified-live gap (see [ChatMessage.mediaUrl]'s own doc): some m.video events carry none.
        val video = message(msgtype = "m.video", mediaUrl = null)
        assertTrue(sharedMediaMessages(listOf(video)).isEmpty())
    }

    @Test fun sortsMediaNewestFirst() {
        val old = message(eventId = "\$old", msgtype = "m.image", mediaUrl = "mxc://example.org/a", timestampMillis = 1L)
        val new = message(eventId = "\$new", msgtype = "m.image", mediaUrl = "mxc://example.org/b", timestampMillis = 99L)
        assertEquals(listOf(new, old), sharedMediaMessages(listOf(old, new)))
    }

    // ── sharedDocumentMessages ──

    @Test fun keepsAPdfFileByMimetype() {
        val pdf = message(msgtype = "m.file", mediaUrl = "mxc://example.org/doc", mediaMimeType = "application/pdf")
        assertEquals(listOf(pdf), sharedDocumentMessages(listOf(pdf)))
    }

    @Test fun keepsAPdfFileByExtensionWhenMimetypeIsMissing() {
        val pdf = message(msgtype = "m.file", mediaUrl = "mxc://example.org/doc", mediaFilename = "contratto.pdf")
        assertEquals(listOf(pdf), sharedDocumentMessages(listOf(pdf)))
    }

    @Test fun excludesANonPdfFile() {
        // SPEC asked for "documenti PDF" specifically, not every attachment kind.
        val spreadsheet = message(msgtype = "m.file", mediaUrl = "mxc://example.org/doc", mediaFilename = "conti.xlsx")
        assertTrue(sharedDocumentMessages(listOf(spreadsheet)).isEmpty())
    }

    @Test fun excludesAFileWithNoMediaUrl() {
        val pdf = message(msgtype = "m.file", mediaUrl = null, mediaFilename = "contratto.pdf")
        assertTrue(sharedDocumentMessages(listOf(pdf)).isEmpty())
    }

    // ── extractSharedLinks ──

    @Test fun findsAPlainUrlInATextMessage() {
        val msg = message(body = "guarda qui https://example.org/pagina grazie")
        val links = extractSharedLinks(listOf(msg))
        assertEquals(1, links.size)
        assertEquals("https://example.org/pagina", links.first().url)
    }

    @Test fun stripsTrailingSentencePunctuation() {
        val msg = message(body = "vedi https://example.org/pagina.")
        assertEquals("https://example.org/pagina", extractSharedLinks(listOf(msg)).first().url)
    }

    @Test fun findsMultipleUrlsInTheSameMessageAsDistinctEntries() {
        val msg = message(eventId = "\$multi", body = "https://example.org/a e anche https://example.org/b")
        val links = extractSharedLinks(listOf(msg))
        assertEquals(listOf("https://example.org/a", "https://example.org/b"), links.map { it.url })
        // Distinct keys even though they share one eventId (see this type's own doc).
        assertEquals(2, links.map { it.eventId }.distinct().size)
    }

    @Test fun ignoresNonTextMsgtypes() {
        val file = message(msgtype = "m.file", body = "https://example.org/should-not-count")
        assertTrue(extractSharedLinks(listOf(file)).isEmpty())
    }

    @Test fun aTextMessageWithNoUrlYieldsNothing() {
        val msg = message(body = "ciao, come va?")
        assertTrue(extractSharedLinks(listOf(msg)).isEmpty())
    }

    @Test fun sortsLinksNewestFirst() {
        val old = message(eventId = "\$old", body = "https://example.org/old", timestampMillis = 1L)
        val new = message(eventId = "\$new", body = "https://example.org/new", timestampMillis = 99L)
        val links = extractSharedLinks(listOf(old, new))
        assertEquals(listOf("https://example.org/new", "https://example.org/old"), links.map { it.url })
    }
}
