// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.AgentCatalogue
import io.github.enricof64.eri.shared.history.AgentHome
import io.github.enricof64.eri.shared.history.AgentRoster
import io.github.enricof64.eri.shared.history.AgentRosterEntry
import io.github.enricof64.eri.shared.history.BoardLink
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.RosterState
import io.github.enricof64.eri.shared.history.RosterUsage
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AgentRosterTest {
    @Test fun readsTheContractJsonAndIgnoresUnknownFields() {
        val r = BrainJson.decodeFromString(AgentRoster.serializer(), """{"agents":[{"id":"ag_1","name":"Weekly report","state":"working",
            "detail":"Monday report","autonomy":"propose","pending":{"approvals":0,"proposals":2},
            "last_run":{"status":"ok","at":1763500000},"next_run":1763900000,"home_conversation":"c_77",
            "usage":{"runs_today":3,"cap_runs":24,"month_tokens":120000,"cap_tokens":500000,"warn":false},"future":1}]}""")
        val a = r.agents.single()
        assertEquals(RosterState.Working, a.rosterState)
        assertEquals("c_77", a.homeConversation)
        assertEquals(2, a.pending.proposals)
        assertEquals(2, a.pending.total)
        assertEquals(12, a.usage.runsPercent)
        assertEquals(24, a.usage.tokensPercent)
        assertEquals("ok", a.lastRun?.status)
        assertNull(a.lastError)
    }

    @Test fun anUnknownStateIsIdleAndAbsentFieldsHaveDefaults() {
        assertEquals(RosterState.Idle, AgentRosterEntry(id = "x", state = "from-the-future").rosterState)
        val e = BrainJson.decodeFromString(AgentRosterEntry.serializer(), """{"id":"x"}""")
        assertEquals(RosterState.Idle, e.rosterState)
        assertEquals(0, e.pending.total)
        assertNull(e.usage.runsPercent)
        assertNull(e.homeConversation)
    }

    @Test fun sortedPutsWhatNeedsALookFirstWithoutTouchingTheInput() {
        val rows = listOf(
            AgentRosterEntry(id = "1", name = "b", state = "paused"), AgentRosterEntry(id = "2", name = "z", state = "idle"),
            AgentRosterEntry(id = "3", name = "a", state = "idle"), AgentRosterEntry(id = "4", name = "m", state = "waiting_for_you"),
            AgentRosterEntry(id = "5", name = "q", state = "working"),
        )
        assertEquals(listOf("5", "4", "3", "2", "1"), RosterState.sorted(rows).map { it.id })
        assertEquals(listOf("1", "2", "3", "4", "5"), rows.map { it.id })
        assertEquals(1, RosterState.waiting(rows))
    }

    @Test fun usagePercentIsClampedAndNullWithoutACap() {
        assertEquals(100, RosterUsage(runsToday = 9, capRuns = 6).runsPercent)
        assertNull(RosterUsage(runsToday = 9).runsPercent)
        assertNull(RosterUsage(monthTokens = 5, capTokens = 0).tokensPercent)
    }

    @Test fun theFlagsComeFromTheCatalogueAndDefaultOff() {
        val on = BrainJson.decodeFromString(AgentCatalogue.serializer(),
            """{"tools":[],"autonomy":{"levels":["off"],"roster":true,"home_channel":true,"caps":true,"caps_enforced":true}}""").autonomy
        assertTrue(on.roster && on.homeChannel && on.caps && on.capsEnforced)
        val off = BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"autonomy":{"levels":["off"]}}""").autonomy
        assertFalse(off.roster || off.homeChannel || off.caps || off.capsEnforced)
    }

    @Test fun anAgentCarriesItsCapsOnlyWhenTheServerSendsThem() {
        val a = BrainJson.decodeFromString(ChatAgent.serializer(),
            """{"id":"a","name":"A","autonomy":"read","caps":{"daily_runs":6,"monthly_tokens":500000,"monthly_amount":4.5,"stops":"unattended"}}""")
        assertEquals("read", a.autonomy)
        assertEquals(6, a.caps?.dailyRuns)
        assertEquals(500000L, a.caps?.monthlyTokens)
        val plain = BrainJson.decodeFromString(ChatAgent.serializer(), """{"id":"a","name":"A"}""")
        assertEquals("off", plain.autonomy)
        assertNull(plain.caps)
    }

    @Test fun theHomeAnswer() {
        val h = BrainJson.decodeFromString(AgentHome.serializer(), """{"conversation_id":"c_77","pinned":true}""")
        assertEquals("c_77", h.conversationId)
        assertTrue(h.pinned)
    }

    // ── SPEC §434: the way to an agent's board ────────────────────────────────

    private val ws = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"

    @Test fun theBoardLinkIsOnlyTheExactShapeTheServerSends() {
        assertEquals("https://eri.example.com/?space=$ws&board=ab12", BoardLink.safe("https://eri.example.com/?space=$ws&board=ab12"))
        assertEquals("https://eri.example.com:8443/?space=$ws&board=ab_12-x", BoardLink.safe("https://eri.example.com:8443/?space=$ws&board=ab_12-x"))
        assertNull(BoardLink.safe(null))
        assertNull(BoardLink.safe("http://eri.example.com/?space=$ws&board=ab12"))            // not https
        assertNull(BoardLink.safe("https://eri.example.com/other?space=$ws&board=ab12"))      // not the board path
        assertNull(BoardLink.safe("https://eri.example.com/?space=$ws&board=ab12&x=1"))       // nothing extra
        assertNull(BoardLink.safe("https://eri.example.com/?space=$ws&board=a b"))
        assertNull(BoardLink.safe("https://user@eri.example.com/?space=$ws&board=ab12"))      // no credentials
        assertNull(BoardLink.safe("javascript:alert(1)"))
    }

    @Test fun aRosterRowCarriesTheBoardLinkOnlyWhenSent() {
        val on = BrainJson.decodeFromString(AgentRoster.serializer(),
            """{"agents":[{"id":"ab12","name":"Ada","board_url":"https://eri.example.com/?space=$ws&board=ab12"},{"id":"cd34","name":"Bo"},
                {"id":"ef56","name":"Cy","board_url":"ftp://x/?space=$ws&board=ef56"}]}""").agents
        assertEquals("https://eri.example.com/?space=$ws&board=ab12", on[0].boardLink)
        assertNull(on[1].boardLink)                      // flag off or personal space: nothing drawn
        assertNull(on[2].boardLink)                      // an odd value is dropped, not opened
    }

    @Test fun theHandoffFlagComesFromTheCatalogue() {
        val on = BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"autonomy":{"levels":["off"],"handoff_record":true}}""").autonomy
        assertTrue(on.handoffRecord)
        assertFalse(BrainJson.decodeFromString(AgentCatalogue.serializer(), """{"tools":[],"autonomy":{"levels":["off"]}}""").autonomy.handoffRecord)
    }
}
