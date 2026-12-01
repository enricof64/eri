// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatMessage
import io.github.enricof64.eri.messaggi.domain.lastReadOwnEventId
import io.github.enricof64.eri.messaggi.domain.parseReadReceipts
import io.github.enricof64.eri.messaggi.domain.parseTypingUsers
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class ReadReceiptsTest {
    private fun msg(id: String, mine: Boolean) =
        ChatMessage(eventId = id, roomId = "!r:e.org", sender = if (mine) "@me:e.org" else "@a:e.org", senderName = "x", body = "b", timestampMillis = 0, mine = mine)

    @Test fun parsesAReceiptAndKeepsTheLatestPerUser() {
        val c = Json.parseToJsonElement("""{"${'$'}e1":{"m.read":{"@a:e.org":{"ts":1}}},"${'$'}e2":{"m.read":{"@a:e.org":{"ts":5},"@b:e.org":{"ts":2}}}}""").jsonObject
        assertEquals(mapOf("@a:e.org" to "\$e2", "@b:e.org" to "\$e2"), parseReadReceipts(c))
    }

    @Test fun ignoresOtherReceiptTypes() {
        val c = Json.parseToJsonElement("""{"${'$'}e1":{"m.read.private":{"@a:e.org":{"ts":1}}}}""").jsonObject
        assertEquals(emptyMap(), parseReadReceipts(c))
    }

    @Test fun parsesTyping() {
        assertEquals(setOf("@a:e.org"), parseTypingUsers(Json.parseToJsonElement("""{"user_ids":["@a:e.org"]}""").jsonObject))
        assertEquals(emptySet(), parseTypingUsers(Json.parseToJsonElement("{}").jsonObject))
    }

    @Test fun theNewestOwnMessageCoveredByTheReceiptIsRead() {
        val m = listOf(msg("1", true), msg("2", false), msg("3", true), msg("4", true))
        assertEquals("3", lastReadOwnEventId(m, listOf("3")))
        assertEquals("3", lastReadOwnEventId(m, listOf("2", "3")))
        assertEquals("1", lastReadOwnEventId(m, listOf("2")))
    }

    @Test fun anUnknownOrMissingReceiptShowsNothing() {
        val m = listOf(msg("1", true))
        assertNull(lastReadOwnEventId(m, emptyList()))
        assertNull(lastReadOwnEventId(m, listOf("zzz")))
    }
}
