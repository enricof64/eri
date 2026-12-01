// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.forwardedMediaContent
import io.github.enricof64.eri.messaggi.data.isGifVideo
import io.github.enricof64.eri.messaggi.data.mediaMessageContent
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §707: a bridge GIF is an `m.video` with `info.fi.mau.loop` (or `fi.mau.gif`). Invented events. */
class GifVideoTest {
    private fun ev(info: String) = Json.parseToJsonElement("""{"msgtype":"m.video","body":"video.mp4","url":"mxc://e.org/x","info":$info}""").jsonObject

    @Test fun loopFlagMarksAGif() = assertTrue(ev("""{"mimetype":"video/mp4","fi.mau.loop":true,"fi.mau.autoplay":true,"fi.mau.hide_controls":true,"fi.mau.no_audio":true}""").isGifVideo())
    @Test fun mauGifFlagMarksAGif() = assertTrue(ev("""{"fi.mau.gif":true}""").isGifVideo())
    @Test fun anOrdinaryVideoIsNotAGif() {
        assertFalse(ev("""{"mimetype":"video/mp4","size":10}""").isGifVideo())
        assertFalse(ev("""{"fi.mau.loop":false}""").isGifVideo())
    }

    @Test fun aGifSentAsVideoCarriesTheFlagsForTheBridge() {
        val info = mediaMessageContent("m.video", "mxc://e.org/x", "gif-1.mp4", "video/mp4", 10, 320, 240, null, isGif = true)["info"]!!.jsonObject
        for (k in listOf("fi.mau.gif", "fi.mau.loop", "fi.mau.autoplay", "fi.mau.hide_controls", "fi.mau.no_audio")) assertTrue(info[k]!!.jsonPrimitive.boolean, k)
        val plain = mediaMessageContent("m.video", "mxc://e.org/x", "a.mp4", "video/mp4", 10)["info"]!!.jsonObject
        assertFalse(plain.containsKey("fi.mau.loop"))
    }

    @Test fun forwardingAGifKeepsItAGif() {
        val m = ChatMessage(eventId = "1", roomId = "!r:e.org", sender = "@a:e.org", senderName = "A", body = "video.mp4", timestampMillis = 0, mine = false,
            msgtype = "m.video", mediaUrl = "mxc://e.org/x", mediaIsGif = true)
        assertEquals(true, forwardedMediaContent(m)!!["info"]!!.jsonObject["fi.mau.loop"]!!.jsonPrimitive.boolean)
    }
}
