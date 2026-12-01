// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ConvertRequest
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.MergeRequest
import io.github.enricof64.eri.shared.history.MergeResult
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.net.WorkApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.work.ArchitectureView
import io.github.enricof64.eri.shared.work.HubProject
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Convert personal folder to work project, and project architecture. */
class ConvertAndArchitectureTest {
    private val ws = "ws_01JAAAAAAAAAAAAAAAAAAAAAAA"
    private val pid = "pr_01JBBBBBBBBBBBBBBBBBBBBBB"
    private val fid = "f_01JCCCCCCCCCCCCCCCCCCCCCC"

    @Test
    fun historyProjectParsesManaged() {
        val proj = BrainJson.decodeFromString(HistoryProject.serializer(),
            """{"id":"$fid","name":"Chat","owner":"alice","managed":true}""")
        assertTrue(proj.managed)

        val projNoManaged = BrainJson.decodeFromString(HistoryProject.serializer(),
            """{"id":"$fid","name":"Chat","owner":"alice"}""")
        assertFalse(projNoManaged.managed)
    }

    @Test
    fun convertProjectDryRunAndCommit() = runTest {
        var callCount = 0
        val engine = MockEngine { req ->
            callCount++
            if (callCount == 1) {
                respond(
                    """{"dry_run":true,"creates_project":true,"counts":{"chats":5},"blockers":{},"plan_id":"cv_abc123"}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
            } else {
                respond(
                    """{"dry_run":false,"converted":true,"folder_id":"$fid","brain_project_id":"$pid","space_id":"$ws","counts":{"chats":5},"blockers":{}}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
            }
        }
        val api = HistoryApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine))

        val dryResult = api.convertProject(fid, ConvertRequest(
            targetSpaceId = ws,
            dryRun = true,
            shareChats = false,
            planId = null
        ))
        assertTrue(dryResult.dryRun)
        assertTrue(dryResult.createsProject)
        assertEquals(5, dryResult.chats)
        assertEquals("cv_abc123", dryResult.planId)

        val result = api.convertProject(fid, ConvertRequest(
            targetSpaceId = ws,
            dryRun = false,
            shareChats = true,
            planId = "cv_abc123"
        ))
        assertFalse(result.dryRun)
        assertTrue(result.converted)
        assertEquals(fid, result.folderId)
        assertEquals(pid, result.brainProjectId)
        assertEquals(ws, result.spaceId)
    }

    @Test
    fun mergeProjectDryRunAndCommit() = runTest {
        var callCount = 0
        val engine = MockEngine { req ->
            callCount++
            if (callCount == 1) {
                respond(
                    """{"dry_run":true,"folder":{"id":"$fid","name":"MyFolder"},"target":{"id":"wf1","name":"WorkFolder"},"project":{"id":"$pid","name":"Project"},"chat_folder_id":"cf1","counts":{"chats":2},"blockers":{},"adds":{"instructions":true,"links":[],"skipped":[]},"options":{},"plan_id":"mg_abc123"}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
            } else {
                respond(
                    """{"dry_run":false,"merged":true,"folder_id":"$fid","brain_project_id":"$pid","space_id":"$ws","archived_folder_id":"af1","counts":{"chats":2},"blockers":{}}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
            }
        }
        val api = HistoryApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine))

        val dryResult = api.mergeProject(fid, MergeRequest(
            targetSpaceId = ws,
            targetProjectId = pid,
            dryRun = true,
            shareChats = false,
            planId = null
        ))
        assertTrue(dryResult.dryRun)
        assertEquals(2, dryResult.chats)
        assertEquals("mg_abc123", dryResult.planId)
        assertTrue(dryResult.adds.instructions)

        val result = api.mergeProject(fid, MergeRequest(
            targetSpaceId = ws,
            targetProjectId = pid,
            dryRun = false,
            shareChats = true,
            planId = "mg_abc123"
        ))
        assertFalse(result.dryRun)
        assertTrue(result.merged)
        assertEquals(fid, result.folderId)
        assertEquals(pid, result.brainProjectId)
        assertEquals(ws, result.spaceId)
        assertEquals("af1", result.archivedFolderId)
    }

    @Test
    fun mergeRequestEncodesSnakeCase() {
        val req = MergeRequest(
            targetSpaceId = "ws1",
            targetProjectId = "wf1",
            dryRun = true,
            shareChats = false,
            planId = "mg_1"
        )
        val json = BrainJson.encodeToString(MergeRequest.serializer(), req)
        assertTrue(json.contains("target_space_id"))
        assertTrue(json.contains("target_project_id"))
        assertTrue(json.contains("dry_run"))
        assertTrue(json.contains("share_chats"))
        assertTrue(json.contains("plan_id"))
    }

    @Test
    fun mergeResultDecodesWithDefaults() {
        val minimal = BrainJson.decodeFromString(MergeResult.serializer(),
            """{"dry_run":true,"counts":{"chats":1},"blockers":{}}""")
        assertTrue(minimal.dryRun)
        assertEquals(1, minimal.chats)
        assertTrue(minimal.adds.instructions == false)
        assertEquals(emptyList(), minimal.adds.links)
        assertEquals(emptyList(), minimal.adds.skipped)
    }

    @Test
    fun hubProjectDecodesColor() {
        val withColor = BrainJson.decodeFromString(HubProject.serializer(),
            """{"id":"p1","name":"Project 1","color":"#e5484d"}""")
        assertEquals("p1", withColor.id)
        assertEquals("#e5484d", withColor.color)

        val withoutColor = BrainJson.decodeFromString(HubProject.serializer(),
            """{"id":"p2","name":"Project 2"}""")
        assertEquals("p2", withoutColor.id)
        assertTrue(withoutColor.color == null)
    }

    @Test
    fun architectureViewParsesAvailabilityAndDiagram() {
        val available = BrainJson.decodeFromString(ArchitectureView.serializer(),
            """{"available":true,"level":"services","repo":"acme/app","mermaid":"graph TD; A[Service A]"}""")
        assertTrue(available.available)
        assertEquals("services", available.level)
        assertEquals("acme/app", available.repo)
        assertEquals("graph TD; A[Service A]", available.mermaid)

        val unavailable = BrainJson.decodeFromString(ArchitectureView.serializer(),
            """{"available":false,"reason":"no_repo"}""")
        assertFalse(unavailable.available)
        assertEquals("no_repo", unavailable.reason)
    }

    @Test
    fun architectureCallsCarrySpaceHeader() = runTest {
        val seenHeaders = mutableListOf<String?>()
        val seenPaths = mutableListOf<String>()
        val engine = MockEngine { req ->
            seenHeaders += req.headers["X-Brain-Space"]
            seenPaths += req.url.encodedPath
            when {
                "/render" in req.url.encodedPath -> respond(
                    "<html><body>Diagram</body></html>",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "text/html; charset=utf-8")
                )
                "/merge" in req.url.encodedPath -> respond(
                    """{"review":{"started":true}}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
                else -> respond(
                    """{"available":true,"level":"services","repo":"acme/app","mermaid":"graph TD;"}""",
                    HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")
                )
            }
        }
        val api = WorkApi("https://brain.example", "sbmcp_alice", brainHttpClient(engine), ws)

        val arch = api.architecture(pid, level = "modules")
        assertTrue(arch.available)

        val html = api.architectureHtml(pid, level = "files", dark = true, lang = "it")
        assertTrue(html.contains("Diagram"))

        val result = api.mergeSession("s1")
        assertTrue(result.containsKey("review"))

        assertEquals(ws, seenHeaders[0], "architecture request should have space header")
        assertEquals(ws, seenHeaders[1], "render request should have space header")
        assertEquals(ws, seenHeaders[2], "merge request should have space header")
        assertTrue("/architecture" in seenPaths[0], "first request should be architecture")
        assertTrue("/architecture/render" in seenPaths[1], "second request should be render")
        assertTrue("/v1/code/sessions/s1/merge" in seenPaths[2], "third request should be merge")
    }
}
