package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.work.ForgePull
import io.github.enricof64.eri.shared.work.ForgeRun
import io.github.enricof64.eri.shared.work.ForgeView
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectLink
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// Fictional data only.

class WorkProjectModelTest {

    @Test
    fun prRowsTakeCiAndMergeFromTheSessionElseTheHeadBranchRun() {
        fun session(id: String, n: Int, ci: String, ready: Boolean, merged: Boolean = false) = buildJsonObject {
            put("id", id)
            put("pr", buildJsonObject {
                put("number", n); put("merge_ready", ready); put("merged", merged)
                put("ci", buildJsonObject { put("state", ci) })
            })
        }
        val code = ProjectCode(
            available = true, eriCode = true,
            sessions = listOf(session("s1", 1, "success", true), session("s3", 3, "success", true, merged = true)),
            forge = ForgeView(
                available = true,
                pulls = listOf(ForgePull(1, "A", head = "feat/a"), ForgePull(2, "B", head = "feat/b"),
                    ForgePull(3, "C", head = "feat/c"), ForgePull(4, "D", head = "feat/d"), ForgePull(5, "E", head = "feat/e")),
                ci = listOf(ForgeRun(branch = "feat/b", status = "completed", conclusion = "failure"),
                    ForgeRun(branch = "feat/d", status = "in_progress")),
            ),
        )
        val rows = WorkProjectModel.prRows(code).associateBy { it.number }
        assertEquals("success", rows.getValue(1).ci)
        assertTrue(rows.getValue(1).mergeReady)
        assertEquals("s1", rows.getValue(1).sessionId)
        assertEquals("failure", rows.getValue(2).ci)
        assertFalse(rows.getValue(2).mergeReady)
        assertFalse(rows.getValue(3).mergeReady)          // already merged
        assertEquals("pending", rows.getValue(4).ci)
        assertEquals("none", rows.getValue(5).ci)
    }

    @Test
    fun prRowsReturnsEmptyWhenCodeUnavailable() {
        val code = ProjectCode(available = false)
        val rows = WorkProjectModel.prRows(code)
        assertEquals(emptyList(), rows)
    }

    @Test
    fun prRowsReturnsEmptyWhenNoPulls() {
        val code = ProjectCode(available = true, eriCode = true)
        val rows = WorkProjectModel.prRows(code)
        assertEquals(emptyList(), rows)
    }

    @Test
    fun localFoldersFiltersCodePath() {
        val links = listOf(
            ProjectLink(kind = "code_path", ref = "/src/main"),
            ProjectLink(kind = "nextcloud_folder", ref = "/Work"),
            ProjectLink(kind = "code_path", ref = "/docs"),
        )
        val folders = WorkProjectModel.localFolders(links)
        assertEquals(listOf("/src/main", "/docs"), folders)
    }

    @Test
    fun folderRowsIncludesLinksAndKnowledge() {
        val links = listOf(
            ProjectLink(kind = "nextcloud_folder", ref = "/Work"),
            ProjectLink(kind = "note_folder", ref = "/Notes"),
        )
        val knowledge = listOf(
            KnowledgeFolder(provider = "nextcloud", path = "/Knowledge"),
            KnowledgeFolder(provider = "local", path = "/Local"),
        )
        val rows = WorkProjectModel.folderRows(links, knowledge)

        assertEquals(4, rows.size)
        assertEquals("nextcloud_folder", rows[0].kind)
        assertEquals("/Work", rows[0].ref)
        assertEquals("note_folder", rows[1].kind)
        assertEquals("/Notes", rows[1].ref)
        assertEquals("knowledge", rows[2].kind)
        assertEquals("/Knowledge", rows[2].ref)
        assertEquals("nextcloud", rows[2].provider)
        assertEquals("knowledge", rows[3].kind)
        assertEquals("/Local", rows[3].ref)
        assertEquals("local", rows[3].provider)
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
        assertTrue(work.any { it.id == "p1" && it.managed })
        assertTrue(work.any { it.id == "p3" && it.spaceId == "s1" })

        assertEquals(2, mine.size)
        assertEquals("p2", mine[0].id) // non-system first
        assertEquals("p4", mine[1].id) // system last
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
    fun isColorValidatesHexFormat() {
        assertTrue(WorkProjectModel.isColor("#e5484d"))
        assertTrue(WorkProjectModel.isColor("#ffffff"))
        assertTrue(WorkProjectModel.isColor("#000000"))
        assertTrue(WorkProjectModel.isColor("#ABCDEF"))

        assertFalse(WorkProjectModel.isColor(null))
        assertFalse(WorkProjectModel.isColor(""))
        assertFalse(WorkProjectModel.isColor("e5484d"))          // missing #
        assertFalse(WorkProjectModel.isColor("#e5484"))          // too short
        assertFalse(WorkProjectModel.isColor("#e5484d00"))       // too long (8 chars)
        assertFalse(WorkProjectModel.isColor("#GGGGGG"))         // invalid hex
        assertFalse(WorkProjectModel.isColor("red"))             // color name
    }
}
