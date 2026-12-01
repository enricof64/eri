// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonPrimitive

/** One line of a frozen call: `name: value`, the value already redacted by the server and clipped here. */
data class ProposalParamLine(val name: String, val value: String)

/** One agent's proposals waiting, the unit of the inbox. */
data class ProposalGroup(val agentId: String, val name: String, val rows: List<AgentProposal>)

/** Why a decision on a proposal failed, so the screen words it precisely (never the server's English text). */
enum class ProposalFailure { AlreadyDecided, OnlyOwner, Gone, Offline, Other, NotUnlocked, NoLock }

/** The pure rules of the proposals inbox (brain-assist SPEC §264, §423): a port of the web's `proposals.js`. */
object ProposalRules {
    private const val MAX_LINES = 12
    private const val MAX_VALUE = 240

    /** Rows grouped by agent: the biggest queue first, the oldest proposal first inside a group. Rows without an id are dropped. */
    fun group(rows: List<AgentProposal>, agentId: String? = null): List<ProposalGroup> =
        rows.filter { it.id.isNotBlank() && (agentId == null || it.agentId == agentId) }
            .groupBy { it.agentId }
            .map { (id, list) -> ProposalGroup(id, list.firstOrNull { it.agentName.isNotBlank() }?.agentName.orEmpty(), list.sortedBy { it.created }) }
            .sortedWith(compareByDescending<ProposalGroup> { it.rows.size }.thenBy { it.name.lowercase() })

    /** The frozen call as readable lines (at most 12, values clipped to 240). Nested values are shown as compact JSON. */
    fun lines(params: Map<String, JsonElement>): List<ProposalParamLine> =
        params.entries.take(MAX_LINES).map { (k, v) -> ProposalParamLine(k, clip(show(v))) }

    private fun show(v: JsonElement): String = when (v) {
        is JsonNull -> "null"
        is JsonPrimitive -> v.content
        else -> v.toString()
    }

    private fun clip(s: String) = if (s.length > MAX_VALUE) s.take(MAX_VALUE - 1) + "…" else s

    /** `m`, `h` or `d` and the count, for an age in seconds (a minute at least). */
    fun age(seconds: Long): Pair<Char, Int> {
        val s = seconds.coerceAtLeast(0)
        return when {
            s < 3600 -> 'm' to (s / 60).toInt().coerceAtLeast(1)
            s < 86400 -> 'h' to (s / 3600).toInt()
            else -> 'd' to (s / 86400).toInt()
        }
    }

    /** The server's `age_s` when it sent one, else computed from `created` (epoch seconds). */
    fun ageSeconds(p: AgentProposal, nowSec: Long): Long = p.ageSeconds ?: (nowSec - p.created.toLong()).coerceAtLeast(0)

    /** How many proposals can still be decided. */
    fun pending(rows: List<AgentProposal>): Int = rows.count { it.canDecide }

    fun failure(status: Int, code: String): ProposalFailure = when {
        status == 0 -> ProposalFailure.Offline
        code == "agents.proposal_decided" || status == 409 -> ProposalFailure.AlreadyDecided
        code == "agents.proposal_forbidden" || status == 403 -> ProposalFailure.OnlyOwner
        code == "agents.proposal_not_found" || status == 404 -> ProposalFailure.Gone
        else -> ProposalFailure.Other
    }

    /** After these the list must be re-read: someone else decided it, or it is gone. */
    fun refreshAfter(f: ProposalFailure): Boolean = f == ProposalFailure.AlreadyDecided || f == ProposalFailure.Gone
}
