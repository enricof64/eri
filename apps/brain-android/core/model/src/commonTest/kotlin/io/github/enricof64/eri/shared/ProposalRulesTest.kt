// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.ProposalFailure
import io.github.enricof64.eri.shared.history.ProposalRules
import io.github.enricof64.eri.shared.needsyou.NeedsYouLang
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ProposalRulesTest {
    private fun p(id: String, agent: String, name: String, created: Double, status: String = "pending") =
        AgentProposal(id = id, agentId = agent, agentName = name, created = created, status = status)

    @Test fun groupsByAgentBiggestQueueFirstOldestFirstInside() {
        val g = ProposalRules.group(listOf(p("1", "b", "Beta", 5.0), p("2", "a", "Alpha", 9.0), p("3", "a", "Alpha", 1.0), p("", "a", "Alpha", 0.0)))
        assertEquals(listOf("a", "b"), g.map { it.agentId })
        assertEquals(listOf("3", "2"), g[0].rows.map { it.id })       // the row without an id is dropped
    }

    @Test fun filtersOneAgent() {
        val g = ProposalRules.group(listOf(p("1", "b", "Beta", 5.0), p("2", "a", "Alpha", 9.0)), agentId = "b")
        assertEquals(1, g.size)
        assertEquals("Beta", g[0].name)
    }

    @Test fun frozenCallIsReadableAndClipped() {
        val params = JsonObject(mapOf("text" to JsonPrimitive("milk"), "n" to JsonPrimitive(3), "long" to JsonPrimitive("y".repeat(500))))
        val l = ProposalRules.lines(params)
        assertEquals("text" to "milk", l[0].name to l[0].value)
        assertEquals("3", l[1].value)
        assertEquals(240, l[2].value.length)
        assertEquals(12, ProposalRules.lines(JsonObject((1..20).associate { "k$it" to JsonPrimitive("v") })).size)
    }

    @Test fun agesUseTheServersValueElseCreated() {
        assertEquals('m' to 1, ProposalRules.age(5))
        assertEquals('h' to 2, ProposalRules.age(7300))
        assertEquals('d' to 3, ProposalRules.age(3 * 86400L))
        assertEquals(90L, ProposalRules.ageSeconds(AgentProposal(id = "x", ageSeconds = 90), 10_000))
        assertEquals(100L, ProposalRules.ageSeconds(AgentProposal(id = "x", created = 900.0), 1000))
    }

    @Test fun failuresAreWordedByCodeThenByStatus() {
        assertEquals(ProposalFailure.AlreadyDecided, ProposalRules.failure(409, "agents.proposal_decided"))
        assertEquals(ProposalFailure.OnlyOwner, ProposalRules.failure(403, "agents.proposal_forbidden"))
        assertEquals(ProposalFailure.Gone, ProposalRules.failure(404, "agents.proposal_not_found"))
        assertEquals(ProposalFailure.Offline, ProposalRules.failure(0, "network"))
        assertEquals(ProposalFailure.Other, ProposalRules.failure(500, "http_500"))
        assertTrue(ProposalRules.refreshAfter(ProposalFailure.AlreadyDecided))
        assertEquals(false, ProposalRules.refreshAfter(ProposalFailure.OnlyOwner))
    }

    @Test fun needsYouLangIsOnlyEnItFr() {
        assertEquals("it", NeedsYouLang.param("it-IT"))
        assertEquals("fr", NeedsYouLang.param(" FR "))
        assertNull(NeedsYouLang.param("de"))
        assertNull(NeedsYouLang.param(null))
        assertNull(NeedsYouLang.param(""))
    }
}
