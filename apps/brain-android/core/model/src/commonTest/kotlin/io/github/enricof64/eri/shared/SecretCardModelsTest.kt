// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.HistoryMessage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.secretcard.SecretCardEnvelope
import io.github.enricof64.eri.shared.secretcard.SecretCardWire
import io.github.enricof64.eri.shared.secretcard.SecretSaveRequest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** brain-assist SPEC §838: how the apps read the card's reference and the card, and what they send (invented ids, nonces and values). */
class SecretCardModelsTest {
    private val id = "sc_" + "a".repeat(32)
    private val nonce = "b".repeat(32)

    @Test fun doneCarriesTheCardRefAndItsKind() {
        val m = WsCodec.decodeServer("""{"type":"done","turn_id":"t1","secret_card":{"id":"$id","nonce":"$nonce","kind":"connector_setup","connector":"paperless"}}""")
        assertIs<ServerMessage.Done>(m)
        val c = m.secretCard!!
        assertTrue(c.valid); assertTrue(c.drawable)
        assertEquals("paperless", c.connector)
        assertNull((WsCodec.decodeServer("""{"type":"done","turn_id":"t1"}""") as ServerMessage.Done).secretCard)
    }

    @Test fun anArchivedMessageCarriesItToo() {
        val m = BrainJson.decodeFromString(HistoryMessage.serializer(),
            """{"id":"m1","role":"assistant","content":"Open the card","secret_card":{"id":"$id","nonce":"$nonce","kind":"share_password"}}""")
        assertEquals(id, m.secretCard?.id)
    }

    @Test fun onlyTheKindsThisClientDrawsAreDrawable() {
        for (k in listOf("connector_setup", "share_password", "share_result")) assertTrue(SecretCardWire(id, nonce, k).drawable, k)
        assertFalse(SecretCardWire(id, nonce, "something_new").drawable)
        assertFalse(SecretCardWire("x", nonce, "connector_setup").valid)       // a malformed id or nonce is never drawn
        assertFalse(SecretCardWire(id, "zz", "connector_setup").valid)
    }

    @Test fun theFollowUpTurnCarriesOnlyTheCardId() {
        val json = WsCodec.encode(ClientMessage.Text(turnId = "t", text = "", secretCardId = id))
        assertTrue(json.contains("\"secret_card_id\":\"$id\""), json)
        assertFalse(WsCodec.encode(ClientMessage.Text(turnId = "t", text = "hi")).contains("secret_card_id"))
    }

    @Test fun theCardViewDecodesAndNeverHoldsASecretValue() {
        val e = BrainJson.decodeFromString(SecretCardEnvelope.serializer(),
            """{"card":{"id":"$id","kind":"connector_setup","connector":"paperless","label":"Paperless","docs":"https://docs.example","state":"open","tries":1,"max_tries":3,
               "fields":[{"key":"url","label":"URL","type":"url","required":true,"secret":false,"value":"http://paperless:8000","placeholder":null},
                         {"key":"token","label":"Token","type":"secret","required":true,"secret":true,"is_set":true,"help":null}],
               "outcome":{"status":"auth_failed"},"expires_in_s":600}}""")
        val c = e.card
        assertEquals(3, c.maxTries); assertEquals("auth_failed", c.outcome?.status)
        assertEquals("", c.fields[1].value); assertTrue(c.fields[1].isSet)
        assertEquals("http://paperless:8000", c.fields[0].value)
    }

    @Test fun theSaveBodyNeverPrintsAValue() {
        val r = SecretSaveRequest(nonce, mapOf("token" to "canary-value-123", "url" to "http://x"))
        assertFalse(r.toString().contains("canary"), r.toString())
        assertTrue(BrainJson.encodeToString(SecretSaveRequest.serializer(), r).contains("canary-value-123"))     // only the wire carries it
    }
}
