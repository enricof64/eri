// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.needsyou

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * `GET /v1/app/needs-you` (brain-assist SPEC §421): ONE card with what is waiting for the person, computed on every
 * read from signals that already exist. [count] is the true number, [items] at most 12 of them. An empty card has
 * `count = 0` (the screens draw nothing); [degraded] names the sources the server could not read (never «nothing
 * waiting»). Every field has a default so an older or newer server never breaks the parse.
 */
@Serializable
data class NeedsYou(
    @SerialName("generated_at") val generatedAt: Long = 0,
    val count: Int = 0,
    val items: List<NeedsYouItem> = emptyList(),
    val degraded: List<String> = emptyList(),
)

/** One waiting thing. [id] is stable (`<kind prefix>:<source id>`) so a card updates in place; [title] is already in the server's language. */
@Serializable
data class NeedsYouItem(
    val id: String = "",
    val kind: String = "",
    val title: String = "",
    val since: Long = 0,
    /** `info`, `normal` or `warning`. */
    val severity: String = "normal",
    val action: NeedsYouAction = NeedsYouAction(),
)

/** Where the item leads: [target] is `approvals`, `conversation`, `agent_proposals`, `schedule`, `connector`, `proactive`, `crew_run`, `code_session` or `finance`. */
@Serializable
data class NeedsYouAction(val type: String = "open", val target: String = "", val id: String = "")
