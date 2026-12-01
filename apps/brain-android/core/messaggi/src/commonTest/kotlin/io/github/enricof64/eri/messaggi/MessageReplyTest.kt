// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.JoinedRoom
import io.github.enricof64.eri.messaggi.data.MatrixEvent
import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.data.SyncRooms
import io.github.enricof64.eri.messaggi.data.Timeline
import io.github.enricof64.eri.messaggi.data.inReplyToEventId
import io.github.enricof64.eri.messaggi.data.mentionMessageContent
import io.github.enricof64.eri.messaggi.data.obj
import io.github.enricof64.eri.messaggi.data.str
import io.github.enricof64.eri.messaggi.data.stripReplyFallback
import io.github.enricof64.eri.messaggi.data.withReplyTo
import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.ReplyQuote
import io.github.enricof64.eri.messaggi.domain.ReplyTarget
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.canReplyTo
import io.github.enricof64.eri.messaggi.domain.resolveReplyQuote
import io.github.enricof64.eri.messaggi.domain.swipeReplyOffset
import io.github.enricof64.eri.messaggi.domain.swipeReplyTriggered
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MessageReplyTest {
    private val target = ReplyTarget("\$orig", "@alice:example.org")

    private fun msg(id: String, type: String = "m.text") =
        ChatMessage(id, "!r:example.org", "@alice:example.org", "Alice", "hi", 1L, mine = false, msgtype = type)

    @Test fun replyContentCarriesInReplyToWithoutFallbackOrRelType() {
        val c = withReplyTo(mentionMessageContent("ok", emptyList()), target)
        assertEquals("ok", c.str("body"))
        val rel = c.obj("m.relates_to")!!
        assertEquals("\$orig", rel.obj("m.in_reply_to")!!.str("event_id"))
        assertNull(rel.str("rel_type"))
        assertEquals("m.text", c.str("msgtype"))
        assertNull(c.str("format"))
    }

    @Test fun replyMentionsTheRepliedSenderAndKeepsPillIdsAsSubset() {
        val base = mentionMessageContent("hey @Bob", listOf("@bob:example.org" to "@Bob"))
        val c = withReplyTo(base, target)
        val ids = (c.obj("m.mentions")!!["user_ids"] as JsonArray).map { it.jsonPrimitive.content }
        assertEquals(listOf("@bob:example.org", "@alice:example.org"), ids)
        assertEquals("org.matrix.custom.html", c.str("format"))
    }

    @Test fun nullTargetLeavesContentUntouched() {
        val base = mentionMessageContent("x", emptyList())
        assertEquals(base, withReplyTo(base, null))
    }

    @Test fun fallbackIsStrippedOnlyForRepliesWithAQuoteBlock() {
        assertEquals("answer", stripReplyFallback("> <@a:x> quoted\n> more\n\nanswer", isReply = true))
        assertEquals("> not a reply", stripReplyFallback("> not a reply", isReply = false))
        assertEquals("> just a quote", stripReplyFallback("> just a quote", isReply = true))
    }

    @Test fun quoteResolutionFoundAndMissing() {
        val list = listOf(msg("\$a"), msg("\$b"))
        assertEquals(ReplyQuote.Found(list[1]), resolveReplyQuote(list, "\$b"))
        assertEquals(ReplyQuote.Unavailable("\$gone"), resolveReplyQuote(list, "\$gone"))
    }

    @Test fun replyGating() {
        assertTrue(canReplyTo(msg("\$a"), true, "local-sms-"))
        assertFalse(canReplyTo(msg("\$a"), false, "local-sms-"))
        assertFalse(canReplyTo(msg("\$a", "m.notice"), true, "local-sms-"))
        assertFalse(canReplyTo(msg("local-sms-1"), true, "local-sms-"))
    }

    @Test fun swipeResistanceAndThreshold() {
        assertEquals(0f, swipeReplyOffset(-10f, 100f))
        assertEquals(40f, swipeReplyOffset(50f, 100f))
        assertEquals(80f, swipeReplyOffset(100f, 100f))
        assertTrue(swipeReplyOffset(200f, 100f) in 80f..140f)
        assertEquals(140f, swipeReplyOffset(10_000f, 100f))
        assertFalse(swipeReplyTriggered(99f, 100f))
        assertTrue(swipeReplyTriggered(100f, 100f))
    }

    private fun event(id: String, content: JsonObject) =
        MatrixEvent(type = "m.room.message", sender = "@alice:example.org", eventId = id, originServerTs = 10L, content = content)

    private fun accWith(vararg events: MatrixEvent): RoomAccumulator {
        val acc = RoomAccumulator("@me:example.org")
        acc.applySync(SyncResponse(nextBatch = "s", rooms = SyncRooms(join = mapOf("!r:example.org" to JoinedRoom(timeline = Timeline(events = events.toList()))))))
        return acc
    }

    private fun replyContent(body: String, to: String) = buildJsonObject {
        put("msgtype", "m.text"); put("body", body)
        putJsonObject("m.relates_to") { putJsonObject("m.in_reply_to") { put("event_id", to) } }
    }

    @Test fun incomingReplyIsParsedAndFallbackStripped() {
        val c = replyContent("> <@a:x> orig\n\nreal text", "\$orig")
        assertEquals("\$orig", c.inReplyToEventId())
        val m = accWith(event("\$r", c)).messagesFor("!r:example.org").single()
        assertEquals("\$orig", m.replyToEventId)
        assertEquals("real text", m.body)
    }

    @Test fun editedReplyKeepsItsQuote() {
        val edit = buildJsonObject {
            put("msgtype", "m.text"); put("body", "* fixed")
            putJsonObject("m.new_content") { put("msgtype", "m.text"); put("body", "fixed") }
            putJsonObject("m.relates_to") { put("rel_type", "m.replace"); put("event_id", "\$r") }
        }
        val m = accWith(event("\$r", replyContent("typo", "\$orig")), event("\$e", edit)).messagesFor("!r:example.org").single()
        assertEquals("fixed", m.body)
        assertEquals("\$orig", m.replyToEventId)
    }
}
