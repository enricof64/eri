// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.ProjectCapabilities
import io.github.enricof64.eri.shared.history.allows
import io.github.enricof64.eri.shared.spaces.Space
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

// Fictional data only.

class WorkProjectModelTest {

    @Test
    fun plainFolderHasNoWorkAndLinkedProjectDoes() {
        assertEquals(false, WorkProjectModel.hasWork(HistoryProject(id = "f1", name = "Trip")))
        assertEquals(true, WorkProjectModel.hasWork(HistoryProject(id = "p1", name = "W", spaceId = "s1", brainProjectId = "bp1")))
        assertEquals(true, WorkProjectModel.hasWork(HistoryProject(id = "p2", name = "M", managed = true)))
    }

    @Test
    fun workRefReturnsSpaceAndProjectWhenBothSet() {
        val project = HistoryProject(
            id = "p1",
            name = "Test",
            spaceId = "s1",
            brainProjectId = "bp1"
        )
        val ref = WorkProjectModel.workRef(project)
        assertEquals("s1" to "bp1", ref)
    }

    @Test
    fun workRefUsesSpaceFromObjectWhenSpaceIdIsNull() {
        val space = io.github.enricof64.eri.shared.history.SpaceRef(id = "s2", name = "Acme")
        val project = HistoryProject(
            id = "p1",
            name = "Test",
            spaceId = null,
            space = space,
            brainProjectId = "bp1"
        )
        val ref = WorkProjectModel.workRef(project)
        assertEquals("s2" to "bp1", ref)
    }

    @Test
    fun workRefReturnsNullWhenSpaceIdMissing() {
        val project = HistoryProject(
            id = "p1",
            name = "Test",
            spaceId = null,
            space = null,
            brainProjectId = "bp1"
        )
        val ref = WorkProjectModel.workRef(project)
        assertNull(ref)
    }

    @Test
    fun workRefReturnsNullWhenBrainProjectIdMissing() {
        val project = HistoryProject(
            id = "p1",
            name = "Test",
            spaceId = "s1",
            brainProjectId = null
        )
        val ref = WorkProjectModel.workRef(project)
        assertNull(ref)
    }

    @Test
    fun workRefReturnsNullWhenEitherIsBlank() {
        val project1 = HistoryProject(
            id = "p1",
            name = "Test",
            spaceId = "",
            brainProjectId = "bp1"
        )
        assertNull(WorkProjectModel.workRef(project1))

        val project2 = HistoryProject(
            id = "p2",
            name = "Test",
            spaceId = "s1",
            brainProjectId = ""
        )
        assertNull(WorkProjectModel.workRef(project2))
    }

    @Test
    fun splitGroupsWorkProjects() {
        val projects = listOf(
            HistoryProject(id = "p1", name = "Work 1", managed = true),
            HistoryProject(id = "p2", name = "Mine 1", managed = false),
            HistoryProject(id = "p3", name = "Work 2", spaceId = "s1", brainProjectId = "bp1"),
            HistoryProject(id = "p4", name = "Mine System", system = true, managed = false),
        )
        val (work, mine) = WorkProjectModel.split(projects)

        assertEquals(2, work.size)
        assertEquals("p1", work[0].id)
        assertEquals("p3", work[1].id)

        assertEquals(2, mine.size)
        assertEquals("p2", mine[0].id) // non-system first
        assertEquals("p4", mine[1].id) // system last
    }

    @Test
    fun splitPutsPersonalFolderWithBrainProjectInProgetti() {
        // SPEC §130: a personal folder linked to a Brain project (no space_id) joins «Progetti», not «Cartelle»
        val projects = listOf(
            HistoryProject(id = "p1", name = "Personal linked", managed = false, spaceId = null, brainProjectId = "bp1"),
            HistoryProject(id = "p2", name = "Plain folder", managed = false, spaceId = null, brainProjectId = null),
        )
        val (work, mine) = WorkProjectModel.split(projects)

        assertEquals(listOf("p1"), work.map { it.id })
        assertEquals(listOf("p2"), mine.map { it.id })
    }

    @Test
    fun splitKeepsOrderWhenNoSystemFolders() {
        val projects = listOf(
            HistoryProject(id = "a", name = "A", managed = false),
            HistoryProject(id = "b", name = "B", managed = false),
        )
        val (work, mine) = WorkProjectModel.split(projects)
        assertEquals(emptyList(), work)
        assertEquals(listOf("a", "b"), mine.map { it.id })
    }

    @Test
    fun convertTargetsFiltersWorkSpaces() {
        val spaces = listOf(
            Space(id = "s1", kind = "work", name = "Work 1", role = "owner"),
            Space(id = "personal:alice", kind = "personal", name = "Personal", role = "owner"),
            Space(id = "s3", kind = "work", name = "Work 2", role = "member"),
            Space(id = "s4", kind = "work", name = "Work 3", role = "admin"),
        )
        val targets = WorkProjectModel.convertTargets(spaces)

        assertEquals(2, targets.size)
        assertEquals("s1", targets[0].id)
        assertEquals("s4", targets[1].id)
    }

    @Test
    fun convertTargetsReturnsEmptyWhenNoWorkSpaces() {
        val spaces = listOf(
            Space(id = "personal:alice", kind = "personal", name = "Personal", role = "owner"),
        )
        val targets = WorkProjectModel.convertTargets(spaces)
        assertEquals(emptyList(), targets)
    }

    @Test
    fun mergeTargetsFiltersAdminManagedFolders() {
        val folders = listOf(
            HistoryProject(id = "wf1", name = "Work 1", managed = true, brainProjectId = "bp", spaceId = "s1"),
            HistoryProject(id = "wf2", name = "Work 2", managed = true, brainProjectId = "bp", spaceId = "s3", archived = true),
            HistoryProject(id = "wf3", name = "Work 3", managed = true, brainProjectId = "bp", spaceId = "s99"),
            HistoryProject(id = "pf1", name = "Personal", managed = false, spaceId = "s1"),
        )
        val adminSpaces = listOf(
            Space(id = "s1", kind = "work", name = "Work 1", role = "admin"),
            Space(id = "s2", kind = "work", name = "Work 2", role = "owner"),
        )
        val targets = WorkProjectModel.mergeTargets(folders, adminSpaces)

        assertEquals(1, targets.size)
        assertEquals("wf1", targets[0].id, "only managed in admin spaces, not archived")
    }

    @Test
    fun mergeTargetsSortsByName() {
        val folders = listOf(
            HistoryProject(id = "wf1", name = "Zebra", managed = true, brainProjectId = "bp", spaceId = "s1"),
            HistoryProject(id = "wf2", name = "Apple", managed = true, brainProjectId = "bp", spaceId = "s1"),
            HistoryProject(id = "wf3", name = "Banana", managed = true, brainProjectId = "bp", spaceId = "s1"),
        )
        val adminSpaces = listOf(Space(id = "s1", kind = "work", name = "Work", role = "admin"))
        val targets = WorkProjectModel.mergeTargets(folders, adminSpaces)

        assertEquals(listOf("Apple", "Banana", "Zebra"), targets.map { it.name })
    }

    @Test
    fun mergeTargetsReturnsEmptyWhenNoManagedFolders() {
        val folders = listOf(
            HistoryProject(id = "pf1", name = "Personal", managed = false),
        )
        val adminSpaces = listOf(Space(id = "s1", kind = "work", name = "Work", role = "admin"))
        val targets = WorkProjectModel.mergeTargets(folders, adminSpaces)
        assertEquals(emptyList(), targets)
    }

    @Test
    fun theWorkEntryFollowsTheLinks() {
        val base = HistoryProject(id = "p", name = "Micro", spaceId = "s1", brainProjectId = "bp1", managed = true)
        val none = ProjectCapabilities()
        // no linked code base or tracker: a base project, no Work entry
        assertEquals(false, WorkProjectModel.hasWork(base.copy(capabilities = none)))
        // a code base or a tracker adds it; an old server (null) keeps showing it
        assertEquals(true, WorkProjectModel.hasWork(base.copy(capabilities = ProjectCapabilities(code = true, tickets = true))))
        assertEquals(true, WorkProjectModel.hasWork(base.copy(capabilities = ProjectCapabilities(tickets = true, board = true))))
        assertEquals(true, WorkProjectModel.hasWork(base))
        assertEquals(true, none.allows { true } && !none.allows { it.code } && (null as ProjectCapabilities?).allows { it.code })
    }
}
