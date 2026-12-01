// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.SharedLink
import io.github.enricof64.eri.messaggi.domain.parseSharedLink
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Instagram through `mautrix-instagram` (SPEC §720). Event shapes are synthetic, modelled on the bridge's documented
 * output (no real handle, id or URL; the post URLs are invented). Not checked against a live bridge. */
class InstagramTest {
    private fun obj(json: String) = BrainJson.parseToJsonElement(json) as JsonObject

    @Test fun protocolIdAndBridgeBotBothRecogniseInstagram() {
        assertEquals(RoomSource.INSTAGRAM, RoomSource.fromProtocolId("instagram"))
        assertEquals(RoomSource.INSTAGRAM, RoomSource.fromBridge(null, "instagram", null))
        assertEquals(RoomSource.INSTAGRAM, RoomSource.fromBridge("unknown-id", null, "@instagrambot:example.org"))
        assertEquals(RoomSource.OTHER, RoomSource.fromBridge("telegram", null, "@telegrambot:example.org"))
        // The other bridges are never reclassified by the fallback.
        assertEquals(RoomSource.WHATSAPP, RoomSource.fromBridge("whatsapp", "instagram", "@instagrambot:example.org"))
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromBridge("gmessages-sms", null, null))
    }

    @Test fun reelPreviewBecomesAReelCard() {
        val c = obj("""{"msgtype":"m.image","url":"mxc://example.org/abc","body":"Cooking with Bob\nbobcooks\nBest pasta ever\nhttps://www.instagram.com/reel/XYZ123/",
            "external_url":"https://www.instagram.com/reel/XYZ123/","com.beeper.meta.full_post_title":"Cooking with Bob",
            "fi.mau.instagram.xma_fetch_status":"skip","com.beeper.unresolved_media":{"kind":"permanent","media_type":"video"}}""")
        val l = parseSharedLink("m.image", c, "Cooking with Bob\nbobcooks\nBest pasta ever\nhttps://www.instagram.com/reel/XYZ123/")!!
        assertEquals(SharedLink.Kind.REEL, l.kind)
        assertEquals("Cooking with Bob", l.title)
        assertEquals("bobcooks\nBest pasta ever", l.description)
        assertEquals("mxc://example.org/abc", l.imageMxc)
        assertTrue(l.isInstagram)
    }

    @Test fun photoPostIsAPostAndAVideoUsesItsThumbnail() {
        val post = obj("""{"msgtype":"m.image","url":"mxc://example.org/p","external_url":"https://www.instagram.com/p/AAA/","com.beeper.meta.full_post_title":"A post"}""")
        assertEquals(SharedLink.Kind.POST, parseSharedLink("m.image", post, "A post")!!.kind)
        val video = obj("""{"msgtype":"m.video","url":"mxc://example.org/v","info":{"thumbnail_url":"mxc://example.org/t"},"external_url":"https://www.instagram.com/reel/BBB/?igsh=x"}""")
        val l = parseSharedLink("m.video", video, "https://www.instagram.com/reel/BBB/")!!
        assertEquals("mxc://example.org/t", l.imageMxc)
        assertEquals(SharedLink.Kind.REEL, l.kind)
    }

    @Test fun linkPreviewOfATextMessageIsReadWithoutAnyRequest() {
        val c = obj("""{"msgtype":"m.text","body":"look https://example.com/x","com.beeper.linkpreviews":[{"matched_url":"https://example.com/x","og:title":"Example title","og:description":"Example text","og:image":"mxc://example.org/i","og:site_name":"Example"}]}""")
        val l = parseSharedLink("m.text", c, "look https://example.com/x")!!
        assertEquals(SharedLink.Kind.LINK, l.kind)
        assertEquals("Example title", l.title)
        assertEquals("mxc://example.org/i", l.imageMxc)
        assertEquals("Example", l.siteName)
        assertEquals(false, l.isInstagram)
    }

    @Test fun ordinaryMessagesAndUnsafeUrlsGiveNoCard() {
        assertNull(parseSharedLink("m.text", obj("""{"msgtype":"m.text","body":"hi"}"""), "hi"))
        assertNull(parseSharedLink("m.image", obj("""{"msgtype":"m.image","url":"mxc://example.org/a","body":"photo.jpg"}"""), "photo.jpg"))
        assertNull(parseSharedLink("m.image", obj("""{"msgtype":"m.image","external_url":"javascript:alert(1)","com.beeper.meta.full_post_title":"x"}"""), "x"))
        assertNull(parseSharedLink("m.text", obj("""{"msgtype":"m.text","com.beeper.linkpreviews":[{"matched_url":"file:///etc/passwd","og:title":"x"}]}"""), "x"))
        // an image whose only link is on another site is not an Instagram post
        assertNull(parseSharedLink("m.image", obj("""{"msgtype":"m.image","external_url":"https://example.com/a"}"""), "pic"))
    }

    @Test fun portalGetsTheInstagramSourceAndFilterEvenWithoutAFilteringSpace() {
        val acc = RoomAccumulator("@me:example.org")
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC))
        val room = acc.rooms().single()
        assertEquals(RoomSource.INSTAGRAM, room.source)
        assertEquals(listOf("instagram"), acc.categories().map { it.id })
        assertEquals(setOf("instagram"), room.categories.map { it.id }.toSet())
        val msg = acc.messagesFor(room.roomId).single()
        assertEquals(SharedLink.Kind.POST, msg.sharedLink?.kind)
        assertNull(msg.caption)
    }

    private companion object {
        val SYNC = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!ig:example.org": {
              "state": { "events": [
                {"type":"m.room.name","content":{"name":"Bob"}},
                {"type":"m.bridge","state_key":"example.org/instagram","content":{"protocol":{"id":"instagram"},"bridgebot":"@instagrambot:example.org"}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}ig1","sender":"@instagram_bob:example.org","origin_server_ts":1000,
                 "content":{"msgtype":"m.image","url":"mxc://example.org/p","body":"Post title\nhttps://www.instagram.com/p/AAA/","filename":"Post title",
                   "external_url":"https://www.instagram.com/p/AAA/","com.beeper.meta.full_post_title":"Post title"}}
              ] }
            }
          } }
        }
        """.trimIndent()
    }
}
