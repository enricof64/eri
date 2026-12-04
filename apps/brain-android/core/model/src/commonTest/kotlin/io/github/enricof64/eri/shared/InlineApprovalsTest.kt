// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.model.ApprovalSummary
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.InlineApprovals
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Approvals shown in the conversation (SPEC §26.3) and human outcomes. Fictional data. */
class InlineApprovalsTest {
    private val id = "a".repeat(32)
    private val nonce = "b".repeat(32)

    @Test
    fun decodesApprovalRequestAndUpdate() {
        val m = WsCodec.decodeServer(
            """{"type":"approval_request","conversation_id":"c1","approval":{"id":"$id","kind":"mcp",
               "title":"ERI media vuole usare «Importa» su Libreria","agent":"ERI media","params":{"film":4},
               "params_text":"film: 4","status":"pending","expires":2000000000,"can_approve":true,"nonce":"$nonce"}}""",
        )
        assertIs<ServerMessage.ApprovalRequested>(m)
        assertEquals("c1", m.conversationId)
        assertTrue(m.approval.actionable(nowMillis = 1_000_000_000_000))
        assertEquals("film: 4", m.approval.paramsText)
        val u = WsCodec.decodeServer(
            """{"type":"approval_update","approval":{"id":"$id","status":"executed","summary":"Importati: 4"}}""",
        )
        assertIs<ServerMessage.ApprovalUpdated>(u)
        assertEquals("Importati: 4", u.approval.summary)
    }

    @Test
    fun webCardWithoutNonceIsNotActionable() {
        val c = ApprovalCard(id = id, status = "pending", expires = 2e9, canApprove = false)
        assertFalse(c.actionable(1_000_000_000_000))
    }

    @Test
    fun pendingUpdatesMergeAndResolvedCardsLeaveTheFixedArea() {
        val first = ApprovalCard(id = id, title = "T", paramsText = "film: 4", status = "pending",
            expires = 2e9, canApprove = true, nonce = nonce)
        var cards = InlineApprovals.apply(emptyList(), first)
        cards = InlineApprovals.apply(cards, ApprovalCard(id = id, status = "pending", summary = "waiting"))
        assertEquals(1, cards.size)
        assertEquals("pending", cards[0].status)
        assertEquals("T", cards[0].title)
        assertEquals("film: 4", cards[0].paramsText)
        assertEquals(nonce, cards[0].nonce)
        cards = InlineApprovals.apply(cards, ApprovalCard(id = id, status = "executed", summary = "ok"))
        assertTrue(cards.isEmpty())
        val denied = InlineApprovals.decided(InlineApprovals.apply(emptyList(), first), id, approved = false)
        assertEquals("denied", denied[0].status)
        assertEquals(cards, InlineApprovals.apply(cards, ApprovalCard(id = "nope")))
    }

    @Test
    fun viewMessageEncodes() {
        val s = WsCodec.encode(ClientMessage.View(conversationId = "c1", visible = false))
        assertTrue("\"type\":\"view\"" in s && "\"visible\":false" in s && "\"conversation_id\":\"c1\"" in s, s)
    }

    @Test
    fun summaryIsHumanNeverRawJson() {
        assertEquals("Importati 4 film", ApprovalSummary.of("""{"summary":"Importati 4 film","importati":4}"""))
        assertEquals("Importati: 4 · Film: 2 (Natale A, Natale B)",
            ApprovalSummary.of("""{"importati":4,"saltati":[],"film":[{"title":"Natale A"},{"title":"Natale B"}]}"""))
        assertEquals("2 elementi: uno, due", ApprovalSummary.of("""[{"name":"uno"},{"name":"due"}]"""))
        assertNull(ApprovalSummary.of("""{"importati":4,"film":["""))
        assertEquals("Riavviato in 3 s.", ApprovalSummary.of("Riavviato in 3 s."))
        assertNull(ApprovalSummary.of(null))
        val r = ApprovalRequest(id = id, result = """{"importati":1}""")
        assertEquals("Importati: 1", r.humanResult)
        assertEquals("server", r.copy(summary = "server").humanResult)
        assertTrue(ApprovalSummary.details("""{"a":1}""")!!.contains("\n"))
    }

    @Test
    fun decidedLabelExplainsWhyThereAreNoButtons() {
        val fmt: (Long) -> String = { "22:33" }
        val now = 1_000_000_000_000L
        assertNull(ApprovalLogic.decidedLabel("pending", null, now + 60_000, now, fmt, "it"))
        assertEquals("Già approvata alle 22:33 ed eseguita.", ApprovalLogic.decidedLabel("executed", now, now + 60_000, now, fmt, "it"))
        assertEquals("Scaduta alle 22:33: non è stato eseguito nulla.", ApprovalLogic.decidedLabel("pending", null, now - 1, now, fmt, "it"))
        assertEquals("Già negata alle 22:33: non è stato eseguito nulla.", ApprovalLogic.decidedLabel("denied", now, now, now, fmt, "it"))
    }

    @Test
    fun registrationCarriesTheApp() {
        val s = BrainJson.encodeToString(PushRegistration.serializer(), PushRegistration("https://x/up1", "d1", app = "chat"))
        assertTrue("\"app\":\"chat\"" in s, s)
    }

    @Test
    fun browserCardCarriesPictureAndRememberWhilePending() {
        // SPEC §157.3: the page with the element outlined, «Consenti … per questa sessione»
        val m = WsCodec.decodeServer(
            """{"type":"approval_request","conversation_id":"c1","approval":{"id":"$id","kind":"browser",
               "title":"ERI Browser chiede conferma","status":"pending","expires":2000000000,"can_approve":true,
               "nonce":"$nonce","image":"/v1/app/approvals/$id/image",
               "remember":"Consenti su shop.example per questa sessione"}}""",
        )
        val card = assertIs<ServerMessage.ApprovalRequested>(m).approval
        assertEquals(id, card.imageId)
        assertTrue(card.canRemember)
        // a picture path that is not ours (another id, another host) is never fetched
        assertNull(card.copy(image = "/v1/app/approvals/${"c".repeat(32)}/image").imageId)
        assertNull(card.copy(image = "https://evil.example/x.jpg").imageId)
        val done = card.mergedWith(ApprovalCard(id = id, status = "executed"))
        assertEquals(card.image, done.image)
        assertFalse(done.canRemember)
        val body = BrainJson.encodeToString(io.github.enricof64.eri.shared.model.ApprovalDecision.serializer(),
            io.github.enricof64.eri.shared.model.ApprovalDecision("approve", nonce, remember = true))
        assertTrue("\"remember\":true" in body, body)
    }
}
