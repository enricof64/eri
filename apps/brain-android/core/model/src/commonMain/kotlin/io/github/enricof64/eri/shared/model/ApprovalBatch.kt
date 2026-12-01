// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.random.Random

/** One item of `POST /v1/app/approvals/batch` (SPEC §312.2). */
@Serializable
data class BatchItem(
    val id: String,
    val nonce: String,
    /** `approve` | `deny`. */
    val decision: String,
    /** What the card showed, echoed back: the server refuses the item when the action changed (`changed`). */
    val fingerprint: String,
    /** Only on a higher-risk item the person ticked herself. */
    @SerialName("confirm_higher") val confirmHigher: Boolean? = null,
)

@Serializable
data class BatchRequest(
    @SerialName("group_id") val groupId: String,
    /** Generated once per decision and kept for a retry: a repeat then executes nothing twice (SPEC §218). */
    @SerialName("batch_id") val batchId: String,
    val items: List<BatchItem>,
)

/** `approved` | `denied` | `expired` | `already_decided` | `error` (with [code]). */
@Serializable
data class BatchItemResult(
    val id: String = "",
    val result: String = "error",
    val status: String? = null,
    val code: String? = null,
    val replayed: Boolean? = null,
)

@Serializable
data class BatchResponse(
    @SerialName("batch_id") val batchId: String = "",
    @SerialName("group_id") val groupId: String = "",
    val counts: Map<String, Int> = emptyMap(),
    val results: List<BatchItemResult> = emptyList(),
)

/** Cards of one group the person can decide together. */
data class ApprovalGroup(val id: String, val title: String, val cards: List<ApprovalCard>)

/** What the chat shows for the list of cards: a single card, or ONE card for a group. */
sealed interface ApprovalLayoutItem {
    data class Single(val card: ApprovalCard) : ApprovalLayoutItem
    data class Group(val group: ApprovalGroup) : ApprovalLayoutItem
}

/** A member already decided by a batch: what stays on the group card as its result. */
data class DecidedItem(
    val id: String, val label: String, val paramsText: String,
    /** `approved` | `denied` | `expired` | `already_decided`. */
    val result: String, val status: String? = null,
)

/** The person's ticks on a group: [on] selected, [seen] members already offered (so her own choice is kept). */
data class GroupSelection(val on: Set<String> = emptySet(), val seen: Set<String> = emptySet())

/**
 * SPEC §312 grouping and batch decision, a 1:1 port of the web's `approvals.js`. Pure: nothing here
 * touches the network or the clock.
 */
object ApprovalGroups {
    const val BATCH_MAX = 50

    /**
     * Two or more PENDING cards of one group that this client can decide and that carry a fingerprint become
     * one [ApprovalLayoutItem.Group] (placed where the first member is); everything else stays single, as an
     * old client would show it. ERI Code approvals are never grouped.
     */
    fun layout(cards: List<ApprovalCard>, nowMillis: Long): List<ApprovalLayoutItem> {
        val byGroup = LinkedHashMap<String, MutableList<ApprovalCard>>()
        for (c in cards) {
            val g = c.groupKey ?: continue
            if (!c.fingerprint.isNullOrBlank() && c.status == "pending" && c.actionable(nowMillis)) byGroup.getOrPut(g) { mutableListOf() }.add(c)
        }
        val out = ArrayList<ApprovalLayoutItem>()
        val placed = HashSet<String>()
        for (c in cards) {
            val key = c.groupKey
            val g = key?.let { byGroup[it] }
            if (key != null && g != null && g.size >= 2 && g.any { it.id == c.id }) {
                if (placed.add(key)) out += ApprovalLayoutItem.Group(ApprovalGroup(key, g.first().groupTitle.orEmpty(), g.take(BATCH_MAX)))
                continue
            }
            out += ApprovalLayoutItem.Single(c)
        }
        return out
    }

    /** Every member selected except a higher-risk one; keeps the person's own choices when members arrive or leave. */
    fun sync(state: GroupSelection, cards: List<ApprovalCard>): GroupSelection {
        val ids = cards.map { it.id }.toSet()
        val on = state.on.filter { it in ids }.toMutableSet()
        val seen = state.seen.filter { it in ids }.toMutableSet()
        for (c in cards) {
            if (c.id in seen) continue
            seen += c.id
            if (!c.higherRisk) on += c.id
        }
        return GroupSelection(on, seen)
    }

    fun toggle(state: GroupSelection, id: String): GroupSelection =
        state.copy(on = if (id in state.on) state.on - id else state.on + id)

    /** «Select all» never selects a higher-risk item; «none» clears. */
    fun setAll(state: GroupSelection, cards: List<ApprovalCard>, all: Boolean): GroupSelection =
        state.copy(on = if (all) cards.filter { !it.higherRisk }.map { it.id }.toSet() else emptySet())

    /** 8-64 chars of `A-Za-z0-9_-`. */
    fun newBatchId(random: Random = Random): String {
        val chars = "abcdefghijklmnopqrstuvwxyz0123456789"
        return "b" + CharArray(24) { chars[random.nextInt(chars.length)] }.concatToString()
    }

    /**
     * The body of `POST /v1/app/approvals/batch`: `approve` = the selected ones (a higher-risk one that is
     * selected carries `confirm_higher`: it was a real tap), `deny` = every card of the group (or just [only]); [ids] = exactly the items a confirmation listed (a member that arrived meanwhile is NOT in it). Null when empty.
     */
    fun request(group: ApprovalGroup, selection: GroupSelection, decision: String, batchId: String, only: String? = null, ids: Set<String>? = null): BatchRequest? {
        val pick = when {
            ids != null -> group.cards.filter { it.id in ids } // exactly what the confirmation sheet listed
            only != null -> group.cards.filter { it.id == only } // «Deny» on one row: a batch of one
            decision == ApprovalDecision.APPROVE -> group.cards.filter { it.id in selection.on }
            else -> group.cards
        }
        if (pick.isEmpty() || pick.size > BATCH_MAX) return null
        return BatchRequest(group.id, batchId, pick.mapNotNull { c ->
            val nonce = c.nonce ?: return@mapNotNull null
            val fp = c.fingerprint ?: return@mapNotNull null
            BatchItem(c.id, nonce, decision, fp, if (decision == ApprovalDecision.APPROVE && c.higherRisk) true else null)
        }).takeIf { it.items.isNotEmpty() }
    }

    /** What applying a batch answer does to the list of cards. */
    data class Applied(
        /** The cards still waiting (an `error` item stays, with its code in [failed]). */
        val cards: List<ApprovalCard>,
        val decided: List<DecidedItem>,
        /** id -> error code of the items that were NOT applied. */
        val failed: Map<String, String>,
        /** `result` -> how many. */
        val counts: Map<String, Int>,
    )

    /**
     * Applies the per-item results: approved / denied / expired leave the pending list and become [DecidedItem]s;
     * `already_decided` takes the server's status (still pending = stays); an `error` keeps the card pending
     * with its code (`changed`: also unselected, see [unselectChanged]).
     */
    fun apply(cards: List<ApprovalCard>, results: List<BatchItemResult>): Applied {
        val counts = LinkedHashMap<String, Int>()
        val failed = LinkedHashMap<String, String>()
        val decided = ArrayList<DecidedItem>()
        val gone = HashSet<String>()
        for (r in results) {
            counts[r.result] = (counts[r.result] ?: 0) + 1
            val card = cards.firstOrNull { it.id == r.id } ?: continue
            when {
                r.result == "error" -> failed[r.id] = r.code?.takeIf { it.isNotBlank() } ?: "error"
                r.result == "already_decided" && r.status == "pending" -> Unit
                else -> {
                    gone += r.id
                    decided += DecidedItem(r.id, card.title.ifBlank { card.text }, card.paramsText, r.result, r.status)
                }
            }
        }
        return Applied(cards.filterNot { it.id in gone }, decided, failed, counts)
    }

    /** An item the server found `changed` must be ticked again by the person. */
    fun unselectChanged(state: GroupSelection, failed: Map<String, String>): GroupSelection =
        state.copy(on = state.on - failed.filterValues { it == "changed" }.keys)

    /** The i18n key of an item error code. */
    fun errorKey(code: String?): String =
        if (code in setOf("not_found", "not_in_group", "no_batch", "changed", "individual_confirmation_required", "nonce")) code!! else "error"
}
