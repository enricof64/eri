// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.DrawerAgentsTab
import io.github.enricof64.eri.chat.ui.DrawerPage
import io.github.enricof64.eri.chat.ui.DrawerRouting
import io.github.enricof64.eri.chat.ui.NeedsYouCapabilities
import io.github.enricof64.eri.chat.ui.NeedsYouDestination
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.needsyou.NeedsYouAction
import kotlin.test.Test
import kotlin.test.assertEquals

class DrawerRoutingTest {
    private val all = NeedsYouCapabilities(proposals = true, schedules = true, roster = true)
    private val none = NeedsYouCapabilities(proposals = false, schedules = false, roster = false)
    private fun r(target: String, id: String = "x", caps: NeedsYouCapabilities = all, web: Boolean = true) =
        DrawerRouting.route(NeedsYouAction(target = target, id = id), caps, web)

    @Test fun everyServerTargetLeadsSomewhere() {
        assertEquals(NeedsYouDestination.Conversation("c1"), r("conversation", "c1"))
        assertEquals(NeedsYouDestination.Page(DrawerPage.PROPOSALS), r("agent_proposals"))
        assertEquals(NeedsYouDestination.Page(DrawerPage.SCHEDULES), r("schedule"))
        assertEquals(NeedsYouDestination.Page(DrawerPage.ROSTER), r("proactive"))
        assertEquals(NeedsYouDestination.Web, r("connector"))
        assertEquals(NeedsYouDestination.Web, r("approvals"))
    }

    @Test fun anUnofferedPageFallsBackToTheWebThenToANotice() {
        for (t in listOf("agent_proposals", "schedule", "proactive", "conversation", "connector", "approvals", "crew_run", "code_session", "finance", "brand_new"))
            assertEquals(NeedsYouDestination.Web, r(t, id = "", caps = none), t)
        for (t in listOf("agent_proposals", "schedule", "proactive", "conversation", "connector", "crew_run", "finance", "brand_new", ""))
            assertEquals(NeedsYouDestination.Unavailable, r(t, id = "", caps = none, web = false), t)
        assertEquals(NeedsYouDestination.Unavailable, r("connector", web = false))
    }

    @Test fun anApprovalWithNoChatAndNoWebSaysWhatToDoNotADeadEnd() {
        assertEquals(NeedsYouDestination.ApprovalElsewhere, r("approvals", web = false))
        assertEquals(NeedsYouDestination.ApprovalElsewhere, r("approvals", id = "", caps = none, web = false))
        assertEquals(NeedsYouDestination.Web, r("approvals"))
        // an approval raised in a chat arrives as a conversation and opens there, with or without a web address
        assertEquals(NeedsYouDestination.Conversation("cce0106c"), r("conversation", "cce0106c", web = false))
    }

    @Test fun theAgentsSegmentRules() {
        val roster = listOf(ChatAgent(id = "b", name = "Beta"), ChatAgent(id = "a", name = "alpha"), ChatAgent(id = "z", name = "Old", archived = true), ChatAgent(id = ""))
        val allIds = DrawerAgentsTab.allIds(roster)
        assertEquals(setOf("b", "a", "z"), allIds)
        assertEquals(emptySet(), DrawerAgentsTab.allIds(null))
        assertEquals(listOf("a", "b"), DrawerAgentsTab.chips(roster, allIds).map { it.id }.filter { it != "z" })
        assertEquals(listOf("a", "b", "z"), DrawerAgentsTab.chips(roster, setOf("z")).map { it.id })
        assertEquals(setOf("a"), DrawerAgentsTab.afterChip(allIds, allIds, "a"))
        assertEquals(allIds, DrawerAgentsTab.afterChip(setOf("a"), allIds, "a"))
        assertEquals(setOf("b"), DrawerAgentsTab.afterChip(setOf("a"), allIds, "b"))
        assertEquals(false, DrawerAgentsTab.active(emptySet()))
        assertEquals(true, DrawerAgentsTab.active(allIds))
    }
}
