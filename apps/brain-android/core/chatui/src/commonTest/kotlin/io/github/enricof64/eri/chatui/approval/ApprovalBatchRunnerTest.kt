// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.chat.conversation.GroupCallError
import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.chat.conversation.ApprovalRow
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLayoutItem
import io.github.enricof64.eri.shared.model.BatchItemResult
import io.github.enricof64.eri.shared.model.BatchRequest
import io.github.enricof64.eri.shared.model.BatchResponse
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** SPEC §312: the batch decision end to end on the state, with a fake server. Fictional data. */
class ApprovalBatchRunnerTest {
    private val gid = "9".repeat(24)
    private fun hex(n: Int) = n.toString(16).padStart(32, '0')
    private val far = 4_000_000_000_000L
    private fun card(n: Int, risk: String = "normal") = ApprovalCard(id = hex(n), kind = "mcp", title = "Request $n", paramsText = "title: $n",
        expires = 4_000_000_000.0, canApprove = true, nonce = hex(n + 1000), groupId = gid, groupTitle = "Request book",
        risk = risk, fingerprint = "f".repeat(16), conversationId = "c1")

    private fun state(vararg c: ApprovalCard): InlineApprovalsUi =
        c.fold(InlineApprovalsUi()) { s, x -> InlineApprovalsUi.received(s, x, "c1", "c1") }

    private class Harness(var s: InlineApprovalsUi, val answer: (BatchRequest) -> BatchResponse) {
        val calls = mutableListOf<BatchRequest>()
        val runner = ApprovalBatchRunner(get = { s }, set = { f -> s = f(s) }, call = { calls += it; answer(it) })
    }

    private fun group(h: Harness) = (h.s.rows(1_000).first() as ApprovalRow.Group).group

    @Test
    fun cardsOfAGroupAreOneRowWithTheRightTicks() {
        val s = state(card(1), card(2, "higher"), card(3))
        val rows = s.rows(1_000)
        assertEquals(1, rows.size)
        assertEquals(setOf(hex(1), hex(3)), s.groups[gid]!!.selection.on)
    }

    @Test
    fun approveSelectedSendsOneCallAndMovesDecidedItemsToTheResult() = runTest {
        val h = Harness(state(card(1), card(2), card(3))) { r -> BatchResponse(r.batchId, r.groupId, mapOf("approved" to 2, "error" to 1),
            r.items.map { if (it.id == hex(3)) BatchItemResult(it.id, "error", code = "changed") else BatchItemResult(it.id, "approved", "approved") }) }
        h.s = InlineApprovalsUi.toggle(h.s, gid, hex(3)).let { InlineApprovalsUi.toggle(it, gid, hex(3)) } // ticked again: still on
        assertTrue(h.runner.decide(group(h), ApprovalDecision.APPROVE))
        assertEquals(1, h.calls.size)
        assertEquals(3, h.calls[0].items.size)
        assertTrue(h.calls[0].items.all { it.fingerprint == "f".repeat(16) && it.confirmHigher == null })
        val ui = h.s.groups[gid]!!
        assertEquals(listOf(hex(3)), h.s.cards.map { it.id })
        assertEquals(mapOf(hex(3) to "changed"), ui.failed)
        assertEquals(2, ui.decided.size)
        assertFalse(hex(3) in ui.selection.on) // `changed`: the person must tick it again
        assertFalse(ui.sending)
        // a late pending replay of a decided item does not revive it
        val again = InlineApprovalsUi.received(h.s, card(1), "c1", "c1")
        assertEquals(listOf(hex(3)), again.cards.map { it.id })
        // the group card is gone (one member left) but its result stays until dismissed
        val rows = h.s.rows(1_000)
        assertTrue(rows.any { it is ApprovalRow.Single } && rows.any { it is ApprovalRow.Result })
        assertTrue(InlineApprovalsUi.dismissGroup(h.s, gid).rows(1_000).none { it is ApprovalRow.Result })
    }

    @Test
    fun aHigherRiskItemIsApprovedOnlyAfterTheRealTickAndCarriesConfirmHigher() = runTest {
        val h = Harness(state(card(1), card(2, "higher"))) { r -> BatchResponse(r.batchId, r.groupId, emptyMap(), r.items.map { BatchItemResult(it.id, "approved", "approved") }) }
        h.runner.decide(group(h), ApprovalDecision.APPROVE)
        assertEquals(listOf(hex(1)), h.calls.single().items.map { it.id }) // the higher one was never ticked
        val h2 = Harness(InlineApprovalsUi.toggle(state(card(1), card(2, "higher")), gid, hex(2))) { r -> BatchResponse(r.batchId, r.groupId, emptyMap(), emptyList()) }
        h2.runner.decide(group(h2), ApprovalDecision.APPROVE)
        assertEquals(listOf(true), h2.calls.single().items.filter { it.id == hex(2) }.map { it.confirmHigher })
    }

    @Test
    fun aFailedCallKeepsTheBatchIdForTheRetryAndANewDecisionGetsANewOne() = runTest {
        var fail = true
        val h = Harness(state(card(1), card(2))) { r ->
            if (fail) throw BrainApiException(0, "net", "")
            BatchResponse(r.batchId, r.groupId, emptyMap(), r.items.map { BatchItemResult(it.id, "approved", "approved", replayed = true) })
        }
        assertFalse(h.runner.decide(group(h), ApprovalDecision.APPROVE))
        assertEquals(GroupCallError.OFFLINE, h.s.groups[gid]!!.callError)
        assertEquals(2, h.s.cards.size) // nothing was decided
        fail = false
        assertTrue(h.runner.decide(group(h), ApprovalDecision.APPROVE))
        assertEquals(h.calls[0].batchId, h.calls[1].batchId)
        // another decision (deny of what is left) is another id
        val h2 = Harness(state(card(1), card(2))) { r -> BatchResponse(r.batchId, r.groupId, emptyMap(), emptyList()) }
        h2.runner.decide(group(h2), ApprovalDecision.APPROVE)
        h2.runner.decide(group(h2), ApprovalDecision.DENY)
        assertTrue(h2.calls[0].batchId != h2.calls[1].batchId)
    }

    @Test
    fun denyOfOneRowIsABatchOfOneAndDenyAllCoversEveryone() = runTest {
        val h = Harness(state(card(1), card(2), card(3))) { r -> BatchResponse(r.batchId, r.groupId, emptyMap(), r.items.map { BatchItemResult(it.id, "denied", "denied") }) }
        h.runner.decide(group(h), ApprovalDecision.DENY, only = hex(2))
        assertEquals(listOf(hex(2)), h.calls[0].items.map { it.id })
        assertEquals(listOf(hex(1), hex(3)), h.s.cards.map { it.id })
        // two left: still a group; deny all
        h.runner.decide(group(h), ApprovalDecision.DENY)
        assertEquals(2, h.calls[1].items.size)
        assertTrue(h.calls[1].items.all { it.decision == "deny" })
        assertTrue(h.s.cards.isEmpty())
    }

    @Test
    fun aMemberThatArrivesWhileTheSheetIsOpenIsNotApproved() = runTest {
        val h = Harness(state(card(1), card(2))) { r -> BatchResponse(r.batchId, r.groupId, emptyMap(), r.items.map { BatchItemResult(it.id, "approved", "approved") }) }
        val shown = group(h).cards.map { it.id }.toSet() // what the confirmation sheet listed
        h.s = InlineApprovalsUi.received(h.s, card(3), "c1", "c1") // arrives meanwhile and is auto-ticked
        assertTrue(hex(3) in h.s.groups[gid]!!.selection.on)
        h.runner.decide(group(h), ApprovalDecision.APPROVE, ids = shown)
        assertEquals(listOf(hex(1), hex(2)), h.calls.single().items.map { it.id })
        assertEquals(listOf(hex(3)), h.s.cards.map { it.id }) // still waiting, to be seen and decided
    }

    @Test
    fun refusedCallsMapToReadableErrors() {
        assertEquals(GroupCallError.RATE, ApprovalBatchRunner.errorOf(BrainApiException(429, "approvals.batch_rate", "")))
        assertEquals(GroupCallError.TOO_BIG, ApprovalBatchRunner.errorOf(BrainApiException(422, "approvals.batch_too_big", "")))
        assertEquals(GroupCallError.FORBIDDEN, ApprovalBatchRunner.errorOf(BrainApiException(403, "x", "")))
        assertEquals(GroupCallError.GENERIC, ApprovalBatchRunner.errorOf(IllegalStateException()))
    }

    @Test
    fun anExpiredGroupFallsBackToSingleCards() {
        val s = state(card(1), card(2))
        val rows = s.rows(5_000_000_000_000L)
        assertTrue(rows.all { it is ApprovalRow.Single })
        assertNotNull(rows.firstOrNull())
        assertTrue(ApprovalLayoutItem.Single::class.isInstance(ApprovalLayoutItem.Single(card(1))))
    }
}
