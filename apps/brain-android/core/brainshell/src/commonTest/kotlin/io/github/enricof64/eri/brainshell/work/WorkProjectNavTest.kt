// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.history.ProjectCapabilities
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** The project home + sections navigation: capability-driven sections, back to the home, a stable slot key. */
class WorkProjectNavTest {
    private val all = PlatformSections()
    private val base = ProjectCapabilities()
    private val linked = ProjectCapabilities(code = true, architecture = true, maps = true, tickets = true)

    @Test fun aBaseProjectHasNoCodeSections() {
        val s = ProjectSections.visible(base, all)
        for (t in listOf(ProjectTab.TICKET, ProjectTab.CODICE, ProjectTab.ARCHITETTURA, ProjectTab.MAPPE)) assertFalse(t in s, "$t")
        for (t in listOf(ProjectTab.CHAT, ProjectTab.FILE, ProjectTab.NOTE, ProjectTab.MEMBRI)) assertTrue(t in s, "$t")
        assertFalse(ProjectTab.PANORAMICA in s)  // the home is not a section
    }

    @Test fun aLinkedProjectGainsTheCodeSections() {
        val s = ProjectSections.visible(linked, all)
        for (t in listOf(ProjectTab.TICKET, ProjectTab.CODICE, ProjectTab.ARCHITETTURA, ProjectTab.MAPPE)) assertTrue(t in s, "$t")
    }

    @Test fun unknownCapabilitiesHideNothing() {
        assertTrue(ProjectTab.TICKET in ProjectSections.visible(null, all))
    }

    @Test fun thePlatformCanRemoveSections() {
        val s = ProjectSections.visible(linked, PlatformSections(architecture = false, maps = false, wiki = false))
        assertFalse(ProjectTab.ARCHITETTURA in s); assertFalse(ProjectTab.MAPPE in s); assertFalse(ProjectTab.WIKI in s)
    }

    @Test fun aSectionTheProjectDoesNotOfferFallsBackToTheHome() {
        assertEquals(ProjectTab.PANORAMICA, ProjectSections.shown(ProjectTab.CODICE, base, all))
        assertEquals(ProjectTab.CODICE, ProjectSections.shown(ProjectTab.CODICE, linked, all))
    }

    @Test fun backGoesSectionThenHomeThenProjects() {
        val s = WorkNav.projectTab(WorkNav.openProject(WorkState(), "pr_1"), ProjectTab.CHAT)
        val home = WorkNav.back(s)!!
        assertEquals(ProjectTab.PANORAMICA, home.projectTab); assertEquals("pr_1", home.project)
        assertEquals(WorkState(tab = WorkTab.PROGETTI), WorkNav.back(home))
    }

    /** The scroll-reset bug: the animated slot was keyed on the whole state, so each section tap re-created the page. */
    @Test fun switchingSectionDoesNotChangeTheSlotKey() {
        val home = WorkNav.openProject(WorkState(), "pr_1")
        val key = ProjectSections.contentKey(home)
        for (t in ProjectTab.entries) assertEquals(key, ProjectSections.contentKey(WorkNav.projectTab(home, t)), "$t")
        assertEquals(key, ProjectSections.contentKey(WorkNav.openTicket(home, "ACME-1")))
        // another project is another slot
        assertFalse(key == ProjectSections.contentKey(WorkNav.openProject(WorkState(), "pr_2")))
    }
}
