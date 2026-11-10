package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.domain.RoomSource
import kotlin.test.Test
import kotlin.test.assertEquals

/** Verified live in Postgres, 2026-11-10 (see [RoomSource.fromProtocolId]'s own doc): an
 * account's own space carries bare `"gmessages"`, but every actual SMS/RCS portal carries
 * `"gmessages-rcs"` or `"gmessages-sms"` — before this fix only the bare id matched, so every
 * portal silently fell back to [RoomSource.OTHER]. */
class ChatModelsTest {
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
