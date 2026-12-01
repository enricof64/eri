// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.locationMessageContent
import io.github.enricof64.eri.messaggi.data.mediaMessageContent
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * Shape checks for the `m.room.message` content [io.github.enricof64.eri.messaggi.data.
 * MatrixSyncEngine] builds before calling `MatrixApi.sendContent` — these never touch the
 * network (no [io.github.enricof64.eri.messaggi.data.MatrixApi] involved at all), they just
 * check the JSON this app would upload matches what the live capability probe (2026-11-09)
 * showed each bridge actually wants.
 */
class MediaMessageContentTest {
    @Test fun imageContentCarriesUrlAndInfo() {
        val content = mediaMessageContent(
            msgtype = "m.image", mxcUrl = "mxc://example.org/fake1", filename = "photo.jpg",
            mimeType = "image/jpeg", sizeBytes = 12345L, widthPx = 800, heightPx = 600,
        )
        assertEquals("m.image", content["msgtype"]?.jsonPrimitive?.content)
        assertEquals("mxc://example.org/fake1", content["url"]?.jsonPrimitive?.content)
        val info = content["info"]?.jsonObject!!
        assertEquals("image/jpeg", info["mimetype"]?.jsonPrimitive?.content)
        assertEquals(800, info["w"]?.jsonPrimitive?.content?.toInt())
        assertEquals(600, info["h"]?.jsonPrimitive?.content?.toInt())
        assertFalse(content.containsKey("org.matrix.msc3245.voice"))
    }

    @Test fun voiceAudioContentAddsTheVoiceMarkerAndMsc1767Duration() {
        // `audio/ogg; codecs=opus` is the ONE mimetype mautrix-whatsapp advertises at full
        // support ("level 2") for `org.matrix.msc3245.voice` — verified live, 2026-11-09, in its
        // own `com.beeper.room_features`; see VoiceRecorder's doc.
        val content = mediaMessageContent(
            msgtype = "m.audio", mxcUrl = "mxc://example.org/fake2", filename = "Voice message.ogg",
            mimeType = "audio/ogg; codecs=opus", sizeBytes = 999L, durationMillis = 4200L, isVoice = true,
        )
        assertTrue(content.containsKey("org.matrix.msc3245.voice"))
        val msc1767 = content["org.matrix.msc1767.audio"]?.jsonObject!!
        assertEquals(4200, msc1767["duration"]?.jsonPrimitive?.content?.toInt())
    }

    @Test fun plainAudioFileHasNoVoiceMarker() {
        val content = mediaMessageContent(
            msgtype = "m.audio", mxcUrl = "mxc://example.org/fake3", filename = "song.mp3",
            mimeType = "audio/mpeg", sizeBytes = 999L, isVoice = false,
        )
        assertFalse(content.containsKey("org.matrix.msc3245.voice"))
    }

    @Test fun fileContentCarriesFilenameAndMimetype() {
        // Restyle stage 3, Part B point 1: the generic `m.file` attachment — [mediaMessageContent]
        // was already generic over msgtype before this round, it just had no caller using
        // "m.file" yet (see MatrixSyncEngine.sendFile's own doc).
        val content = mediaMessageContent(
            msgtype = "m.file", mxcUrl = "mxc://example.org/fake4", filename = "contratto.pdf",
            mimeType = "application/pdf", sizeBytes = 204_800L,
        )
        assertEquals("m.file", content["msgtype"]?.jsonPrimitive?.content)
        assertEquals("contratto.pdf", content["filename"]?.jsonPrimitive?.content)
        assertEquals("contratto.pdf", content["body"]?.jsonPrimitive?.content)
        val info = content["info"]?.jsonObject!!
        assertEquals("application/pdf", info["mimetype"]?.jsonPrimitive?.content)
        assertEquals(204_800, info["size"]?.jsonPrimitive?.content?.toInt())
        assertFalse(content.containsKey("org.matrix.msc3245.voice"))
    }

    @Test fun locationContentMatchesTheRealIncomingWhatsAppShape() {
        // Mirrors the SHAPE of a real incoming WhatsApp location sampled live on this homeserver,
        // 2026-11-09 (coordinates below are placeholders, never the real ones) — see
        // locationMessageContent's own doc for why that matters: a bridge that falls back to
        // plain text should get something a human can actually open.
        val content = locationMessageContent("45.12345", "7.65432") // privacy-guard: allow (invented coordinates)
        assertEquals("m.location", content["msgtype"]?.jsonPrimitive?.content)
        assertEquals("geo:45.12345,7.65432", content["geo_uri"]?.jsonPrimitive?.content) // privacy-guard: allow (invented coordinates)
        assertTrue(content["body"]?.jsonPrimitive?.content?.contains("maps.google.com") == true)
    }
}
