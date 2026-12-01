// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.FolderScope
import io.github.enricof64.eri.shared.history.SaveToProjectRequest
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ProjectFoldersApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class ProjectFoldersApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        ProjectFoldersApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun pickerSendsOwnerPathAndQuery() = runTest {
        val a = api(body = """{"provider":"nextcloud","configured":true,"owner":"family","path":"/Work","parent":"/",
            "folders":[{"name":"Client X","path":"/Work/Client X"}]}""")
        val l = a.folders(owner = "family", path = "/Work", query = " cli ")
        val r = seen.single()
        assertEquals("/v1/history/folders", r.url.encodedPath)
        assertEquals("family", r.url.parameters["owner"])
        assertEquals("/Work", r.url.parameters["path"])
        assertEquals("cli", r.url.parameters["q"])
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        assertEquals("/Work/Client X", l.folders.single().path)
    }

    @Test fun notConfiguredIsAnOrdinaryAnswer() = runTest {
        val l = api(body = """{"provider":"nextcloud","configured":false,"folders":[]}""").folders()
        assertFalse(l.configured)
        assertTrue(seen.single().url.parameters.isEmpty())
    }

    @Test fun filesPreviewAndReindexPaths() = runTest {
        val a = api(body = """{"configured":true,"entries":[]}""")
        a.files("p 1", folder = 1, path = "/W/sub")
        assertEquals("/v1/history/projects/p%201/files", seen.last().url.encodedPath)
        assertEquals("1", seen.last().url.parameters["folder"])
        assertEquals("/W/sub", seen.last().url.parameters["path"])
        runCatching { a.preview("p1", "/W/a.md") }
        assertEquals("/v1/history/projects/p1/files/preview", seen.last().url.encodedPath)
        assertEquals("/W/a.md", seen.last().url.parameters["path"])
        runCatching { a.reindex(FolderScope.project("p1")) }
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/history/projects/p1/reindex", seen.last().url.encodedPath)
    }

    @Test fun conversationScopePaths() = runTest {
        val a = api(body = """{"configured":true,"entries":[]}""")
        val c = FolderScope.conversation("c 1")
        a.files(c, folder = 0)
        assertEquals("/v1/history/conversations/c%201/files", seen.last().url.encodedPath)
        runCatching { a.preview(c, "/W/a.md", "local") }
        assertEquals("/v1/history/conversations/c%201/files/preview", seen.last().url.encodedPath)
        assertEquals("local", seen.last().url.parameters["provider"])
        runCatching { a.reindexStatus(c) }
        assertEquals("/v1/history/conversations/c%201/reindex", seen.last().url.encodedPath)
    }

    @Test fun saveToProjectDryRunBody() = runTest {
        val a = api(body = """{"folder":"/W","filename":"Answer.md","exists":false}""")
        val r = a.saveToProject("c1", "m1", SaveToProjectRequest(dryRun = true))
        assertEquals("/v1/history/conversations/c1/messages/m1/save-to-project", seen.single().url.encodedPath)
        val o = Json.parseToJsonElement(bodies.single()).jsonObject
        assertEquals("true", o["dry_run"].toString())
        assertFalse("filename" in o)
        assertEquals("Answer.md", r.filename)
    }

    @Test fun rateLimitIsABrainApiException() = runTest {
        val a = api(HttpStatusCode.TooManyRequests,
            """{"error":{"code":"projects.reindex_rate_limited","message":"Try again in 9 minutes"}}""")
        val e = assertFailsWith<BrainApiException> { a.reindex(FolderScope.project("p1")) }
        assertEquals(429, e.status)
        assertEquals("projects.reindex_rate_limited", e.code)
    }
}
