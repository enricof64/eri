// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.approval

import io.github.enricof64.eri.chat.conversation.GroupCallError
import io.github.enricof64.eri.chat.conversation.InlineApprovalsUi
import io.github.enricof64.eri.shared.model.ApprovalGroup
import io.github.enricof64.eri.shared.model.ApprovalGroups
import io.github.enricof64.eri.shared.model.BatchRequest
import io.github.enricof64.eri.shared.model.BatchResponse
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.CancellationException

/**
 * Sends ONE group decision (SPEC §312.2) and folds the answer into the approvals state. Shared by Android and iOS:
 * the host gives the state accessors and the network call; the unlock (once per approve call, never for deny) is the
 * host's, before it calls [decide]. `batch_id` is generated once per decision and kept for a retry of the same one.
 */
class ApprovalBatchRunner(
    private val get: () -> InlineApprovalsUi,
    private val set: ((InlineApprovalsUi) -> InlineApprovalsUi) -> Unit,
    private val call: suspend (BatchRequest) -> BatchResponse,
    private val newBatchId: () -> String = { ApprovalGroups.newBatchId() },
) {
    /** `decision` = approve | deny; [only] = deny of one row; [ids] = the items the confirmation sheet showed (approve ONLY those, still pending). Returns true when the server answered. */
    suspend fun decide(group: ApprovalGroup, decision: String, only: String? = null, ids: Set<String>? = null): Boolean {
        val ui = get().groups[group.id] ?: io.github.enricof64.eri.chat.conversation.GroupUi()
        if (ui.sending) return false
        // the cards as they are NOW (a member may have arrived or left while the sheet was open)
        val fresh = get().cards.filter { it.groupKey == group.id && it.status == "pending" && !it.fingerprint.isNullOrBlank() }
        val current = group.copy(cards = fresh)
        val probe = ApprovalGroups.request(current, ui.selection, decision, "b0000000", only, ids) ?: return false
        val key = decision + ":" + probe.items.joinToString(",") { it.id + (if (it.confirmHigher == true) "!" else "") }
        var id = ""
        set { s -> InlineApprovalsUi.groupSending(s, group.id, key, newBatchId).also { id = it.second }.first }
        val request = probe.copy(batchId = id)
        return try {
            val r = call(request)
            set { InlineApprovalsUi.groupDone(it, group.id, r) }
            true
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            set { InlineApprovalsUi.groupFailed(it, group.id, errorOf(e)) }
            false
        }
    }

    companion object {
        fun errorOf(e: Throwable): GroupCallError {
            val api = e as? BrainApiException ?: return GroupCallError.GENERIC
            return when {
                api.isNetwork -> GroupCallError.OFFLINE
                api.status == 429 -> GroupCallError.RATE
                api.status == 422 -> GroupCallError.TOO_BIG
                api.status == 401 || api.status == 403 -> GroupCallError.FORBIDDEN
                else -> GroupCallError.GENERIC
            }
        }
    }
}
