// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.mail.MailCardRef
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §263: how the apps declare the card and how they read it back (invented ids and nonces). */
class MailCardModelsTest {
    private val id = "mc_" + "e".repeat(32)
    private val nonce = "f".repeat(32)

    @Test fun helloDeclaresCardsOnlyWhenAskedAndOmitsTheNull() {
        val with = WsCodec.encode(ClientMessage.Hello(deviceId = "d", appVersion = "1", cards = listOf("mail")))
        assertTrue(with.contains("\"cards\":[\"mail\"]"), with)
        val without = WsCodec.encode(ClientMessage.Hello(deviceId = "d", appVersion = "1"))
        assertFalse(without.contains("cards"), without)           // not even a null: older servers and the voice pill
    }

    @Test fun doneCarriesTheCardRef() {
        val m = WsCodec.decodeServer("""{"type":"done","turn_id":"t1","mail_card":{"id":"$id","nonce":"$nonce"}}""")
        assertIs<ServerMessage.Done>(m)
        assertEquals(MailCardRef(id, nonce), m.mailCard)
        assertTrue(m.mailCard!!.valid)
        assertNull((WsCodec.decodeServer("""{"type":"done","turn_id":"t1"}""") as ServerMessage.Done).mailCard)
    }

    @Test fun anArchivedMessageCarriesItToo() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(),
            """{"id":"m1","role":"assistant","content":"Draft ready","mail_card":{"id":"$id","nonce":"$nonce"}}""")
        assertEquals(id, m.mailCard?.id)
    }

    @Test fun aMalformedRefIsNotValid() {
        assertFalse(MailCardRef("mc_zz", nonce).valid)
        assertFalse(MailCardRef(id, "").valid)
    }
}
