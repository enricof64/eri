// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.PeopleApi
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
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.put
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

class PeopleApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        PeopleApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun readsWithTheBearerAndKeepsTheJsonAsItCame() = runTest {
        val r = api(body = """{"person_id":7,"x":{"y":1}}""").get("/v1/app/people/7/card")
        assertEquals("/v1/app/people/7/card", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        assertEquals("7", r.jsonObject["person_id"]!!.jsonPrimitive.content)
    }

    @Test fun writesCarryTheVerbAndTheBody() = runTest {
        val a = api()
        a.send("PUT", "/v1/app/people/7/summary", buildJsonObject { put("text", "A friend.") })
        assertEquals(HttpMethod.Put, seen.last().method)
        assertEquals("""{"text":"A friend."}""", bodies.last())
        a.send("DELETE", "/v1/app/people/relations/3")
        assertEquals(HttpMethod.Delete, seen.last().method)
        a.send("POST", "/v1/app/people/merge", JsonObject(mapOf("confirm" to JsonPrimitive(false))))
        assertEquals(HttpMethod.Post, seen.last().method)
    }

    @Test fun anEmptyAnswerIsNotAnError() = runTest {
        assertEquals("null", api(body = "").get("/v1/app/people/7/self").toString())
    }

    @Test fun aRefusalCarriesTheServersCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.NotFound, """{"error":{"code":"people_page.unavailable","message":"this part is not available"}}""").get("/v1/app/people/7/tree")
        }
        assertEquals(404, e.status)
        assertEquals("people_page.unavailable", e.code)
    }

    @Test fun anUnknownVerbIsRefusedBeforeItLeaves() = runTest {
        assertFailsWith<IllegalArgumentException> { api().send("TRACE", "/v1/app/people/7/card") }
        assertEquals(0, seen.size)
    }
}
