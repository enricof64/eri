// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.NeedsYouApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NeedsYouApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        NeedsYouApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond(body, status, json)
        }))

    @Test fun readsTheCardOfTheCaller() = runTest {
        val card = api(body = """{"generated_at":1763560000,"count":3,"degraded":["connectors"],"items":[
            {"id":"ap:ap_9","kind":"approval","title":"Delete the event","since":1763559000,
             "action":{"type":"open","target":"approvals","id":"ap_9"},"severity":"normal"},
            {"id":"cn:srv_2","kind":"connector","title":"Reconnect it","since":1,"action":{"target":"connector","id":"srv_2"},
             "severity":"warning","future_field":true}]}""").get(lang = "it")
        assertNotNull(card)
        assertEquals(3, card.count)                         // the true number, not the rows
        assertEquals(2, card.items.size)
        assertEquals(listOf("connectors"), card.degraded)
        assertEquals("approvals", card.items[0].action.target)
        assertEquals("ap_9", card.items[0].action.id)
        assertEquals("warning", card.items[1].severity)
        val r = seen.single()
        assertEquals(HttpMethod.Get, r.method)
        assertEquals("/v1/app/needs-you", r.url.encodedPath)
        assertEquals("it", r.url.parameters["lang"])
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
    }

    @Test fun theLanguageIsNormalisedAndAnUnsupportedOneIsLeftOut() = runTest {
        val empty = """{"count":0,"items":[]}"""
        api(body = empty).get(lang = "IT-it")
        assertEquals("it", seen.last().url.parameters["lang"])
        api(body = empty).get(lang = "de")                 // the server answers 422 to anything but en|it|fr
        assertNull(seen.last().url.parameters["lang"])
    }

    @Test fun anEmptyCardIsZero() = runTest {
        val card = api(body = """{"generated_at":1,"count":0,"degraded":[],"items":[],"card":null}""").get()
        assertNotNull(card)
        assertEquals(0, card.count)
        assertTrue(card.items.isEmpty())
        assertNull(seen.single().url.parameters["lang"])
    }

    @Test fun anOldOrSwitchedOffServerIsNullNotAnError() = runTest {
        assertNull(api(HttpStatusCode.NotFound, """{"error":{"code":"needs_you.disabled","message":"off"}}""").get())
        assertNull(api(HttpStatusCode.NotFound, "<html>nginx</html>").get())
        assertNull(api(HttpStatusCode.Forbidden, """{"error":{"code":"needs_you.person_only","message":"x"}}""").get())
    }

    @Test fun otherFailuresAreErrorsNeverNothingWaiting() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.InternalServerError, """{"error":{"code":"boom","message":"it broke"}}""").get()
        }
        assertEquals(500, e.status); assertEquals("boom", e.code)
        assertFailsWith<BrainApiException> { api(HttpStatusCode.Unauthorized, "").get() }
        assertFailsWith<BrainApiException> { api(body = "not json at all").get() }
    }
}
