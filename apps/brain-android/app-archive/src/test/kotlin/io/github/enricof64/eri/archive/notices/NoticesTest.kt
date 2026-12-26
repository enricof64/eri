// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.archive.notices

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue

class NoticesTest {
    private val rows = """{"rows":[
        {"id":"r1","ts":1700000300,"kind":"move","space_to":"alice-houses","evidence":["rule:r1"],"state":"done","undo_of":null},
        {"id":"r2","ts":1700000200,"kind":"move","space_to":"alice-houses","evidence":[],"state":"undone","undo_of":null},
        {"id":"r3","ts":1700000250,"kind":"move","space_to":"alice-houses","evidence":[],"state":"done","undo_of":"r2"},
        {"id":"r4","ts":1700000100,"kind":"mkdir","space_to":"alice-houses","evidence":[],"state":"done"},
        {"id":"r5","ts":1700000050,"kind":"something-new","space_to":"","evidence":[],"state":"strange"}
    ]}"""

    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    @Test fun rowsBecomeNoticesAndUndoRowsAreLeftOut() {
        val n = NoticeParser.parse(rows)
        assertEquals(listOf("r1", "r2", "r4", "r5"), n.map { it.id })
        assertTrue(n[0].canUndo)
        assertFalse(n[1].canUndo, "an undone move cannot be undone twice")
        assertFalse(n[2].canUndo, "a folder is not a file that was filed")
        assertFalse(n[3].canUndo, "an unknown state is never offered for undo")
        assertEquals(Notice.Kind.OTHER, n[3].kind)
    }

    @Test fun garbageIsAnEmptyListNotACrash() {
        assertEquals(emptyList(), NoticeParser.parse("not json"))
        assertEquals(emptyList(), NoticeParser.parse("""{"rows":"x"}"""))
    }

    @Test fun theListAsksWithTheErIToken() = runTest {
        var auth: String? = null
        var path: String? = null
        val http = HttpClient(MockEngine { req -> auth = req.headers[HttpHeaders.Authorization]; path = req.url.encodedPathAndQuery; respond(rows, HttpStatusCode.OK, json) })
        val r = NoticesClient(http, "https://brain.example.org/", "sbmcp_invented").list(10)
        assertEquals("Bearer sbmcp_invented", auth)
        assertEquals("/v1/filing/log?limit=10", path)
        assertEquals(3, assertIs<NoticesResult.Ok>(r).notices.size, "the folder row is hidden from the list")
    }

    @Test fun aServerWithoutFilingIsNotAnError() = runTest {
        fun client(code: HttpStatusCode) = NoticesClient(HttpClient(MockEngine { respond("{}", code, json) }), "https://brain.example.org", "t")
        assertEquals(NoticesResult.NotAvailable, client(HttpStatusCode.NotFound).list())
        assertEquals(NoticesResult.Unauthorized, client(HttpStatusCode.Forbidden).list())
        assertEquals(NoticesResult.Unreachable, client(HttpStatusCode.BadGateway).list())
        val down = NoticesClient(HttpClient(MockEngine { throw java.io.IOException("down") }), "https://brain.example.org", "t")
        assertEquals(NoticesResult.Unreachable, down.list())
    }

    @Test fun undoSaysWhyItCouldNot() = runTest {
        fun undo(code: HttpStatusCode, body: String) =
            NoticesClient(HttpClient(MockEngine { assertEquals(HttpMethod.Post, it.method); respond(body, code, json) }), "https://brain.example.org", "t")
        assertEquals(UndoResult.DONE, undo(HttpStatusCode.OK, """{"ok":true}""").undo("r1"))
        assertEquals(UndoResult.MOVED_BY_PERSON, undo(HttpStatusCode.Conflict, """{"error":{"code":"filing.moved_by_person"}}""").undo("r1"))
        assertEquals(UndoResult.NOT_UNDOABLE, undo(HttpStatusCode.Conflict, """{"error":{"code":"filing.not_undoable"}}""").undo("r1"))
        assertEquals(UndoResult.NOT_FOUND, undo(HttpStatusCode.NotFound, "{}").undo("r1"))
        assertEquals(UndoResult.UNREACHABLE, NoticesClient(HttpClient(MockEngine { throw java.io.IOException("down") }), "https://brain.example.org", "t").undo("r1"))
    }

    @Test fun aHostileIdCannotAddAPathOrAQuery() = runTest {
        var path: String? = null
        val http = HttpClient(MockEngine { path = it.url.encodedPath; respond("{}", HttpStatusCode.OK, json) })
        NoticesClient(http, "https://brain.example.org", "t").undo("../x?y=1")
        assertEquals("/v1/filing/log/%2E%2E%2Fx%3Fy%3D1/undo", path)
    }
}
