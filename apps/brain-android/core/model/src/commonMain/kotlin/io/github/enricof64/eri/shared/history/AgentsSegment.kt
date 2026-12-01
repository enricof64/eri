// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.history

/**
 * The «Agents» category segment of the chat lists (SPEC 437): next to All / Chat / Voice / Code, it lists only the chats held
 * with an agent (any agent). It is not a server category: the client sets the (repeatable) `agent` filter to every agent of the
 * roster, so no server change is needed. Pure, so it is unit-tested; the assistant itself ([AgentFilter.ASSISTANT]) is never in it.
 */
object AgentsSegment {
    /** The ids the segment filters on: every agent of the roster, archived and hidden ones included (their chats still exist). */
    fun ids(roster: List<ChatAgent>?): Set<String> = roster.orEmpty().map { it.id.trim() }.filter { it.isNotEmpty() }.toCollection(LinkedHashSet())

    /** Whether the segment is the lit one: an agent filter is set (all agents, or one narrowed from the chip row). */
    fun active(selected: Set<String>): Boolean = selected.isNotEmpty()

    /** Whether the segment is offered: the roster has an agent, or a filter is already set (so it can always be left). */
    fun offered(roster: List<ChatAgent>?, selected: Set<String>): Boolean = !roster.isNullOrEmpty() || selected.isNotEmpty()

    /** The agents of the chip row: not archived or hidden, by name; one that is [selected] stays even then. */
    fun chips(roster: List<ChatAgent>?, selected: Set<String>): List<AgentFilter.Option> =
        AgentFilter.options(roster.orEmpty(), selected, "").filterNot { it.isAssistant }

    /** A tap on the chip of [id]: that agent alone, or, when it is the only one lit, back to every agent of [roster]. */
    fun tap(selected: Set<String>, id: String, roster: List<ChatAgent>?): Set<String> =
        if (selected == setOf(id)) ids(roster) else setOf(id)
}

/** [AgentsSegment.ids] as a plain function, for callers that want no object. */
fun agentsSegmentIds(roster: List<ChatAgent>?): Set<String> = AgentsSegment.ids(roster)
