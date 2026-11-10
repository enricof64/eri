package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.ChatRoom
import io.github.enricof64.eri.messaggi.domain.RoomSource
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Verified live in Postgres, 2026-11-10 (see [RoomSource.fromProtocolId]'s own doc): an
 * account's own space carries bare `"gmessages"`, but every actual SMS/RCS portal carries
 * `"gmessages-rcs"` or `"gmessages-sms"` — before this fix only the bare id matched, so every
 * portal silently fell back to [RoomSource.OTHER]. */
class ChatModelsTest {
    private fun room(unreadCount: Int = 0, manuallyMarkedUnread: Boolean = false) = ChatRoom(
        roomId = "!room:example.org", displayName = "Test", source = RoomSource.WHATSAPP,
        unreadCount = unreadCount, manuallyMarkedUnread = manuallyMarkedUnread,
    )

    // Feature request ("come su whatsapp... rimettere la chat come da leggere"): [ChatRoom.showsAsUnread]
    // is the OR of the real count and the manual flag — neither alone, and never fabricating a
    // count out of the flag (see [ChatRoom.manuallyMarkedUnread]'s own doc).
    @Test fun showsAsUnreadIsTrueForARealUnreadCountAlone() {
        assertTrue(room(unreadCount = 1).showsAsUnread)
    }

    @Test fun showsAsUnreadIsTrueForTheManualFlagAloneWithNoRealUnreadMessages() {
        assertTrue(room(unreadCount = 0, manuallyMarkedUnread = true).showsAsUnread)
    }

    @Test fun showsAsUnreadIsFalseWhenNeitherSignalIsSet() {
        assertFalse(room(unreadCount = 0, manuallyMarkedUnread = false).showsAsUnread)
    }

    @Test fun showsAsUnreadIsTrueWhenBothSignalsAreSet() {
        assertTrue(room(unreadCount = 3, manuallyMarkedUnread = true).showsAsUnread)
    }
    @Test fun recognizesBothGmessagesPortalProtocolIds() {
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages-sms"))
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages-rcs"))
    }

    @Test fun recognizesTheBareGmessagesAccountSpaceIdToo() {
        assertEquals(RoomSource.SMS_RCS, RoomSource.fromProtocolId("gmessages"))
    }

    @Test fun recognizesWhatsapp() {
        assertEquals(RoomSource.WHATSAPP, RoomSource.fromProtocolId("whatsapp"))
    }

    @Test fun fallsBackToOtherForAnythingElse() {
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId("instagram"))
        assertEquals(RoomSource.OTHER, RoomSource.fromProtocolId(null))
    }
}
