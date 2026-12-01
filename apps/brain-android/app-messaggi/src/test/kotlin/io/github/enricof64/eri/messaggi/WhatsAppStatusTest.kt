// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.messaggi.domain.WhatsAppStatus
import io.github.enricof64.eri.messaggi.ui.visibleRooms
import io.github.enricof64.eri.shared.model.BrainJson
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlinx.serialization.json.putJsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class WhatsAppStatusTest {
    @Test fun recognisesByName() {
        assertTrue(WhatsAppStatus.isStatusName("WhatsApp Status Broadcast"))
        assertTrue(WhatsAppStatus.isStatusName("  whatsapp status broadcast "))
        assertFalse(WhatsAppStatus.isStatusName("Test contact"))
        assertFalse(WhatsAppStatus.isStatusName(null))
    }

    @Test fun recognisesByPortalId() {
        assertTrue(WhatsAppStatus.isStatusPortalId("status@broadcast"))
        assertFalse(WhatsAppStatus.isStatusPortalId("120363000000@g.us"))
        val ev = buildJsonObject { putJsonObject("channel") { put("id", "status@broadcast") } }
        assertTrue(WhatsAppStatus.isStatusBridgeEvent("fi.mau.whatsapp://whatsapp/x", ev))
        assertTrue(WhatsAppStatus.isStatusBridgeEvent("fi.mau.whatsapp://whatsapp/status@broadcast", buildJsonObject { }))
        assertFalse(WhatsAppStatus.isStatusBridgeEvent("example.org/whatsapp", buildJsonObject { putJsonObject("channel") { put("id", "393000@s.whatsapp.net") } }))
    }

    @Test fun accumulatorFlagsStatusRoomEvenWithoutTheName() {
        val acc = RoomAccumulator("@example-me:example.org")
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC))
        val byId = acc.rooms().associateBy { it.roomId }
        assertTrue(byId.getValue("!status:example.org").statusBroadcast)
        assertTrue(byId.getValue("!renamed:example.org").statusBroadcast)
        assertFalse(byId.getValue("!chat:example.org").statusBroadcast)
    }

    @Test fun statusRoomsAreHiddenUnlessEnabled() {
        val rooms = listOf(
            ChatRoom("!a", "A", RoomSource.WHATSAPP),
            ChatRoom("!s", "WhatsApp Status Broadcast", RoomSource.WHATSAPP, statusBroadcast = true),
        )
        assertEquals(listOf("!a"), visibleRooms(rooms, showStatus = false).map { it.roomId })
        assertEquals(listOf("!a", "!s"), visibleRooms(rooms, showStatus = true).map { it.roomId })
    }

    private companion object {
        val SYNC = """
        {"next_batch":"s1","rooms":{"join":{
          "!status:example.org":{"state":{"events":[
            {"type":"m.room.name","sender":"@b:example.org","content":{"name":"WhatsApp Status Broadcast"}},
            {"type":"m.bridge","sender":"@b:example.org","state_key":"k1","content":{"protocol":{"id":"whatsapp"}}}]},"timeline":{"events":[]}},
          "!renamed:example.org":{"state":{"events":[
            {"type":"m.room.name","sender":"@b:example.org","content":{"name":"Stati"}},
            {"type":"m.bridge","sender":"@b:example.org","state_key":"k2","content":{"protocol":{"id":"whatsapp"},"channel":{"id":"status@broadcast"}}}]},"timeline":{"events":[]}},
          "!chat:example.org":{"state":{"events":[
            {"type":"m.room.name","sender":"@b:example.org","content":{"name":"Test contact"}},
            {"type":"m.bridge","sender":"@b:example.org","state_key":"k3","content":{"protocol":{"id":"whatsapp"},"channel":{"id":"393000@s.whatsapp.net"}}}]},"timeline":{"events":[]}}
        }}}
        """.trimIndent()
    }
}
