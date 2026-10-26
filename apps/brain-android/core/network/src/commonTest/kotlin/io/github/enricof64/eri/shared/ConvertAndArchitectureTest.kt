package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ConvertRequest
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.net.WorkApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.work.ArchitectureView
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
            """{"id":"$fid","name":"Chat","owner":"enrico","managed":true}""")
        assertTrue(proj.managed)

        val projNoManaged = BrainJson.decodeFromString(HistoryProject.serializer(),
            """{"id":"$fid","name":"Chat","owner":"enrico"}""")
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
