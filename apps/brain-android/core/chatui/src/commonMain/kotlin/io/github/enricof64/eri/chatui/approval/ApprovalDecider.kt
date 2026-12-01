// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.ApprovalRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException

/**
 * Sends ONE card decision (SPEC §26.3) and folds the answer into the approvals state: the single-card twin of
 * [ApprovalBatchRunner]. Shared by `ConversationViewModel` (Android) and `ChatHost` (iOS) so the two can no
 * longer drift apart; the host gives the state accessors and the network call, and does its own unlock (once per
 * approve, never for deny) BEFORE calling [decide].
 */
class ApprovalDecider(
    private val get: () -> InlineApprovalsUi,
    private val set: ((InlineApprovalsUi) -> InlineApprovalsUi) -> Unit,
    private val call: suspend (id: String, decision: String, nonce: String, remember: Boolean) -> ApprovalRequest,
) {
    /** The card has what a decision needs and none is on the way already. */
    fun canDecide(card: ApprovalCard): Boolean = card.nonce != null && card.id !in get().sending

    /** `remember` counts only for an approve of a card that offers it. Returns true when the server answered. */
    suspend fun decide(card: ApprovalCard, approve: Boolean, remember: Boolean = false): Boolean {
        val nonce = card.nonce ?: return false
        val id = card.id
        if (id in get().sending) return false
        set { InlineApprovalsUi.sending(it, id) }
        return try {
            val r = call(id, if (approve) ApprovalDecision.APPROVE else ApprovalDecision.DENY, nonce, approve && remember && card.canRemember)
            set { InlineApprovalsUi.confirmed(InlineApprovalsUi.decided(it, id, approve), id, r.status) }
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            set { InlineApprovalsUi.failed(it, id, ApprovalLogic.errorLabel(e.status, e.code)) }
            false
        } catch (_: Exception) {
            set { InlineApprovalsUi.failed(it, id, ApprovalLogic.errorLabel(0, null)) }
            false
        }
    }
}
