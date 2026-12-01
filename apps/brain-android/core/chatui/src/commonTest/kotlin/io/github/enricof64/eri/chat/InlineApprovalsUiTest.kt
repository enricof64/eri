// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.shared.model.ApprovalCard
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Approval cards in the open conversation (SPEC §26.3). Fictional data. */
class InlineApprovalsUiTest {
    private val id = "c".repeat(32)
    private val now = 1_000_000_000_000L
    private val card = ApprovalCard(id = id, title = "ERI media wants to use «Import»", status = "pending",
        expires = 2e9, canApprove = true, nonce = "d".repeat(32), conversationId = "conv-1")

    @Test fun onlyCardsOfTheOpenConversationAreShown() {
        var s = InlineApprovalsUi.received(InlineApprovalsUi(), card, "conv-2", "conv-1")
        assertTrue(s.cards.isEmpty())
        s = InlineApprovalsUi.received(s, card, null, null)
        assertTrue(s.cards.isEmpty(), "no conversation on screen: nothing shown")
        s = InlineApprovalsUi.received(s, card, "conv-1", "conv-1")
        assertEquals(1, s.cards.size)
        assertTrue(s.canAct(s.cards[0], now))
    }

    @Test fun sendingThenConfirmedRemovesTheCardAndIgnoresPendingReplay() {
        var s = InlineApprovalsUi.received(InlineApprovalsUi(), card, "conv-1", "conv-1")
        s = InlineApprovalsUi.sending(s, id)
        assertFalse(s.canAct(s.cards[0], now))
        s = InlineApprovalsUi.confirmed(InlineApprovalsUi.decided(s, id, approved = true), id, "approved")
        assertTrue(s.cards.isEmpty())
        // the server's update brings the outcome in words
        s = InlineApprovalsUi.received(s, ApprovalCard(id = id, status = "executed", summary = "Imported: 2"), "conv-1", "conv-1")
        assertTrue(s.cards.isEmpty())
        s = InlineApprovalsUi.received(s, card, "conv-1", "conv-1")
        assertTrue(s.cards.isEmpty(), "a stale replay cannot resurrect a resolved card")
    }

    @Test fun resolvedUpdateAlsoPreventsPendingReplay() {
        var s = InlineApprovalsUi.received(InlineApprovalsUi(), card.copy(status = "denied"), "conv-1", "conv-1")
        s = InlineApprovalsUi.received(s, card, "conv-1", "conv-1")
        assertTrue(s.cards.isEmpty())
        assertTrue(InlineApprovalsUi.cleared().resolved.isEmpty())
    }

    @Test fun aFailedDecisionKeepsTheButtonsWithTheError() {
        var s = InlineApprovalsUi.received(InlineApprovalsUi(), card, "conv-1", "conv-1")
        s = InlineApprovalsUi.failed(InlineApprovalsUi.sending(s, id), id, "expired")
        assertEquals("expired", s.errors[id])
        assertTrue(s.canAct(s.cards[0], now))
    }

    @Test fun aCardWithoutApproverTokenHasNoButtons() {
        val web = card.copy(canApprove = false, nonce = null)
        val s = InlineApprovalsUi.received(InlineApprovalsUi(), web, "conv-1", "conv-1")
        assertFalse(s.canAct(s.cards[0], now))
    }
}
