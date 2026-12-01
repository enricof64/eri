// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.forwardedMediaContent
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.ForwardItem
import io.github.enricof64.eri.messaggi.domain.MessageMenuEntry
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.canForwardMessage
import io.github.enricof64.eri.messaggi.domain.messageMenuEntries
import io.github.enricof64.eri.messaggi.domain.planForward
import io.github.enricof64.eri.messaggi.domain.sms.LOCAL_ROOM_PREFIX
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

class ForwardPlanTest {
    private fun msg(id: String, body: String, type: String = "m.text", url: String? = null, geo: String? = null, voice: Boolean = false, fromPhone: Boolean = false) =
        ChatMessage(
            id, "!r:x", "@a:x", "A", body, 1L, mine = false, msgtype = type, mediaUrl = url, geoUri = geo,
            mediaMimeType = if (type == "m.image") "image/png" else null, mediaSizeBytes = 1234L, mediaWidth = 10, mediaHeight = 20,
            mediaDurationMillis = if (type == "m.audio") 5000L else null, mediaIsVoice = voice, mediaFilename = if (type == "m.file") "a.pdf" else null,
            fromPhone = fromPhone,
        )

    private val wa = ChatRoom("!wa", "WA", RoomSource.WHATSAPP)
    private val sms = ChatRoom("!sms", "SMS", RoomSource.SMS_RCS)
    private val phoneOnly = ChatRoom(LOCAL_ROOM_PREFIX + "x", "Phone", RoomSource.SMS_RCS)

    private val mixed = listOf(
        msg("1", "ciao"),
        msg("2", "IMG.png", "m.image", url = "mxc://s/img"),
        msg("3", "scheda", "m.file", url = "mxc://s/file"),
        msg("4", "Location", "m.location", geo = "geo:45.1,7.6"),
        msg("5", "v.ogg", "m.audio", url = "mxc://s/a", voice = true),
    )

    @Test fun whatsappTakesEverythingInOrder() {
        val p = planForward(mixed, wa)
        assertEquals(0, p.skippedAttachments)
        assertTrue(p.items.first() is ForwardItem.Text)
        assertEquals(listOf("2", "3", "4", "5"), p.items.filterIsInstance<ForwardItem.Media>().map { it.message.eventId })
    }

    @Test fun smsRcsSkipsFilesAndLocationsOnly() {
        val p = planForward(mixed, sms)
        assertEquals(2, p.skippedAttachments)
        assertEquals(3, p.items.size)
    }

    @Test fun phoneOnlySmsGetsTextAndCountsSkippedAttachments() {
        val p = planForward(mixed, phoneOnly)
        assertEquals(1, p.items.size)
        assertTrue(p.items.single() is ForwardItem.Text)
        assertEquals(4, p.skippedAttachments)
        assertTrue(planForward(listOf(mixed[1]), phoneOnly).items.isEmpty())
    }

    @Test fun mediaWithoutFileOrFromPhoneIsNotForwardable() {
        assertFalse(canForwardMessage(msg("1", "IMG", "m.image")))
        assertFalse(canForwardMessage(msg("1", "IMG", "m.image", url = "mxc://s/i", fromPhone = true)))
        assertTrue(canForwardMessage(msg("1", "IMG", "m.image", url = "mxc://s/i")))
    }

    @Test fun menuOffersForwardForAttachments() {
        val e = messageMenuEntries(mixed[1], false, false, false, forwardAvailable = true)
        assertEquals(listOf(MessageMenuEntry.FORWARD), e)
    }

    @Test fun sameMxcIsResentWithItsInfoAndNoForwardedMarker() {
        val c = forwardedMediaContent(mixed[1])!!
        assertEquals("m.image", c["msgtype"]!!.jsonPrimitive.content)
        assertEquals("mxc://s/img", c["url"]!!.jsonPrimitive.content)
        val info = c["info"]!!.jsonObject
        assertEquals("image/png", info["mimetype"]!!.jsonPrimitive.content)
        assertEquals("10", info["w"]!!.jsonPrimitive.content)
        assertFalse(c.keys.any { it.contains("forward", ignoreCase = true) })
    }

    @Test fun voiceNoteKeepsItsVoiceMarker() {
        val c = forwardedMediaContent(mixed[4])!!
        assertTrue("org.matrix.msc3245.voice" in c.keys)
    }

    @Test fun locationIsRebuiltFromCoordinates() {
        val c = forwardedMediaContent(mixed[3])!!
        assertEquals("geo:45.1,7.6", c["geo_uri"]!!.jsonPrimitive.content)
        assertNull(forwardedMediaContent(msg("9", "x", "m.location", geo = "geo:abc")))
        assertNull(forwardedMediaContent(msg("9", "hi")))
    }
}
