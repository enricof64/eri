// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentsSegment
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.agentsSegmentIds
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AgentsSegmentTest {
    private val roster = listOf(
        ChatAgent(id = "b", name = "Bea"), ChatAgent(id = "a", name = "Ada"),
        ChatAgent(id = "old", name = "Old", archived = true), ChatAgent(id = "h", name = "Hid", hidden = true), ChatAgent(id = " ", name = "x"),
    )

    @Test fun theSegmentFiltersOnEveryAgentIncludingArchivedAndHidden() {
        assertEquals(setOf("b", "a", "old", "h"), agentsSegmentIds(roster))
        assertTrue(agentsSegmentIds(null).isEmpty())
    }

    @Test fun theChipsLeaveOutArchivedHiddenAndTheAssistantUnlessSelected() {
        assertEquals(listOf("a", "b"), AgentsSegment.chips(roster, emptySet()).map { it.id })
        assertEquals(listOf("a", "b", "old"), AgentsSegment.chips(roster, setOf("old")).map { it.id })
    }

    @Test fun tappingNarrowsAndTappingAgainGoesBackToAll() {
        val all = agentsSegmentIds(roster)
        val one = AgentsSegment.tap(all, "a", roster)
        assertEquals(setOf("a"), one)
        assertEquals(all, AgentsSegment.tap(one, "a", roster))
        assertEquals(setOf("b"), AgentsSegment.tap(one, "b", roster))
    }

    @Test fun offeredAndActive() {
        assertFalse(AgentsSegment.offered(null, emptySet()))
        assertFalse(AgentsSegment.offered(emptyList(), emptySet()))
        assertTrue(AgentsSegment.offered(emptyList(), setOf("gone")))
        assertTrue(AgentsSegment.offered(roster, emptySet()))
        assertFalse(AgentsSegment.active(emptySet()))
        assertTrue(AgentsSegment.active(setOf("a")))
    }
}
