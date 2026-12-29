// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.ui.AgentsHub
import io.github.enricof64.eri.chat.ui.AgentsHubLayout
import io.github.enricof64.eri.chat.ui.DrawerExtras
import io.github.enricof64.eri.chat.ui.AgentsHubTab
import kotlin.test.Test
import kotlin.test.assertEquals

/** The Agents hub (list, Crew, Create) that replaced the drawer's Crew and Studio tiles: nothing becomes unreachable. */
class AgentsHubTest {
    private fun tabs(
        current: AgentsHubTab, crewsOn: Boolean = false, crewsAvailable: Boolean = true, create: Boolean = true,
        proposalsOn: Boolean = false, proposalsAvailable: Boolean = true,
    ) = AgentsHub.tabs(current, crewsOn, crewsAvailable, create, proposalsOn, proposalsAvailable)

    @Test fun nowTabOnlyWhenTheServerOffersTheActivityList() {
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.CREATE), AgentsHub.tabs(AgentsHubTab.MINE, false, true, true))
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.NOW, AgentsHubTab.CREATE), AgentsHub.tabs(AgentsHubTab.MINE, false, true, true, nowAvailable = true))
        // the page that is open always keeps its tab
        assertEquals(true, AgentsHubTab.NOW in AgentsHub.tabs(AgentsHubTab.NOW, false, true, true))
    }

    @Test fun crewTabOnlyWhenTheServerDeclaresCrews() {
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.CREATE), tabs(AgentsHubTab.MINE, crewsOn = false))
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.CREW, AgentsHubTab.CREATE), tabs(AgentsHubTab.MINE, crewsOn = true))
        // the app without a Crew model never offers the tab
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.CREATE), tabs(AgentsHubTab.MINE, crewsOn = true, crewsAvailable = false))
    }

    @Test fun aLinkStraightToCrewOrStudioStillShowsItsTab() {
        // brain:// → Crew while the flag is off or not known yet
        assertEquals(true, AgentsHubTab.CREW in tabs(AgentsHubTab.CREW, crewsOn = false))
        // the Studio page open although the strip would not offer it
        assertEquals(true, AgentsHubTab.CREATE in tabs(AgentsHubTab.CREATE, create = false))
    }

    @Test fun theListIsAlwaysThere() {
        for (t in AgentsHubTab.entries) assertEquals(AgentsHubTab.MINE, tabs(t, crewsOn = false, crewsAvailable = false, create = false).first())
    }

    @Test fun theStripIsTheSameWheneverTheKeptFlagIsTheSame() {
        // deterministic: same inputs, same strip, whichever tab is open (no jump when switching tab)
        val a = tabs(AgentsHubTab.MINE, crewsOn = true)
        assertEquals(a, tabs(AgentsHubTab.CREW, crewsOn = true))
        assertEquals(a, tabs(AgentsHubTab.CREATE, crewsOn = true))
    }

    @Test fun oldServerDeclaresNothingSoOnlyListAndCreateRemain() {
        // an old server: no autonomy block at all, so crewsOn = proposalsOn = false whatever the app has
        assertEquals(listOf(AgentsHubTab.MINE, AgentsHubTab.CREATE), tabs(AgentsHubTab.MINE, crewsOn = false, proposalsOn = false))
    }

    @Test fun proposalsTabFollowsTheServerFlagAndKeepsItsOwnPage() {
        assertEquals(
            listOf(AgentsHubTab.MINE, AgentsHubTab.CREW, AgentsHubTab.PROPOSALS, AgentsHubTab.CREATE),
            tabs(AgentsHubTab.MINE, crewsOn = true, proposalsOn = true),
        )
        assertEquals(false, AgentsHubTab.PROPOSALS in tabs(AgentsHubTab.MINE, proposalsOn = true, proposalsAvailable = false))
        assertEquals(true, AgentsHubTab.PROPOSALS in tabs(AgentsHubTab.PROPOSALS, proposalsOn = false))
    }

    @Test fun phoneFoldsCrewStudioSafetyIntoAgentsAndProfile() {
        assertEquals(DrawerExtras(false, false, false), AgentsHubLayout.drawerExtras(wide = false, crewOffered = true, studioOffered = true, safetyOffered = true))
    }

    @Test fun wideKeepsTheTilesThatTheServerOffers() {
        assertEquals(DrawerExtras(true, true, true), AgentsHubLayout.drawerExtras(wide = true, crewOffered = true, studioOffered = true, safetyOffered = true))
        // crews not declared: no Crew tile even on a wide window
        assertEquals(DrawerExtras(false, true, false), AgentsHubLayout.drawerExtras(wide = true, crewOffered = false, studioOffered = true, safetyOffered = false))
    }

    @Test fun widthThresholdIs600dp() {
        assertEquals(false, AgentsHubLayout.isWide(599f))
        assertEquals(true, AgentsHubLayout.isWide(600f))
        // a Fold 7 unfolded (~840 dp) is wide, folded (~360 dp) is a phone
        assertEquals(true, AgentsHubLayout.isWide(840f))
        assertEquals(false, AgentsHubLayout.isWide(360f))
    }
}
