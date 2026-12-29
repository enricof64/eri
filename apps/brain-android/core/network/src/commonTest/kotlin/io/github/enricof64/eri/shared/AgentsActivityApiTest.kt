// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.AgentsActivityApi
import io.github.enricof64.eri.shared.net.BrainApiException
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
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull

class AgentsActivityApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        AgentsActivityApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond(body, status, json)
        }))

    @Test fun readsTheListOfTheCaller() = runTest {
        val a = api(body = """{"rows":[{"kind":"code","id":"s1","name":"Fix login","state":"waiting","open":{"route":"/v1/code/sessions/s1"}}],"degraded":["mail"]}""").get()
        assertNotNull(a)
        assertEquals("waiting", a.rows.single().state)
        assertEquals(listOf("mail"), a.degraded)
        assertEquals("/v1/agents/activity", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
    }

    @Test fun offOrRefusedIsNullNotAnError() = runTest {
        assertNull(api(HttpStatusCode.NotFound, """{"error":{"code":"agents.activity_off","message":"off"}}""").get())
        assertNull(api(HttpStatusCode.Forbidden, "{}").get())
    }

    @Test fun otherFailuresThrow() = runTest {
        assertFailsWith<BrainApiException> { api(HttpStatusCode.InternalServerError, "boom").get() }
        assertFailsWith<BrainApiException> { api(body = "not json").get() }
    }
}
