// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.agentsactivity

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * `GET /v1/agents/activity`: who is doing what, derived on read by the server from the roster, crew runs, consults, Code
 * sessions and mail agents. [degraded] names the sources the server could not read (never «nothing happening»).
 * Every field has a default so an older or newer server never breaks the parse.
 */
@Serializable
data class AgentsActivity(
    val rows: List<ActivityRow> = emptyList(),
    val degraded: List<String> = emptyList(),
)

/** One row. [kind] is `agent`, `crew`, `consult`, `code` or `mail`; [state] is `working`, `waiting`, `idle`, `failed` or `paused`. */
@Serializable
data class ActivityRow(
    val kind: String = "agent",
    val id: String = "",
    val name: String = "",
    val state: String = "idle",
    val detail: String = "",
    val since: Double? = null,
    @SerialName("step_count") val stepCount: Int? = null,
    val open: ActivityOpen = ActivityOpen(),
)

@Serializable
data class ActivityOpen(val route: String = "")

/** The rules of the «now» list. Pure: unit-tested. */
object AgentsActivityRules {
    /** Rows that run, wait for the person or failed; idle and paused agents are only counted. */
    data class Split(val live: List<ActivityRow>, val quiet: Int)

    fun split(a: AgentsActivity): Split {
        val rows = a.rows.filter { it.id.isNotBlank() }
        val live = rows.filter { it.state == "working" || it.state == "waiting" || it.state == "failed" }
        return Split(live, rows.count { it.state == "idle" || it.state == "paused" })
    }

    /** `true` when something runs or waits: the tab is worth opening first. */
    fun busy(a: AgentsActivity?): Boolean = a != null && a.rows.any { it.state == "working" || it.state == "waiting" }

    /** A failed read keeps what was shown; a successful one (even `null` = not offered) replaces it. */
    fun afterRead(current: AgentsActivity?, read: Result<AgentsActivity?>): AgentsActivity? = read.fold({ it }, { current })
}
