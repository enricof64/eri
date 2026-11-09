package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.SyncResponse
import io.github.enricof64.eri.messaggi.domain.RoomAccumulator
import io.github.enricof64.eri.messaggi.domain.RoomSource
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * Shapes below are synthetic, modelled on the real `/sync` wire format that a
 * mautrix-whatsapp/mautrix-gmessages bridge on a Matrix homeserver sends (no
 * real room ids, names or numbers — those never leave the server, see the
 * repo's privacy rules). The one fact that matters and was verified against a
 * live server is the discriminator: a bridged *portal* room carries an
 * `m.bridge` state event with a `protocol.id`; a bridge's own 1:1 management
 * room (for bot commands like `login`/`help`) never does.
 */
class RoomAccumulatorTest {
    private val me = "@example-me:example.org"

    @Test fun excludesManagementRoomsWithNoBridgeStateEvent() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val rooms = acc.rooms()
        assertEquals(1, rooms.size)
        assertEquals("!portal:example.org", rooms.first().roomId)
    }

    @Test fun readsSourceFromBridgeProtocolId() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        val bySource = acc.rooms().associateBy { it.source }
        assertEquals(RoomSource.WHATSAPP, acc.rooms().first { it.roomId == "!wa:example.org" }.source)
        assertEquals(RoomSource.SMS_RCS, acc.rooms().first { it.roomId == "!sms:example.org" }.source)
        assertTrue(bySource.containsKey(RoomSource.WHATSAPP))
        assertTrue(bySource.containsKey(RoomSource.SMS_RCS))
    }

    @Test fun sortsRoomsNewestFirstAcrossSources() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WHATSAPP_AND_GMESSAGES))
        val order = acc.rooms().map { it.roomId }
        assertEquals(listOf("!sms:example.org", "!wa:example.org"), order)
    }

    @Test fun incrementalSyncMergesIntoExistingRoom() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_INCREMENTAL_NEW_MESSAGE))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("how are you?", room.lastMessage?.body)
        assertEquals(2, acc.messagesFor("!portal:example.org").size)
    }

    @Test fun myOwnMessageIsMarkedMine() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        val first = acc.messagesFor("!portal:example.org").first()
        assertTrue(first.mine)
    }

    @Test fun duplicateEventAcrossOverlappingSyncsIsNotDoubled() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        // The same batch applied twice (e.g. a retried request): no duplicate message.
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        assertEquals(1, acc.messagesFor("!portal:example.org").size)
    }

    @Test fun unknownProtocolFallsBackToOther() {
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId("telegram"))
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId(null))
    }

    @Test fun editFoldsIntoOriginalMessageInstedOfAppendingAnother() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_EDIT_OF_FIRST_MESSAGE))
        val messages = acc.messagesFor("!portal:example.org")
        assertEquals(1, messages.size)
        assertEquals("corrected text", messages.first().body)
        assertTrue(messages.first().edited)
    }

    @Test fun redactionRemovesTheTargetMessage() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_REDACTS_FIRST_MESSAGE))
        assertEquals(0, acc.messagesFor("!portal:example.org").size)
    }

    @Test fun categoriesAreDiscoveredFromSpaceChildRelations() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_SPACE))
        assertEquals(listOf("WhatsApp (+00 account)"), acc.categories())
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals(setOf("WhatsApp (+00 account)"), room.categories)
    }

    @Test fun displayNameFallsBackToOtherMemberWhenNoRoomNameIsSet() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NO_ROOM_NAME))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("Contact display name", room.displayName)
    }

    @Test fun editCanTurnAPlaceholderIntoANotice() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_EDIT_INTO_NOTICE))
        val msg = acc.messagesFor("!portal:example.org").first()
        assertEquals("m.notice", msg.msgtype)
        assertEquals("Failed to bridge photo", msg.body)
    }

    @Test fun lastMessagePreviewSkipsBridgeNoticesWhenARealMessageExists() {
        val acc = RoomAccumulator(me)
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_WITH_MANAGEMENT_ROOM))
        acc.applySync(BrainJson.decodeFromString(SyncResponse.serializer(), SYNC_NOTICE_AFTER_REAL_MESSAGE))
        val room = acc.rooms().first { it.roomId == "!portal:example.org" }
        assertEquals("hello!", room.lastMessage?.body)
    }

    private companion object {
        val SYNC_WITH_MANAGEMENT_ROOM = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!management:example.org": {
              "state": { "events": [
                {"type":"m.room.create","sender":"@bridgebot:example.org","content":{"room_version":"10"}},
                {"type":"m.room.member","sender":"@bridgebot:example.org","state_key":"@bridgebot:example.org","content":{"membership":"join","displayname":"Bridge bot"}}
              ] },
              "timeline": { "events": [] }
            },
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","sender":"@bridgebot:example.org","content":{"room_version":"10"}},
                {"type":"m.room.name","sender":"@bridgebot:example.org","content":{"name":"Test contact"}},
                {"type":"m.bridge","sender":"@bridgebot:example.org","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp","displayname":"WhatsApp"}}},
                {"type":"m.room.member","sender":"@example-me:example.org","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}1","sender":"@example-me:example.org","origin_server_ts":1000,"content":{"msgtype":"m.text","body":"hello!"}}
              ] },
              "unread_notifications": {"notification_count": 0}
            }
          } }
        }
        """.trimIndent()

        val SYNC_INCREMENTAL_NEW_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@whatsapp_ghost1:example.org","origin_server_ts":2000,"content":{"msgtype":"m.text","body":"how are you?"}}
              ] },
              "unread_notifications": {"notification_count": 1}
            }
          } }
        }
        """.trimIndent()

        val SYNC_WHATSAPP_AND_GMESSAGES = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!wa:example.org": {
              "state": { "events": [
                {"type":"m.room.name","content":{"name":"WA contact"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}wa1","sender":"@whatsapp_ghost2:example.org","origin_server_ts":1000,"content":{"msgtype":"m.text","body":"wa"}}
              ] }
            },
            "!sms:example.org": {
              "state": { "events": [
                {"type":"m.room.name","content":{"name":"SMS contact"}},
                {"type":"m.bridge","state_key":"example.org/gmessages","content":{"protocol":{"id":"gmessages"}}}
              ] },
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}sms1","sender":"@gmessages_ghost1:example.org","origin_server_ts":2000,"content":{"msgtype":"m.text","body":"sms"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_EDIT_OF_FIRST_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@example-me:example.org","origin_server_ts":1500,
                 "content":{"msgtype":"m.text","body":"* corrected text",
                   "m.new_content":{"msgtype":"m.text","body":"corrected text"},
                   "m.relates_to":{"rel_type":"m.replace","event_id":"${'$'}1"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_REDACTS_FIRST_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.redaction","event_id":"${'$'}2","sender":"@example-me:example.org","origin_server_ts":1500,"redacts":"${'$'}1","content":{}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_EDIT_INTO_NOTICE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}2","sender":"@whatsapp_ghost1:example.org","origin_server_ts":1500,
                 "content":{"msgtype":"m.notice","body":"* Failed to bridge photo",
                   "m.new_content":{"msgtype":"m.notice","body":"Failed to bridge photo"},
                   "m.relates_to":{"rel_type":"m.replace","event_id":"${'$'}1"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_NOTICE_AFTER_REAL_MESSAGE = """
        {
          "next_batch": "s2",
          "rooms": { "join": {
            "!portal:example.org": {
              "timeline": { "events": [
                {"type":"m.room.message","event_id":"${'$'}3","sender":"@whatsapp_ghost1:example.org","origin_server_ts":9000,"content":{"msgtype":"m.notice","body":"Failed to bridge photo"}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_WITH_SPACE = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!space:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10","type":"m.space"}},
                {"type":"m.room.name","content":{"name":"WhatsApp (+00 account)"}},
                {"type":"m.space.child","state_key":"!portal:example.org","content":{"via":["example.org"]}}
              ] }
            },
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.room.name","content":{"name":"Test contact"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}}
              ] }
            }
          } }
        }
        """.trimIndent()

        val SYNC_NO_ROOM_NAME = """
        {
          "next_batch": "s1",
          "rooms": { "join": {
            "!portal:example.org": {
              "state": { "events": [
                {"type":"m.room.create","content":{"room_version":"10"}},
                {"type":"m.bridge","state_key":"example.org/whatsapp","content":{"protocol":{"id":"whatsapp"}}},
                {"type":"m.room.member","state_key":"@example-me:example.org","content":{"membership":"join","displayname":"me"}},
                {"type":"m.room.member","state_key":"@whatsapp_ghost9:example.org","content":{"membership":"join","displayname":"Contact display name"}}
              ] }
            }
          } }
        }
        """.trimIndent()
    }
}
