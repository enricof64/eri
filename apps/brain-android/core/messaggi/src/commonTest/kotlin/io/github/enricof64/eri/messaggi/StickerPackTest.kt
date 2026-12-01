// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.stickerContent
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.STICKER_EMOJI
import io.github.enricof64.eri.messaggi.domain.gifFileName
import io.github.enricof64.eri.messaggi.domain.gifMessageType
import io.github.enricof64.eri.messaggi.domain.gifStickerButtonVisible
import io.github.enricof64.eri.messaggi.domain.stickerAsEvent
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

class StickerPackTest {
    @Test fun packIsNonEmptyAndHasNoDuplicates() {
        assertTrue(STICKER_EMOJI.size >= 24)
        assertEquals(STICKER_EMOJI.size, STICKER_EMOJI.toSet().size)
    }

    @Test fun gifsGoOutAsPhotoOrVideoWithSafeNames() {
        assertEquals("m.image", gifMessageType("image/gif"))
        assertEquals("m.image", gifMessageType("image/webp"))
        assertEquals("m.video", gifMessageType("video/mp4"))
        assertEquals("gif-abc-1.gif", gifFileName("abc-1", "image/gif"))
        assertEquals("gif-abc.mp4", gifFileName("abc", "video/mp4"))
        assertEquals("gif-etc.gif", gifFileName("../../etc", "image/gif"))
        assertEquals("gif-x.webp", gifFileName("", "image/webp"))
    }

    @Test fun stickerEventOnlyOnWhatsApp() {
        assertTrue(stickerAsEvent(RoomSource.WHATSAPP))
        assertFalse(stickerAsEvent(RoomSource.SMS_RCS))
    }

    @Test fun buttonHiddenOnPhoneOnlySmsOrWithoutAttachments() {
        assertTrue(gifStickerButtonVisible(attachmentsEnabled = true, phoneOnlyRoom = false))
        assertFalse(gifStickerButtonVisible(attachmentsEnabled = true, phoneOnlyRoom = true))
        assertFalse(gifStickerButtonVisible(attachmentsEnabled = false, phoneOnlyRoom = false))
    }

    @Test fun stickerEventContentCarriesUrlAndInfo() {
        val c = stickerContent("mxc://s/id", "😀", "image/png", 1234, 512, 512)
        assertEquals("mxc://s/id", c["url"]!!.jsonPrimitive.content)
        assertEquals("512", c["info"]!!.jsonObject["w"]!!.jsonPrimitive.content)
        assertFalse("msgtype" in c.keys)
    }
}
