// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.forwardedMediaContent
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.htmlToPlainText
import io.github.enricof64.eri.messaggi.domain.mediaCaption
import io.github.enricof64.eri.messaggi.domain.messageActionText
import io.github.enricof64.eri.messaggi.domain.searchableText
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

/** SPEC §697: a media event whose `filename` differs from `body` has `body` as its caption. All data invented. */
class MediaCaptionTest {
    private fun content(json: String) = Json.parseToJsonElement(json).jsonObject
    private val order = "Your order has been placed.\n\n<View order>\nUse the app to see it."

    @Test fun filenameDifferentFromBodyMakesTheBodyACaption() {
        val c = content("""{"msgtype":"m.image","body":${Json.encodeToString(kotlinx.serialization.serializer<String>(), order)},"filename":"order.jpg","url":"mxc://e.org/x"}""")
        assertEquals(order, mediaCaption("m.image", c, order))
    }

    @Test fun noFilenameOrSameFilenameIsNoCaption() {
        assertNull(mediaCaption("m.image", content("""{"body":"a.jpg"}"""), "a.jpg"))
        assertNull(mediaCaption("m.image", content("""{"body":"a.jpg","filename":"a.jpg"}"""), "a.jpg"))
        assertNull(mediaCaption("m.text", content("""{"body":"hi","filename":"x"}"""), "hi"))
    }

    @Test fun everyMediaTypeCanHaveACaption() {
        for (t in listOf("m.image", "m.video", "m.audio", "m.file")) assertEquals("hello", mediaCaption(t, content("""{"filename":"f.bin"}"""), "hello"))
    }

    @Test fun formattedBodyBecomesSafePlainText() {
        val c = content("""{"body":"fallback","filename":"f.jpg","format":"org.matrix.custom.html","formatted_body":"<b>Order confirmed</b><br>Ship &amp; track<script>x()</script> <a href=\"https://example.org/o/1\">View order</a>"}""")
        assertEquals("Order confirmed\nShip & trackx() View order (https://example.org/o/1)", mediaCaption("m.image", c, "fallback"))
    }

    @Test fun anUnsafeLinkKeepsOnlyItsText() {
        assertEquals("open", htmlToPlainText("<a href=\"javascript:alert(1)\">open</a>"))
    }

    @Test fun searchCopyAndForwardUseTheCaption() {
        val m = ChatMessage(eventId = "1", roomId = "!r:e.org", sender = "@a:e.org", senderName = "A", body = order, timestampMillis = 0, mine = false,
            msgtype = "m.image", mediaUrl = "mxc://e.org/x", mediaFilename = "order.jpg", caption = order)
        assertEquals(order, searchableText(m))
        assertEquals(order, messageActionText(m))
        val fwd = forwardedMediaContent(m)!!
        assertEquals(order, fwd["body"]!!.jsonPrimitive.content)
        assertEquals("order.jpg", fwd["filename"]!!.jsonPrimitive.content)
    }

    @Test fun aPlainPhotoStaysNonSearchableAndNotCopyable() {
        val m = ChatMessage(eventId = "1", roomId = "!r:e.org", sender = "@a:e.org", senderName = "A", body = "IMG.jpg", timestampMillis = 0, mine = false, msgtype = "m.image")
        assertNull(searchableText(m)); assertNull(messageActionText(m))
    }
}
