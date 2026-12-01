// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.chat.conversation.ReattachPolicy
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** One card decision shared by Android and iOS, with a fake server. Fictional data. */
class ApprovalDeciderTest {
    private fun hex(n: Int) = n.toString(16).padStart(32, '0')
    private fun card(n: Int, nonce: String? = hex(n + 1000), canRemember: Boolean = true) = ApprovalCard(id = hex(n), kind = "mcp", title = "Request $n",
        paramsText = "title: $n", expires = 4_000_000_000.0, canApprove = true, nonce = nonce, risk = "normal", conversationId = "c1", remember = if (canRemember) "always" else null)

    private class Harness(var s: InlineApprovalsUi, val answer: suspend (String, String, String, Boolean) -> ApprovalRequest) {
        val calls = mutableListOf<List<Any>>()
        val decider = ApprovalDecider(get = { s }, set = { f -> s = f(s) }, call = { id, d, n, r -> calls += listOf(id, d, n, r); answer(id, d, n, r) })
    }

    private fun state(c: ApprovalCard) = InlineApprovalsUi.received(InlineApprovalsUi(), c, "c1", "c1")

    @Test
    fun approveSendsTheNonceAndTheCardLeavesTheList() = runTest {
        val c = card(1)
        val h = Harness(state(c)) { id, _, _, _ -> ApprovalRequest(id = id, status = "executed") }
        assertTrue(h.decider.decide(c, approve = true))
        assertEquals(listOf<Any>(hex(1), ApprovalDecision.APPROVE, hex(1001), false), h.calls.single())
        assertTrue(h.s.cards.isEmpty())
        assertTrue(hex(1) in h.s.resolved)
        assertTrue(h.s.sending.isEmpty())
    }

    @Test
    fun rememberCountsOnlyForAnApproveOfACardThatOffersIt() = runTest {
        val ok = Harness(state(card(1))) { id, _, _, _ -> ApprovalRequest(id = id, status = "executed") }
        ok.decider.decide(card(1), approve = true, remember = true)
        assertEquals(true, ok.calls.single()[3])
        val deny = Harness(state(card(2))) { id, _, _, _ -> ApprovalRequest(id = id, status = "denied") }
        deny.decider.decide(card(2), approve = false, remember = true)
        assertEquals(false, deny.calls.single()[3])
        val no = Harness(state(card(3, canRemember = false))) { id, _, _, _ -> ApprovalRequest(id = id, status = "executed") }
        no.decider.decide(card(3, canRemember = false), approve = true, remember = true)
        assertEquals(false, no.calls.single()[3])
    }

    @Test
    fun aCardWithoutNonceOrAlreadySendingIsNotSent() = runTest {
        val h = Harness(state(card(1, nonce = null))) { id, _, _, _ -> ApprovalRequest(id = id) }
        assertFalse(h.decider.canDecide(card(1, nonce = null)))
        assertFalse(h.decider.decide(card(1, nonce = null), approve = true))
        val c = card(2)
        val h2 = Harness(InlineApprovalsUi.sending(state(c), hex(2))) { id, _, _, _ -> ApprovalRequest(id = id) }
        assertFalse(h2.decider.canDecide(c))
        assertFalse(h2.decider.decide(c, approve = true))
        assertTrue(h.calls.isEmpty() && h2.calls.isEmpty())
    }

    @Test
    fun aFailedCallKeepsTheCardAndShowsTheError() = runTest {
        val c = card(1)
        val h = Harness(state(c)) { _, _, _, _ -> throw BrainApiException(0, "network", "down") }
        assertFalse(h.decider.decide(c, approve = true))
        assertEquals(listOf(hex(1)), h.s.cards.map { it.id })
        assertTrue(h.s.sending.isEmpty())
        assertTrue(hex(1) in h.s.errors)
    }

    @Test
    fun reattachPausesAreOneTwoFourSeconds() {
        assertEquals(listOf(0L, 1_000L, 2_000L, 4_000L), (0..3).map { ReattachPolicy.pauseBeforeMs(it) })
        assertEquals(3, ReattachPolicy.TRIES)
    }
}
