// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.remote

import io.github.enricof64.eri.archive.app.BrowseProblem
import io.github.enricof64.eri.archive.app.Listing
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import io.ktor.content.ByteArrayContent
import kotlinx.coroutines.test.runTest
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

class DavClientTest {
    private val base = "https://files.example.org/dav/alice"
    private val seen = ArrayList<HttpRequestData>()

    private fun client(handler: suspend MockRequestHandleScope.(HttpRequestData) -> io.ktor.client.request.HttpResponseData): DavClient {
        val http = brainHttpClient(engine = MockEngine { req -> seen += req; handler(req) }, lanOnlyCleartext = true)
        return DavClient(http, base, "alice", { "s3cret" })
    }

    private val multistatus = """<?xml version="1.0"?><d:multistatus xmlns:d="DAV:"><d:response><d:href>/dav/alice/</d:href><d:propstat><d:prop><d:resourcetype><d:collection/></d:resourcetype></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response><d:response><d:href>/dav/alice/a.txt</d:href><d:propstat><d:prop><d:resourcetype/><d:getcontentlength>3</d:getcontentlength></d:prop><d:status>HTTP/1.1 200 OK</d:status></d:propstat></d:response></d:multistatus>"""

    @Test fun listSendsDepthOneAndBasicAuthAndParses() = runTest {
        val c = client { respond(multistatus, HttpStatusCode.MultiStatus, headersOf(HttpHeaders.ContentType, "application/xml")) }
        val l = assertIs<Listing.Ok>(c.list(""))
        assertEquals(listOf("a.txt"), l.entries.map { it.name })
        val r = seen.single()
        assertEquals("PROPFIND", r.method.value)
        assertEquals("1", r.headers["Depth"])
        assertEquals("https://files.example.org/dav/alice/", r.url.toString())
        assertTrue(r.headers[HttpHeaders.Authorization]!!.startsWith("Basic "))
    }

    @Test fun aWrongPasswordIsAuthNotUnreachable() = runTest {
        val c = client { respond("", HttpStatusCode.Unauthorized) }
        assertEquals(Listing.Failed(BrowseProblem.AUTH), c.list(""))
        assertEquals(RemoteFailure.Kind.AUTH, assertFailsWith<RemoteFailure> { c.probe() }.kind)
    }

    @Test fun aRedirectIsNeverFollowedAndIsNotSuccess() = runTest {
        val c = client { respond("", HttpStatusCode.MovedPermanently, headersOf(HttpHeaders.Location, "https://elsewhere.example.net/")) }
        assertEquals(RemoteFailure.Kind.MOVED, assertFailsWith<RemoteFailure> { c.probe() }.kind)
        assertEquals(1, seen.size)
    }

    @Test fun aPageThatIsNotWebdavIsABadAnswer() = runTest {
        val c = client { respond("<html>hi</html>", HttpStatusCode.OK) }
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { c.probe() }.kind)
    }

    @Test fun plainHttpToAPublicAddressIsRefusedBeforeAnythingIsSent() = runTest {
        val http = brainHttpClient(engine = MockEngine { respond("", HttpStatusCode.MultiStatus) }, lanOnlyCleartext = true)
        val c = DavClient(http, "http://files.example.org/dav", "alice", { "s3cret" })
        assertEquals(RemoteFailure.Kind.UNREACHABLE, assertFailsWith<RemoteFailure> { c.probe() }.kind)
    }

    @Test fun uploadNeverReplaces() = runTest {
        val c = client { respond("", HttpStatusCode.Created) }
        c.upload("Plans/new file.txt", 3, ByteArrayInputStream(byteArrayOf(1, 2, 3)), {})
        val r = seen.single()
        assertEquals("PUT", r.method.value)
        assertEquals("*", r.headers[HttpHeaders.IfNoneMatch])
        assertEquals("https://files.example.org/dav/alice/Plans/new%20file.txt", r.url.toString())
        val taken = client { respond("", HttpStatusCode.PreconditionFailed) }
        assertEquals(RemoteFailure.Kind.EXISTS, assertFailsWith<RemoteFailure> { taken.upload("a.txt", 1, ByteArrayInputStream(byteArrayOf(1)), {}) }.kind)
    }

    @Test fun moveNeverReplacesAndSaysWhereTo() = runTest {
        val c = client { respond("", HttpStatusCode.Created) }
        c.rename("a.txt", "Plans/b c.txt")
        val r = seen.single()
        assertEquals("MOVE", r.method.value)
        assertEquals("F", r.headers["Overwrite"])
        assertEquals("https://files.example.org/dav/alice/Plans/b%20c.txt", r.headers["Destination"])
    }

    @Test fun mkdirAndDeleteUseTheirOwnWords() = runTest {
        val c = client { respond("", HttpStatusCode.Created) }
        c.mkdir("New")
        assertEquals("MKCOL", seen.last().method.value)
        assertEquals("https://files.example.org/dav/alice/New/", seen.last().url.toString())
        val d = client { respond("", HttpStatusCode.NoContent) }
        d.delete("a.txt")
        assertEquals("DELETE", seen.last().method.value)
        val exists = client { respond("", HttpStatusCode.MethodNotAllowed) }
        assertEquals(RemoteFailure.Kind.EXISTS, assertFailsWith<RemoteFailure> { exists.mkdir("New") }.kind)
    }

    @Test fun downloadWritesAndAShortReadIsAnError() = runTest {
        val ok = client { respond(byteArrayOf(1, 2, 3, 4), HttpStatusCode.OK) }
        val out = ByteArrayOutputStream()
        ok.download("a.bin", 4, out) {}
        assertEquals(4, out.size())
        val short = client { respond(byteArrayOf(1, 2), HttpStatusCode.OK) }
        assertEquals(RemoteFailure.Kind.BAD_ANSWER, assertFailsWith<RemoteFailure> { short.download("a.bin", 4, ByteArrayOutputStream()) {} }.kind)
    }

    @Test fun aPathThatClimbsOutIsRefusedBeforeAnyRequest() = runTest {
        val c = client { respond("", HttpStatusCode.OK) }
        assertEquals(Listing.Failed(BrowseProblem.OUTSIDE), c.list("../bob"))
        assertTrue(seen.isEmpty())
    }
}
