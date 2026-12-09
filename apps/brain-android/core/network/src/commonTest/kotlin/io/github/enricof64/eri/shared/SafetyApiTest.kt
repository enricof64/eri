// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SafetyApi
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

class SafetyApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        SafetyApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun readsTheViewAndChangesOneField() = runTest {
        val a = api(body = """{"settings":{"relaxed":false}}""")
        assertEquals(false, a.get().settings.relaxed)
        assertEquals("/v1/app/settings/safety", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        a.set("known_hosts_extra", listOf("docs.example.org"))
        assertEquals(HttpMethod.Put, seen.last().method)
        assertTrue(bodies.last().contains("\"known_hosts_extra\":[\"docs.example.org\"]"))
        a.set("relaxed", true)
        assertTrue(bodies.last().contains("\"relaxed\":true"))
    }

    @Test fun aRefusalKeepsItsCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Forbidden, """{"error":{"code":"safety.not_allowed","message":"x"}}""").set("relaxed", false)
        }
        assertEquals(403, e.status); assertEquals("safety.not_allowed", e.code)
    }
}
