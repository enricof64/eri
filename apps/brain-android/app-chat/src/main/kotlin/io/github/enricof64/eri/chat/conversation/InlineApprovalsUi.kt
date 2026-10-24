package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.InlineApprovals

/**
 * Approval cards shown in the open conversation (SPEC §26.3) and their local
 * state: a decision in flight, the error of the last attempt. Pure: the view
 * model applies these transitions, the tests check them.
 */
data class InlineApprovalsUi(
    val cards: List<ApprovalCard> = emptyList(),
    /** Requests whose decision is being sent. */
    val sending: Set<String> = emptySet(),
    /** id → readable error of the last attempt. */
    val errors: Map<String, String> = emptyMap(),
    /** Authoritative outcomes: a stale pending replay must not revive a card. */
    val resolved: Set<String> = emptySet(),
) {
    /** Can the buttons be pressed for [card] now? */
    fun canAct(card: ApprovalCard, nowMillis: Long): Boolean = card.id !in sending && card.actionable(nowMillis)

    companion object {
        /**
         * A request or update from the server. Only cards of [currentConversation]
         * are kept (another conversation's request belongs elsewhere: its push).
         */
        fun received(s: InlineApprovalsUi, card: ApprovalCard, messageConversation: String?, currentConversation: String?): InlineApprovalsUi {
            val cid = messageConversation ?: card.conversationId
            if (currentConversation == null || (cid != null && cid != currentConversation)) return s
            if (card.status == "pending" && card.id in s.resolved) return s
            val errors = if (card.status != "pending") s.errors - card.id else s.errors
            return s.copy(cards = InlineApprovals.apply(s.cards, card), errors = errors,
                resolved = if (card.status == "pending") s.resolved else s.resolved + card.id)
        }

        fun sending(s: InlineApprovalsUi, id: String) = s.copy(sending = s.sending + id, errors = s.errors - id)

        fun decided(s: InlineApprovalsUi, id: String, approved: Boolean) =
            s.copy(cards = InlineApprovals.decided(s.cards, id, approved), sending = s.sending - id)

        /** The server returned the request after the decision (authoritative status). */
        fun confirmed(s: InlineApprovalsUi, id: String, status: String) =
            s.copy(cards = if (status == "pending") s.cards.map { if (it.id == id) it.copy(status = status, nonce = null) else it }
                           else s.cards.filterNot { it.id == id }, sending = s.sending - id,
                resolved = if (status == "pending") s.resolved else s.resolved + id)

        fun failed(s: InlineApprovalsUi, id: String, error: String) = s.copy(sending = s.sending - id, errors = s.errors + (id to error))

        /** Another conversation was opened: its cards come again from the server. */
        fun cleared() = InlineApprovalsUi()
    }
}
