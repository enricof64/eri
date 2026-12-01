// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.SharedRoles
import io.github.enricof64.eri.shared.history.messageAuthor
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SharedFoldersApi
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
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SharedFoldersApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        SharedFoldersApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun sharesAreReadWithTheCallersRole() = runTest {
        val s = api(body = """{"owner":{"user_id":"alice","name":"Alice"},"role":"writer",
            "members":[{"user_id":"bob","name":"Bob","role":"writer","status":"active"},
                       {"user_id":"carol","role":"viewer","status":"invited"}],"limits":{"max_members":3}}""")
            .shares("p1")
        assertEquals("/v1/history/projects/p1/shares", seen.single().url.encodedPath)
        assertTrue(s.canWrite && !s.isOwner)
        assertEquals(listOf("Bob"), s.activeNames)
        assertFalse(s.hasRoom())            // owner + bob + the pending one = 3 of 3
    }

    @Test fun inviteSendsUserAndRole() = runTest {
        api(HttpStatusCode.Created, """{"user_id":"bob","role":"viewer","status":"invited"}""")
            .invite("p1", "bob", SharedRoles.VIEWER)
        assertEquals(HttpMethod.Post, seen.single().method)
        val b = Json.parseToJsonElement(bodies.single()).toString()
        assertTrue(b.contains("\"user_id\":\"bob\"") && b.contains("\"role\":\"viewer\""))
    }

    @Test fun answerAndRemoveUseTheirRoutes() = runTest {
        val a = api(body = """{"user_id":"bob","status":"active"}""")
        a.accept("p 1"); a.decline("p1"); a.setRole("p1", "bob", "viewer"); a.remove("p1", "bob")
        assertEquals(listOf("/v1/history/shared-invitations/p%201/accept", "/v1/history/shared-invitations/p1/decline",
            "/v1/history/projects/p1/shares/bob", "/v1/history/projects/p1/shares/bob"), seen.map { it.url.encodedPath })
        assertEquals(listOf(HttpMethod.Post, HttpMethod.Post, HttpMethod.Patch, HttpMethod.Delete), seen.map { it.method })
    }

    @Test fun serverErrorsKeepTheirCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.UnprocessableEntity,
                """{"error":{"code":"shared.no_common_scope","message":"no group"}}""").invite("p1", "dave", "writer")
        }
        assertEquals("shared.no_common_scope", e.code)
    }

    @Test fun authorComesFromTheSender() {
        assertEquals("Bob", messageAuthor(Json.parseToJsonElement("""{"id":"bob","name":"Bob"}""")))
        assertEquals("bob", messageAuthor(Json.parseToJsonElement("""{"id":"bob"}""")))
        assertNull(messageAuthor(null))
    }
}
