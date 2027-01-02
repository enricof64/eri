// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.request.HttpResponseData
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.respondError
import io.ktor.client.request.HttpRequestData
import io.ktor.client.plugins.HttpTimeoutCapability
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** [NativeBackend] against a scripted server: URLs, headers, decoding and the error mapping. Invented data only. */
class NativeBackendTest {
    private val seen = ArrayList<HttpRequestData>()
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    private fun backend(handler: MockRequestHandleScope.(HttpRequestData) -> HttpResponseData): NativeBackend {
        val engine = MockEngine { req -> seen.add(req); handler(req) }
        return NativeBackend("https://files.example.test/", { "sbmcp_test" }, HttpClient(engine))
    }

    

    @Test fun spacesAreReadWithTheBearer() = runTest {
        val b = backend { respond("""{"spaces":[{"name":"alice","role":"owner","manage":true,"writable":true,"root":"r1"}]}""", HttpStatusCode.OK, json) }
        val s = b.spaces().single()
        assertEquals("alice", s.name); assertEquals(SpaceRole.OWNER, s.spaceRole)
        assertEquals("https://files.example.test/v1/files/spaces", seen.single().url.toString())
        assertEquals("Bearer sbmcp_test", seen.single().headers[HttpHeaders.Authorization])
    }

    @Test fun onlyListingsGetTheShortTimeout() = runTest {
        val b = backend { req ->
            when {
                req.url.encodedPath.endsWith("/tree") -> respond("""{"items":[]}""", HttpStatusCode.OK, json)
                req.url.encodedPath.endsWith("/spaces") -> respond("""{"spaces":[]}""", HttpStatusCode.OK, json)
                else -> respond("""{"id":"x","name":"n"}""", HttpStatusCode.OK, json)
            }
        }
        b.listFolder("alice"); b.spaces(); b.item("alice", "i1")
        val limits = seen.map { it.getCapabilityOrNull(HttpTimeoutCapability)?.requestTimeoutMillis }
        assertEquals(listOf(NativeBackend.LIST_TIMEOUT_MS, NativeBackend.LIST_TIMEOUT_MS, null), limits, "an item read keeps the client's own limit")
    }

    @Test fun folderPageCarriesParentAfterAndLimit() = runTest {
        val b = backend { respond("""{"parent":"p1","etag":"d3","items":[{"id":"i1","name":"Straße 1.pdf","size":10}],"next":"Straße 1.pdf"}""", HttpStatusCode.OK, json) }
        val page = b.listFolder("alice", "p1", "A", 100)
        assertEquals("Straße 1.pdf", page.next)
        val u = seen.single().url
        assertEquals("/v1/files/alice/tree", u.encodedPath)
        assertEquals("p1", u.parameters["parent"]); assertEquals("A", u.parameters["after"]); assertEquals("100", u.parameters["limit"])
    }

    @Test fun rootFolderSendsNoParent() = runTest {
        val b = backend { respond("""{"items":[]}""", HttpStatusCode.OK, json) }
        b.listFolder("alice")
        assertFalse(seen.single().url.parameters.contains("parent"))
        assertFalse(seen.single().url.parameters.contains("after"))
    }

    @Test fun idsAreEscapedInThePath() = runTest {
        val b = backend { respond("""{"id":"x","name":"n"}""", HttpStatusCode.OK, json) }
        b.item("al ice", "a/b?c")
        assertEquals("/v1/files/al%20ice/items/a%2Fb%3Fc", seen.single().url.encodedPath)
    }

    @Test fun rangeReads() = runTest {
        val b = backend { respond(byteArrayOf(1, 2, 3), HttpStatusCode.PartialContent) }
        assertContentEquals(byteArrayOf(1, 2, 3), b.readContent("alice", "i1", 100, 3))
        assertEquals("bytes=100-102", seen.last().headers[HttpHeaders.Range])
        b.readContent("alice", "i1", 100, null)
        assertEquals("bytes=100-", seen.last().headers[HttpHeaders.Range])
        b.readContent("alice", "i1")
        assertEquals(null, seen.last().headers[HttpHeaders.Range])
    }

    @Test fun thumbnailSizeSnapsToTheServerSizes() = runTest {
        val b = backend { respond(byteArrayOf(9), HttpStatusCode.OK) }
        b.thumbnail("alice", "i1", 200); assertEquals("256", seen.last().url.parameters["size"])
        b.thumbnail("alice", "i1", 99); assertEquals("128", seen.last().url.parameters["size"])
        b.thumbnail("alice", "i1", 4000); assertEquals("512", seen.last().url.parameters["size"])
    }

    @Test fun previewReadsKindAndTruncation() = runTest {
        val b = backend { respond("# Title", HttpStatusCode.OK, headersOf("X-Preview-Kind" to listOf("markdown"), "X-Preview-Truncated" to listOf("1"))) }
        val p = b.preview("alice", "i1")
        assertEquals("markdown", p.kind); assertTrue(p.truncated); assertEquals("# Title", p.bytes.decodeToString())
    }

    @Test fun aPdfPreviewIsClientRender() = runTest {
        val b = backend { respond("""{"error":{"code":"client_render","message":"x"}}""", HttpStatusCode.UnsupportedMediaType, json) }
        assertIs<FilesError.ClientRender>(runCatching { b.preview("alice", "i1") }.exceptionOrNull())
    }

    @Test fun searchAcrossSpacesAndInOne() = runTest {
        val b = backend { respond("""{"items":[{"id":"i1","name":"Tax.pdf","path":"Taxes/Tax.pdf","space":"alice"}],"limit":50}""", HttpStatusCode.OK, json) }
        assertEquals("Taxes/Tax.pdf", b.searchNames("tax").single().path)
        assertFalse(seen.last().url.parameters.contains("space"))
        b.searchNames("tax", "alice"); assertEquals("alice", seen.last().url.parameters["space"])
        assertEquals("tax", seen.last().url.parameters["q"])
    }

    @Test fun errorsMapThroughTheS0Taxonomy() = runTest {
        val forbidden = backend { respondError(HttpStatusCode.Forbidden, """{"error":{"code":"forbidden","message":"x"}}""", json) }
        assertIs<FilesError.Forbidden>(runCatching { forbidden.spaces() }.exceptionOrNull())
        val down = backend { respondError(HttpStatusCode.InternalServerError) }
        assertIs<FilesError.Server>(runCatching { down.spaces() }.exceptionOrNull())
        val gone = backend { respondError(HttpStatusCode.Unauthorized) }
        assertIs<FilesError.Unauthorized>(runCatching { gone.spaces() }.exceptionOrNull())
    }

    @Test fun anUnreadableAnswerIsDecode() = runTest {
        val b = backend { respond("not json", HttpStatusCode.OK, json) }
        assertIs<FilesError.Decode>(runCatching { b.spaces() }.exceptionOrNull())
    }

    @Test fun aDeadConnectionIsUnreachable() = runTest {
        val b = backend { throw RuntimeException("boom") }
        assertIs<FilesError.Unreachable>(runCatching { b.spaces() }.exceptionOrNull())
    }

    @Test fun theReadPathAloneOffersNoWrites() = runTest {
        // the S1 capability set stays available (demo, read-only token): nothing that writes is in it
        for (c in listOf(Capability.WRITE, Capability.RESUMABLE_UPLOAD, Capability.OP_LOOKUP, Capability.TWO_WAY_SYNC, Capability.SHARE_WITH_PEOPLE)) {
            assertFalse(c in NativeBackend.READ_PATH, "$c")
        }
        assertFalse(FilesGate.allowed(FilesAction.UPLOAD, NativeBackend.READ_PATH, SpaceRole.OWNER))
        assertTrue(FilesGate.allowed(FilesAction.PIN_OFFLINE, NativeBackend.READ_PATH, SpaceRole.READ))
    }
}
