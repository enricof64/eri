// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SecretCardsHttp
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.secretcard.SecretSaveRequest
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
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class SecretCardsHttpTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val id = "sc_" + "c".repeat(32)
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private val card = """{"card":{"id":"$id","kind":"connector_setup","connector":"paperless","state":"done","outcome":{"status":"connected","count":412},"fields":[]}}"""

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = card) =
        SecretCardsHttp("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun readsTheCardAndSavesWithTheNonceInTheBody() = runTest {
        val a = api()
        assertEquals("paperless", a.get(id).connector)
        assertEquals("/v1/secret-cards/$id", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        val done = a.save(id, SecretSaveRequest("n".repeat(16), mapOf("token" to "canary-xyz")))
        assertEquals(412, done.outcome?.count)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/secret-cards/$id/save", seen.last().url.encodedPath)
        assertTrue(bodies.last().contains("canary-xyz"))
        assertFalse(seen.last().url.toString().contains("canary"), "a value is never in a URL")
        a.cancel(id, "n".repeat(16))
        assertEquals("/v1/secret-cards/$id/cancel", seen.last().url.encodedPath)
    }

    @Test fun aRefusalKeepsItsCodeAndNeverEchoesTheBody() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Forbidden, """{"error":{"code":"secret_card.not_allowed","message":"canary-echo"}}""")
                .save(id, SecretSaveRequest("n".repeat(16), mapOf("token" to "canary-xyz")))
        }
        assertEquals(403, e.status); assertEquals("secret_card.not_allowed", e.code)
        assertFalse(e.message.contains("canary"), e.message)
    }
}
