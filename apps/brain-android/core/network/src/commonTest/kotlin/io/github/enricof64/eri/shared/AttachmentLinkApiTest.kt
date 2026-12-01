// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.HistoryApi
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
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Opening a sent attachment (SPEC §313.1): the signed link and the new fields of the history row. */
class AttachmentLinkApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        HistoryApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    @Test fun linkIsAPostWithTheSessionTokenOnTheIdPath() = runTest {
        val l = api("""{"url":"/v1/history/attachments/ab12/signed?exp=1&sig=x","expires_at":1.5,"extra":1}""").attachmentLink("ab12")
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/history/attachments/ab12/link", r.url.encodedPath)
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        assertEquals("/v1/history/attachments/ab12/signed?exp=1&sig=x", l.url)
        assertEquals(1.5, l.expiresAt)
    }

    @Test fun aGoneAttachmentIsAnApiErrorNotACrash() = runTest {
        val e = assertFailsWith<BrainApiException> { api("""{"detail":"nf"}""", HttpStatusCode.NotFound).attachmentLink("ab12") }
        assertEquals(404, e.status)
    }

    @Test fun historyRowCarriesTheViewerFieldsAndOldRowsAreNotAvailable() {
        val page = BrainJson.decodeFromString(ConversationPage.serializer(), """{"conversation":{"id":"c"},"messages":[
            {"id":"m","role":"user","attachments":[
              {"id":"a","name":"x.png","mime":"image/png","size":3,"kind":"image","available":true,"thumb":true,"width":10,"height":20},
              {"id":"b","name":"old.pdf"}]}]}""")
        val (a, b) = page.messages.single().attachments
        assertTrue(a.available && a.thumb); assertEquals(10, a.width); assertEquals(20, a.height)
        assertFalse(b.available); assertFalse(b.thumb)
    }
}

class AttachmentBytesApiTest {
    @Test fun bytesAreAGetWithBearerAndTheVariant() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = HistoryApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(byteArrayOf(1, 2, 3)) }))
        assertEquals(listOf<Byte>(1, 2, 3), api.attachmentBytes("ab12", thumb = true).toList())
        api.attachmentBytes("ab12", thumb = false)
        assertEquals("/v1/history/attachments/ab12", seen[0].url.encodedPath)
        assertEquals("thumb", seen[0].url.parameters["variant"]); assertEquals("original", seen[1].url.parameters["variant"])
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
        assertEquals(HttpMethod.Get, seen[0].method)
    }
}
