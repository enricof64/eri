// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.conversation

import io.github.enricof64.eri.shared.model.ApprovalCard
import io.github.enricof64.eri.shared.model.ApprovalGroups
import io.github.enricof64.eri.shared.model.ApprovalLayoutItem
import io.github.enricof64.eri.shared.model.BatchResponse
import io.github.enricof64.eri.shared.model.DecidedItem
import io.github.enricof64.eri.shared.model.GroupSelection
import io.github.enricof64.eri.shared.model.InlineApprovals

/** Why a whole batch call was refused (never the server's text). */
enum class GroupCallError { RATE, TOO_BIG, OFFLINE, FORBIDDEN, GENERIC }

/**
 * The person's side of one group (SPEC §312): ticks, the call in flight and its id, what was decided and the items
 * the server did not apply. [batchKey] = decision + items of the call whose [batchId] is kept for a retry.
 */
data class GroupUi(
    val selection: GroupSelection = GroupSelection(),
    val batchId: String? = null,
    val batchKey: String? = null,
    val sending: Boolean = false,
    val decided: List<DecidedItem> = emptyList(),
    /** item id -> error code of an item the server did NOT apply (it stays pending). */
    val failed: Map<String, String> = emptyMap(),
    /** `result` -> how many, over every call of this group. */
    val counts: Map<String, Int> = emptyMap(),
    val callError: GroupCallError? = null,
)

/** What the list under the messages shows: a single card, one group, or the result of a decided group. */
sealed interface ApprovalRow {
    val key: String
    data class Single(val card: ApprovalCard) : ApprovalRow { override val key get() = "approval-${card.id}" }
    data class Group(val group: io.github.enricof64.eri.shared.model.ApprovalGroup, val ui: GroupUi) : ApprovalRow { override val key get() = "approval-group-${group.id}" }
    /** A group nothing is waiting in any more: its result stays until dismissed. */
    data class Result(val id: String, val ui: GroupUi) : ApprovalRow { override val key get() = "approval-group-${id}" }
}

/**
 * Approval cards shown in the open conversation (SPEC §26.3) and their local
 * state: a decision in flight, the error of the last attempt. Pure: the view
 * model applies these transitions, the tests check them.
 * SPEC §312: pending cards of a group are ONE card ([rows]); [groups] holds each group's ticks and results.
 */
data class InlineApprovalsUi(
    val cards: List<ApprovalCard> = emptyList(),
    /** Requests whose decision is being sent. */
    val sending: Set<String> = emptySet(),
    /** id → readable error of the last attempt. */
    val errors: Map<String, String> = emptyMap(),
    /** Authoritative outcomes: a stale pending replay must not revive a card. */
    val resolved: Set<String> = emptySet(),
    val groups: Map<String, GroupUi> = emptyMap(),
) {
    /** Can the buttons be pressed for [card] now? */
    fun canAct(card: ApprovalCard, nowMillis: Long): Boolean = card.id !in sending && card.actionable(nowMillis)

    /** The rows to show: groups merged, single cards as before, then the results of groups with nothing left to decide. */
    fun rows(nowMillis: Long): List<ApprovalRow> {
        val layout = ApprovalGroups.layout(cards, nowMillis)
        val shown = HashSet<String>()
        val out = ArrayList<ApprovalRow>()
        for (l in layout) when (l) {
            is ApprovalLayoutItem.Single -> out += ApprovalRow.Single(l.card)
            is ApprovalLayoutItem.Group -> { shown += l.group.id; out += ApprovalRow.Group(l.group, groups[l.group.id] ?: GroupUi()) }
        }
        for ((id, g) in groups) if (id !in shown && (g.decided.isNotEmpty() || g.callError != null)) out += ApprovalRow.Result(id, g)
        return out
    }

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
            return synced(s.copy(cards = InlineApprovals.apply(s.cards, card), errors = errors,
                resolved = if (card.status == "pending") s.resolved else s.resolved + card.id))
        }

        /** Ticks follow the members that arrive and leave; a higher-risk newcomer starts unselected. */
        fun synced(s: InlineApprovalsUi): InlineApprovalsUi {
            val members = s.cards.filter { it.status == "pending" && it.groupKey != null }.groupBy { it.groupKey!! }
            val groups = s.groups.toMutableMap()
            for ((id, cs) in members) {
                val g = groups[id] ?: GroupUi()
                groups[id] = g.copy(selection = ApprovalGroups.sync(g.selection, cs.filter { !it.fingerprint.isNullOrBlank() }))
            }
            return s.copy(groups = groups)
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

        // ── groups (SPEC §312) ─────────────────────────────────────────────────

        fun toggle(s: InlineApprovalsUi, groupId: String, id: String) =
            s.withGroup(groupId) { it.copy(selection = ApprovalGroups.toggle(it.selection, id)) }

        fun selectAll(s: InlineApprovalsUi, groupId: String, all: Boolean) =
            s.withGroup(groupId) { g ->
                val cs = s.cards.filter { it.groupKey == groupId && it.status == "pending" }
                g.copy(selection = ApprovalGroups.setAll(g.selection, cs, all))
            }

        /** A decision call starts; [key] (decision + items) keeps the same [batchId] for a retry of the same decision. */
        fun groupSending(s: InlineApprovalsUi, groupId: String, key: String, newId: () -> String): Pair<InlineApprovalsUi, String> {
            val g = s.groups[groupId] ?: GroupUi()
            val id = if (g.batchKey == key && g.batchId != null) g.batchId else newId()
            return s.withGroup(groupId) { it.copy(batchId = id, batchKey = key, sending = true, callError = null) } to id
        }

        /** The whole call was refused or never arrived: nothing changed; the id stays for the retry. */
        fun groupFailed(s: InlineApprovalsUi, groupId: String, error: GroupCallError) =
            s.withGroup(groupId) { it.copy(sending = false, callError = error) }

        /** The per-item answer: decided items leave the pending list; an `error` item stays with its code. */
        fun groupDone(s: InlineApprovalsUi, groupId: String, response: BatchResponse): InlineApprovalsUi {
            val a = ApprovalGroups.apply(s.cards, response.results)
            val done = a.decided.map { it.id }.toSet()
            val after = s.copy(cards = a.cards, resolved = s.resolved + done, sending = s.sending - done)
            return after.withGroup(groupId) { g ->
                g.copy(sending = false, batchId = null, batchKey = null, callError = null,
                    decided = g.decided.filterNot { it.id in done } + a.decided,
                    failed = (g.failed - done) + a.failed,
                    counts = (g.counts.keys + a.counts.keys).associateWith { (g.counts[it] ?: 0) + (a.counts[it] ?: 0) },
                    selection = ApprovalGroups.unselectChanged(g.selection, a.failed))
            }
        }

        /** «Dismiss» on the result of a group. */
        fun dismissGroup(s: InlineApprovalsUi, groupId: String) = s.copy(groups = s.groups - groupId)

        private fun InlineApprovalsUi.withGroup(id: String, change: (GroupUi) -> GroupUi) =
            copy(groups = groups + (id to change(groups[id] ?: GroupUi())))
    }
}
