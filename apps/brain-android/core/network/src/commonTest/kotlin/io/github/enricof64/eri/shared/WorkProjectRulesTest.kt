// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.work.ArchNotice
import io.github.enricof64.eri.shared.work.ForgePull
import io.github.enricof64.eri.shared.work.ForgeRun
import io.github.enricof64.eri.shared.work.ForgeView
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectLink
import io.github.enricof64.eri.shared.work.WorkProjectRules
import io.github.enricof64.eri.shared.work.ArchSummary
import io.github.enricof64.eri.shared.work.ForgeUpstream
import io.github.enricof64.eri.shared.work.ActivityItem
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.

class WorkProjectRulesTest {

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
        val rows = WorkProjectRules.prRows(code).associateBy { it.number }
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
        val rows = WorkProjectRules.prRows(code)
        assertEquals(emptyList(), rows)
    }

    @Test
    fun prRowsReturnsEmptyWhenNoPulls() {
        val code = ProjectCode(available = true, eriCode = true)
        val rows = WorkProjectRules.prRows(code)
        assertEquals(emptyList(), rows)
    }

    @Test
    fun localFoldersFiltersCodePath() {
        val links = listOf(
            ProjectLink(kind = "code_path", ref = "/src/main"),
            ProjectLink(kind = "nextcloud_folder", ref = "/Work"),
            ProjectLink(kind = "code_path", ref = "/docs"),
        )
        val folders = WorkProjectRules.localFolders(links)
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
        val rows = WorkProjectRules.folderRows(links, knowledge)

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
    fun isColorValidatesHexFormat() {
        assertTrue(WorkProjectRules.isColor("#e5484d"))
        assertTrue(WorkProjectRules.isColor("#ffffff"))
        assertTrue(WorkProjectRules.isColor("#000000"))
        assertTrue(WorkProjectRules.isColor("#ABCDEF"))

        assertFalse(WorkProjectRules.isColor(null))
        assertFalse(WorkProjectRules.isColor(""))
        assertFalse(WorkProjectRules.isColor("e5484d"))          // missing #
        assertFalse(WorkProjectRules.isColor("#e5484"))          // too short
        assertFalse(WorkProjectRules.isColor("#e5484d00"))       // too long (8 chars)
        assertFalse(WorkProjectRules.isColor("#GGGGGG"))         // invalid hex
        assertFalse(WorkProjectRules.isColor("red"))             // color name
    }

    @Test
    fun archNoticeMapsMappedReasonsCorrectly() {
        assertEquals(ArchNotice.NOT_READY, WorkProjectRules.archNotice("no_graph"))
        assertEquals(ArchNotice.NOT_READY, WorkProjectRules.archNotice("no_compose"))
        assertEquals(ArchNotice.NO_REPO, WorkProjectRules.archNotice("no_repo"))
        assertEquals(ArchNotice.NO_PERMISSION, WorkProjectRules.archNotice("no_code_permission"))
        assertEquals(ArchNotice.NOT_CONFIGURED, WorkProjectRules.archNotice("not_configured"))
        assertEquals(ArchNotice.EMPTY_SCOPE, WorkProjectRules.archNotice("empty_scope"))
        assertEquals(ArchNotice.EMPTY_SCOPE, WorkProjectRules.archNotice("bad_scope"))
        assertEquals(ArchNotice.UNAVAILABLE, WorkProjectRules.archNotice(null))
        assertEquals(ArchNotice.UNAVAILABLE, WorkProjectRules.archNotice("unavailable"))
        assertEquals(ArchNotice.UNAVAILABLE, WorkProjectRules.archNotice("unknown_reason"))
    }

    @Test
    fun workProjectUriEncodesIdsAndFormatsCorrectly() {
        val uri = WorkProjectRules.workProjectUri("ws_01JA0000000000000000000ABC", "pr_01JA0000000000000000000XYZ")
        assertEquals("brain://work/ws_01JA0000000000000000000ABC/projects/pr_01JA0000000000000000000XYZ", uri)
    }

    @Test
    fun workProjectUriEncodesSpecialCharacters() {
        val uri = WorkProjectRules.workProjectUri("ws space", "pr/project")
        assertEquals("brain://work/ws%20space/projects/pr%2Fproject", uri)
    }

    @Test
    fun webUrlFormatsUrlWithoutTrailingSlashAndEncodesIds() {
        val url = WorkProjectRules.webUrl("https://example.com", "ws_01JA0000000000000000000ABC", "pr_01JA0000000000000000000XYZ")
        assertEquals("https://example.com/?space=ws_01JA0000000000000000000ABC&project=pr_01JA0000000000000000000XYZ", url)
    }

    @Test
    fun webUrlTrimsTrailingSlashAndWhitespace() {
        val url = WorkProjectRules.webUrl("https://example.com/ ", "ws_test", "pr_test")
        assertEquals("https://example.com/?space=ws_test&project=pr_test", url)
    }

    @Test
    fun webUrlHandlesUrlWithPath() {
        val url = WorkProjectRules.webUrl("https://example.com/brain/", "ws_test", "pr_test")
        assertEquals("https://example.com/brain/?space=ws_test&project=pr_test", url)
    }

    @Test
    fun webUrlEncodesSpecialCharacters() {
        val url = WorkProjectRules.webUrl("https://example.com", "ws space", "pr/project")
        assertEquals("https://example.com/?space=ws%20space&project=pr%2Fproject", url)
    }

    @Test
    fun newFolderPathBuildsCorrectPaths() {
        // Nextcloud: "/" parent
        assertEquals("/folder", WorkProjectRules.newFolderPath("nextcloud_folder", "/", "folder"))
        // Nextcloud: nested parent
        assertEquals("/parent/folder", WorkProjectRules.newFolderPath("nextcloud_folder", "/parent", "folder"))
        // Note: empty parent
        assertEquals("folder", WorkProjectRules.newFolderPath("note_folder", "", "folder"))
        // Note: nested parent
        assertEquals("parent/folder", WorkProjectRules.newFolderPath("note_folder", "parent", "folder"))
    }

    @Test
    fun newFolderPathRejectsInvalidNames() {
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", ""))
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", "  "))
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", "folder/sub"))
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", "folder\\sub"))
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", "."))
        assertNull(WorkProjectRules.newFolderPath("nextcloud_folder", "/", ".."))
    }

    @Test
    fun canPickAllowsOnlyNonRootPaths() {
        assertFalse(WorkProjectRules.canPick("nextcloud_folder", "/"))
        assertTrue(WorkProjectRules.canPick("nextcloud_folder", "/folder"))
        assertFalse(WorkProjectRules.canPick("note_folder", ""))
        assertTrue(WorkProjectRules.canPick("note_folder", "folder"))
        assertFalse(WorkProjectRules.canPick("unknown", "any"))
    }

    @Test
    fun upstreamLineExtractsValues() {
        val upstream = ForgeUpstream(fullName = "org/upstream", aheadBy = 5, behindBy = 3)
        val state = WorkProjectRules.upstreamLine(upstream)
        assertEquals("org/upstream", state?.fullName)
        assertEquals(5, state?.ahead)
        assertEquals(3, state?.behind)
    }

    @Test
    fun upstreamLineReturnsNullWhenAbsent() {
        assertNull(WorkProjectRules.upstreamLine(null))
    }

    @Test
    fun archStatsExtractsNodesAndEdges() {
        val stats = ArchSummary(
            available = true,
            stats = buildJsonObject {
                put("nodes", 9)
                put("edges", 7)
            }
        )
        val pair = WorkProjectRules.archStats(stats)
        assertEquals(Pair(9, 7), pair)
    }

    @Test
    fun archStatsReturnsNullWhenStatsAbsent() {
        val arch1 = ArchSummary(available = true)
        assertNull(WorkProjectRules.archStats(arch1))
        assertNull(WorkProjectRules.archStats(null))
    }

    @Test
    fun archStatsReturnsNullWhenFieldsMissing() {
        val stats1 = ArchSummary(available = true, stats = buildJsonObject { put("nodes", 5) })
        assertNull(WorkProjectRules.archStats(stats1))
    }

    @Test
    fun activityGroupCategorizesByKind() {
        assertEquals("ticket", WorkProjectRules.activityGroup("ticket_created"))
        assertEquals("ticket", WorkProjectRules.activityGroup("ticket_comment"))
        assertEquals("ticket", WorkProjectRules.activityGroup("ticket_status"))
        assertEquals("ticket", WorkProjectRules.activityGroup("ticket_link"))
        assertEquals("commit", WorkProjectRules.activityGroup("commit"))
        assertEquals("pr", WorkProjectRules.activityGroup("pr_open"))
        assertEquals("pr", WorkProjectRules.activityGroup("pr"))
        assertEquals("ci", WorkProjectRules.activityGroup("ci"))
        assertEquals("code", WorkProjectRules.activityGroup("code_session"))
        assertEquals("other", WorkProjectRules.activityGroup("unknown"))
        assertEquals("other", WorkProjectRules.activityGroup(""))
    }

    @Test
    fun mergeActivityDropsDuplicatesAndSortsNewestFirst() {
        val old = listOf(
            ActivityItem(kind = "ticket_created", at = "2026-10-27T10:00:00Z", ref = "tk1"),
            ActivityItem(kind = "commit", at = "2026-10-27T09:00:00Z", ref = "abc123"),
        )
        val new = listOf(
            ActivityItem(kind = "pr_open", at = "2026-10-27T11:00:00Z", ref = "pr1"),
            ActivityItem(kind = "ticket_created", at = "2026-10-27T10:00:00Z", ref = "tk1"), // duplicate
        )
        val merged = WorkProjectRules.mergeActivity(old, new)

        assertEquals(3, merged.size)
        assertEquals("2026-10-27T11:00:00Z", merged[0].at) // newest first
        assertEquals("2026-10-27T10:00:00Z", merged[1].at)
        assertEquals("2026-10-27T09:00:00Z", merged[2].at)
        assertEquals("pr_open", merged[0].kind)
        assertEquals("ticket_created", merged[1].kind)
        assertEquals("commit", merged[2].kind)
    }

    @Test
    fun mergeActivityHandlesEmptyLists() {
        val old = listOf(ActivityItem(kind = "commit", at = "2026-10-27T10:00:00Z", ref = "abc"))
        val new = emptyList<ActivityItem>()
        assertEquals(old, WorkProjectRules.mergeActivity(old, new))

        val result = WorkProjectRules.mergeActivity(emptyList(), old)
        assertEquals(old, result)
    }
}
