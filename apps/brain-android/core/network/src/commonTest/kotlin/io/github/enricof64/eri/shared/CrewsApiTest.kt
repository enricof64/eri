// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.CrewsApi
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
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class CrewsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        CrewsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun listAndRun() = runTest {
        val a = api(body = """{"crews":[{"id":"cr_1","name":"Coding","slots":[{"id":"w","kind":"coding"}]}]}""")
        assertEquals("Coding", a.list().single().name)
        assertEquals("/v1/crews", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        val b = api(HttpStatusCode.Accepted, """{"job":"0123456789ab","status":"queued"}""")
        assertEquals("0123456789ab", b.run("cr_1", "add a file").job)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertTrue(bodies.last().contains("\"goal\""))
    }

    @Test fun theGateAnswerNamesTheMemberAndTheMoment() = runTest {
        val a = api(body = """{"ok":true}""")
        a.gate("0123456789ab", "reviewer", 1700000000.25, approve = false, comment = "add a test")
        assertEquals("/v1/crews/runs/0123456789ab/gate", seen.single().url.encodedPath)
        val b = bodies.single()
        val o = kotlinx.serialization.json.Json.parseToJsonElement(b) as kotlinx.serialization.json.JsonObject
        assertEquals("reviewer", (o["slot"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertEquals(1700000000.25, (o["since"] as kotlinx.serialization.json.JsonPrimitive).content.toDouble())   // the exact moment, however it is written
        assertEquals("reject", (o["decision"] as kotlinx.serialization.json.JsonPrimitive).content)
        assertTrue(b.contains("add a test"))
    }

    @Test fun messageAndRefusals() = runTest {
        assertEquals("yo", api(body = """{"reply":"yo"}""").message("0123456789ab", "planner", "hi"))
        assertEquals("/v1/crews/runs/0123456789ab/members/planner/message", seen.single().url.encodedPath)
        val off = api(HttpStatusCode.NotFound, """{"error":{"code":"crews.off","message":"crews are not enabled on this server"}}""")
        val e = assertFailsWith<BrainApiException> { off.list() }
        assertEquals(404, e.status); assertEquals("crews.off", e.code)
        val stale = api(HttpStatusCode.Conflict, """{"error":{"code":"crews.gate_stale","message":"x"}}""")
        assertEquals("crews.gate_stale", assertFailsWith<BrainApiException> { stale.gate("0123456789ab", "r", 1.0, true, "") }.code)
    }
}
