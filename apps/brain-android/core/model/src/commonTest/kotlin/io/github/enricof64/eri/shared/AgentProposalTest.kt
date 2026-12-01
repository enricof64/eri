// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentProposal
import io.github.enricof64.eri.shared.history.ProposalState
import io.github.enricof64.eri.shared.history.ProposalSummary
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AgentProposalTest {
    @Test fun readsTheListRowAndIgnoresUnknownFields() {
        val p = BrainJson.decodeFromString(AgentProposal.serializer(),
            """{"id":"p1","agent_id":"a1","agent_name":"Weekly","label":"Notes: create","tool":"create_note",
               "params":{"text":"milk"},"status":"pending","created":1.5,"age_s":90,"future_field":1}""")
        assertEquals("Weekly", p.agentName)
        assertEquals(90L, p.ageSeconds)
        assertTrue(p.canDecide)
    }

    @Test fun anUnknownStateIsOpenAndCannotBeDecided() {
        val p = AgentProposal(id = "p2", status = "something-new")
        assertEquals(ProposalState.Open, p.state)
        assertFalse(p.canDecide)
        assertFalse(AgentProposal(id = "p3", status = "executed").canDecide)
    }

    @Test fun summaryReadsCountsAndToleratesAbsentFields() {
        val s = BrainJson.decodeFromString(ProposalSummary.serializer(),
            """{"pending":3,"by_agent":[{"agent_id":"a1","name":"Weekly","pending":2,"oldest":1763500000}]}""")
        assertEquals(3, s.pending)
        assertEquals(2, s.byAgent.single().pending)
        assertNull(BrainJson.decodeFromString(ProposalSummary.serializer(), """{"pending":0,"by_agent":[{"agent_id":"a"}]}""").byAgent.single().oldest)
    }

    @Test fun theInboxFlagComesFromTheCatalogueAndDefaultsOff() {
        val on = BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"models":[],"autonomy":{"levels":["off","read"],"proposals_inbox":true}}""")
        assertTrue(on.autonomy.proposalsInbox)
        assertFalse(BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"models":[],"autonomy":{"levels":["off"]}}""").autonomy.proposalsInbox)
        assertFalse(BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[]}""").autonomy.proposalsInbox)
    }
}
