// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.HistoryApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertContentEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** Artifacts API (SPEC §18.2): paths, parameters, and the token only ever in the header. */
class ArtifactsApiTest {
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(body: String, type: String = "application/json") =
        HistoryApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond(body, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, type))
        }))

    @Test fun listOfAConversation() = runTest {
        val list = api("""{"conversation_id":"c1","artifacts":[{"id":"a1","type":"chart","language":null,"title":"Rainfall",
            "latest_version":2,"versions":[{"version":1,"type":"chart","title":"Rainfall","size":120,"message_id":"m1","created_at":1.0},
            {"version":2,"type":"chart","title":"Rainfall","size":140,"message_id":"m3","created_at":2.0}],
            "created_at":1.0,"updated_at":2.0,"conversation_id":"c1","owner":"alice"}]}""").artifacts("c1")
        assertEquals("/v1/history/conversations/c1/artifacts", seen.single().url.encodedPath)
        val a = list.artifacts.single()
        assertEquals(2, a.latestVersion)
        assertEquals(listOf(1, 2), a.versions.map { it.version })
        assertEquals("m3", a.versions.last().messageId)
    }

    @Test fun oneVersionWithContent() = runTest {
        val c = api("""{"id":"a1","conversation_id":"c1","owner":"alice","type":"code","language":"python","title":"Sorter",
            "latest_version":3,"created_at":1.0,"updated_at":3.0,"versions":[{"version":1,"type":"markdown","title":"Notes","size":5,"created_at":1.0}],
            "version":1,"content":"# Hi","size":4,"version_title":"Notes","version_type":"markdown","filename":"notes.md","mime":"text/markdown"}""")
            .artifact("a1", 1)
        assertEquals("/v1/artifacts/a1", seen.single().url.encodedPath)
        assertEquals("1", seen.single().url.parameters["version"])
        assertEquals("# Hi", c.content)
        assertEquals("markdown", c.shownType)
        assertEquals("Notes", c.shownTitle)
        assertEquals("notes.md", c.filename)
        assertEquals("text/markdown", c.mime)
    }

    @Test fun allArtifactsAcrossConversations() = runTest {
        val page = api("""{"results":[{"id":"a2","conversation_id":"c2","conversation_title":"Trip","type":"chart",
            "title":"Budget","latest_version":1,"updated_at":5.0}],"next_before":5.0}""").allArtifacts(before = 9.0, limit = 20)
        assertEquals("/v1/artifacts", seen.single().url.encodedPath)
        assertEquals("9.0", seen.single().url.parameters["before"])
        assertEquals("20", seen.single().url.parameters["limit"])
        assertEquals("Trip", page.results.single().conversationTitle)
        assertEquals(5.0, page.nextBefore)
    }

    @Test fun latestWhenNoVersion() = runTest {
        api("""{"id":"a1","version":3,"content":"x"}""").artifact("a1")
        assertNull(seen.single().url.parameters["version"])
    }

    @Test fun renderUsesBearerHeaderNeverTheUrl() = runTest {
        val html = api("<!doctype html><p>ok</p>", "text/html; charset=utf-8").renderArtifact("a 1", 2, "dark", "it")
        val req = seen.single()
        assertEquals("<!doctype html><p>ok</p>", html)
        assertEquals("/v1/artifacts/a%201/render", req.url.encodedPath)
        assertEquals("2", req.url.parameters["version"])
        assertEquals("dark", req.url.parameters["theme"])
        assertEquals("it", req.url.parameters["lang"])
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
        assertFalse("sbmcp_t" in req.url.toString())
        assertTrue(req.headers[HttpHeaders.Cookie] == null)
    }

    @Test fun binaryVersionDecodesWithSummaryNotBytes() = runTest {
        val c = api("""{"id":"a9","type":"pdf","title":"Report","version":1,"content":"PDF, 2 pages: Report",
            "size":2048,"binary":true,"mime":"application/pdf","filename":"report.pdf"}""").artifact("a9", 1)
        assertTrue(c.binary)
        assertEquals(io.github.enricof64.eri.shared.history.ArtifactType.PDF, io.github.enricof64.eri.shared.history.ArtifactType.fromWire(c.shownType))
        assertEquals("application/pdf", c.mime)
        assertEquals("report.pdf", c.filename)
        assertEquals(2048, c.size)
    }

    @Test fun textVersionIsNotBinaryByDefault() = runTest {
        assertFalse(api("""{"id":"a1","version":1,"content":"x"}""").artifact("a1").binary)
    }

    @Test fun downloadReturnsRawBytesWithBearerHeader() = runTest {
        // not valid UTF-8 on purpose: the bytes must arrive untouched
        val pdf = byteArrayOf(0x25, 0x50, 0x44, 0x46, 0x2D, 0xE2.toByte(), 0xFF.toByte(), 0x00, 0x0A)
        val http = brainHttpClient(MockEngine { req ->
            seen += req
            respond(pdf, HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/pdf"))
        })
        val bytes = HistoryApi("https://assist.example", "sbmcp_t", http).downloadArtifact("a 9", 2)
        val req = seen.single()
        assertContentEquals(pdf, bytes)
        assertEquals("/v1/artifacts/a%209/download", req.url.encodedPath)
        assertEquals("2", req.url.parameters["version"])
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
        assertFalse("sbmcp_t" in req.url.toString())
    }

    @Test fun downloadLatestWhenNoVersion() = runTest {
        api("x", "application/pdf").downloadArtifact("a9", null)
        assertNull(seen.single().url.parameters["version"])
    }

    @Test fun downloadErrorBecomesBrainApiException() = runTest {
        val http = brainHttpClient(MockEngine { respond("""{"error":"not found"}""", HttpStatusCode.NotFound,
            headersOf(HttpHeaders.ContentType, "application/json")) })
        val e = assertFailsWith<BrainApiException> { HistoryApi("https://assist.example", "t", http).downloadArtifact("nope", 1) }
        assertEquals(404, e.status)
    }
}
