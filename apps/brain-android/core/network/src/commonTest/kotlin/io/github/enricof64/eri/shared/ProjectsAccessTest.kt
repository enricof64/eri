// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.spaces.ProjectsAccess
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC 834: Progetti is a normal section; a link to a ticket or project opens it or is refused. Fictional data only. */
class ProjectsAccessTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun theSectionExistsOnlyWithAWorkSpace() {
        assertTrue(ProjectsAccess.available(SpaceSnapshot(true, two)))
        assertFalse(ProjectsAccess.available(SpaceSnapshot(true, two.take(1))))
        assertFalse(ProjectsAccess.available(SpaceSnapshot(false, two)))
        assertFalse(ProjectsAccess.available(SpaceSnapshot()))
    }

    @Test fun linksOpenTheirSpaceOrAreRefused() {
        val snap = SpaceSnapshot(true, two)
        assertEquals(ProjectsAccess.Link.OPEN, ProjectsAccess.forLink(work, snap))                 // a work space the person has
        assertEquals(ProjectsAccess.Link.UNAVAILABLE, ProjectsAccess.forLink(other, snap))         // one they do not: refused
        assertEquals(ProjectsAccess.Link.UNAVAILABLE, ProjectsAccess.forLink(work, SpaceSnapshot(false, two)))
        assertEquals(ProjectsAccess.Link.OPEN, ProjectsAccess.forLink("personal:alice", snap))     // no work space named: Progetti finds it
        assertEquals(ProjectsAccess.Link.OPEN, ProjectsAccess.forLink(null, snap))
        assertEquals(ProjectsAccess.Link.UNAVAILABLE, ProjectsAccess.forLink(null, SpaceSnapshot(true, two.take(1))))
    }
}
