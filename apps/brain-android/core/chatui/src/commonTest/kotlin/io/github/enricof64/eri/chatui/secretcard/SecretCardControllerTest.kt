// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.secretcard

import io.github.enricof64.eri.shared.secretcard.SecretCardApi
import io.github.enricof64.eri.shared.secretcard.SecretCardDto
import io.github.enricof64.eri.shared.secretcard.SecretCardWire
import io.github.enricof64.eri.shared.secretcard.SecretFieldDto
import io.github.enricof64.eri.shared.secretcard.SecretOutcomeDto
import io.github.enricof64.eri.shared.secretcard.SecretRevealDto
import io.github.enricof64.eri.shared.secretcard.SecretSaveRequest
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** brain-assist SPEC §838 on the phone: the controller behind the card (invented ids, nonces and values; no Compose). */
class SecretCardControllerTest {
    private val id = "sc_" + "d".repeat(32)
    private val nonce = "e".repeat(32)
    private val wire = SecretCardWire(id, nonce, SecretCardWire.KIND_CONNECTOR, "paperless")

    private fun fields() = listOf(
        SecretFieldDto("url", "URL", "url", required = true, value = "http://paperless:8000"),
        SecretFieldDto("token", "Token", "secret", required = true, secret = true),
    )
    private fun card(state: String = "open", tries: Int = 0, outcome: SecretOutcomeDto? = null, kind: String = "connector_setup", reveal: SecretRevealDto? = null) =
        SecretCardDto(id = id, kind = kind, connector = "paperless", label = "Paperless", state = state, tries = tries, fields = fields(), outcome = outcome, reveal = reveal)

    private class Fake(val replies: ArrayDeque<Result<SecretCardDto>>) : SecretCardApi {
        val saved = mutableListOf<SecretSaveRequest>()
        var cancelled = 0
        override suspend fun get(id: String): SecretCardDto = replies.first().getOrThrow()
        override suspend fun save(id: String, request: SecretSaveRequest): SecretCardDto { saved += request; return replies.removeFirst().getOrThrow() }
        override suspend fun cancel(id: String, nonce: String): SecretCardDto { cancelled++; return replies.removeFirst().getOrThrow() }
    }

    private fun controller(api: Fake, told: MutableList<SecretCardWire>, w: SecretCardWire = wire, c: SecretCardDto = card()) =
        SecretCardController(w, c, api) { told += it }

    @Test fun savingSendsOnlyTheFilledFieldsAndWipesWhatWasTyped() = runTest {
        val api = Fake(ArrayDeque(listOf(Result.success(card("done", 1, SecretOutcomeDto("connected", 412))))))
        val told = mutableListOf<SecretCardWire>()
        val c = controller(api, told)
        assertFalse(c.canSave)                                   // the token is required and empty
        c.type("token", "canary-secret-1")
        assertTrue(c.canSave)
        c.save()
        assertEquals(mapOf("url" to "http://paperless:8000", "token" to "canary-secret-1"), api.saved.single().values)
        assertEquals(nonce, api.saved.single().nonce)
        assertEquals("", c.value("token"))                       // nothing typed is held after the request is built
        assertEquals(SecretCardPhase.DONE, c.view.phase)
        assertEquals(412, c.view.outcome?.count)
        assertFalse(c.failed)
        assertEquals(listOf(wire), told)                         // one follow-up turn, and it carries the card id only
    }

    @Test fun aFailedCheckKeepsTheCardOpenAndOnlyTheSecretIsTypedAgain() = runTest {
        val api = Fake(ArrayDeque(listOf(Result.success(card("open", 1, SecretOutcomeDto("auth_failed"))))))
        val told = mutableListOf<SecretCardWire>()
        val c = controller(api, told)
        c.type("url", "http://other:9000"); c.type("token", "canary-secret-2")
        c.save()
        assertEquals(SecretCardPhase.OPEN, c.view.phase)
        assertEquals("auth_failed", c.view.outcome?.status)
        assertEquals("http://other:9000", c.value("url"))        // the address is kept (it is not a secret)
        assertEquals("", c.value("token"))                       // the key is not
        assertTrue(told.isEmpty())                               // no follow-up until the card is final
    }

    @Test fun aRefusedRequestLeavesNothingSavedAndTellsNobody() = runTest {
        val api = Fake(ArrayDeque(listOf(Result.failure(IllegalStateException("canary-secret-3 in a message")))))
        val told = mutableListOf<SecretCardWire>()
        val c = controller(api, told)
        c.type("token", "canary-secret-3")
        c.save()
        assertTrue(c.failed)
        assertEquals(SecretCardPhase.OPEN, c.view.phase)
        assertTrue(told.isEmpty())
        assertEquals("", c.value("token"))
    }

    @Test fun cancellingIsFinalAndTellsTheServerOnce() = runTest {
        val api = Fake(ArrayDeque(listOf(Result.success(card("cancelled", 0, SecretOutcomeDto("cancelled"))))))
        val told = mutableListOf<SecretCardWire>()
        val c = controller(api, told)
        c.cancel()
        assertEquals(1, api.cancelled)
        assertEquals(SecretCardPhase.CANCELLED, c.view.phase)
        assertEquals(1, told.size)
        c.cancel()                                               // a final card does nothing more
        assertEquals(1, api.cancelled); assertEquals(1, told.size)
    }

    @Test fun aCardFoundAlreadyFinalAsksForNoTurn() = runTest {
        val told = mutableListOf<SecretCardWire>()
        val c = controller(Fake(ArrayDeque()), told, c = card("done", 1, SecretOutcomeDto("connected")))
        assertEquals(SecretCardPhase.DONE, c.view.phase)
        assertTrue(told.isEmpty())
        assertFalse(c.canSave)
    }

    @Test fun theShareResultIsShownOnceAndNeverAnswersTheModel() = runTest {
        val w = SecretCardWire(id, nonce, SecretCardWire.KIND_SHARE_RESULT, "share")
        val told = mutableListOf<SecretCardWire>()
        val c = controller(Fake(ArrayDeque()), told, w, card("done", kind = "share_result", reveal = SecretRevealDto("https://share.example/x", "pw-canary", emptyList(), 7)))
        assertEquals("https://share.example/x", c.reveal?.link)
        c.wipe()
        assertEquals("https://share.example/x", c.reveal?.link)  // wiping the form does not lose the link the server hands out once
        assertTrue(told.isEmpty())
    }

    @Test fun nothingTypedSurvivesTheCardLeavingTheScreen() = runTest {
        val c = controller(Fake(ArrayDeque()), mutableListOf())
        c.type("token", "canary-secret-4")
        c.wipe()
        assertEquals("", c.value("token"))
        assertFalse(c.canSave)
    }

    @Test fun aMalformedReferenceIsNeverDrawn() = runTest {
        val api = Fake(ArrayDeque(listOf(Result.success(card()))))
        val reg = SecretCardRegistry { api }
        reg.ensure(SecretCardWire("bad", "zz", "connector_setup"))
        assertNull(reg.slot("bad"))
        reg.ensure(SecretCardWire(id, nonce, "unknown_kind"))
        assertNull(reg.slot(id))
        reg.ensure(wire)
        assertTrue(reg.slot(id) is SecretCardSlot.Ready)
        reg.clear()
        assertNull(reg.slot(id))
    }

    @Test fun theRegistryHandsTheFinishedCardToTheHost() = runTest {
        val base = Fake(ArrayDeque(listOf(Result.success(card("done", 1, SecretOutcomeDto("connected"))))))
        val api = object : SecretCardApi by base { override suspend fun get(id: String): SecretCardDto = card() }   // the card is found open
        val reg = SecretCardRegistry { api }
        val told = mutableListOf<SecretCardWire>()
        reg.onFinished = { told += it }
        reg.ensure(wire)
        val c = (reg.slot(id) as SecretCardSlot.Ready).controller
        c.type("token", "canary-secret-5")
        c.save()
        assertEquals(listOf(wire), told)
    }
}
