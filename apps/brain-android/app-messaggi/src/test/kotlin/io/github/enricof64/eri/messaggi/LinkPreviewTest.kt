// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.messaggi.domain.firstPreviewUrl
import io.github.enricof64.eri.messaggi.domain.linkPreviewAllowed
import io.github.enricof64.eri.messaggi.domain.parseLinkPreview
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject

class LinkPreviewTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    @Test fun firstUrlStripsTrailingPunctuationAndIgnoresPlainText() {
        assertEquals("https://example.org/a?b=1", firstPreviewUrl("guarda https://example.org/a?b=1, bello"))
        assertEquals("http://example.org", firstPreviewUrl("(http://example.org)."))
        assertNull(firstPreviewUrl("nessun link qui"))
        assertNull(firstPreviewUrl("http://localhost/x"))
    }

    @Test fun parseNeedsSomethingToShowAndOnlyAcceptsMxcImages() {
        val full = Json.parseToJsonElement("""{"og:title":" Titolo ","og:description":"Desc","og:image":"mxc://s/i","og:site_name":"Sito","matrix:image:size":123}""").jsonObject
        val p = parseLinkPreview("https://x.org", full)!!
        assertEquals("Titolo", p.title)
        assertEquals("mxc://s/i", p.imageMxc)
        assertEquals("Sito", p.siteName)
        assertNull(parseLinkPreview("https://x.org", Json.parseToJsonElement("{}").jsonObject))
        val remote = Json.parseToJsonElement("""{"og:title":"T","og:image":"https://cdn.example/i.png"}""").jsonObject
        assertNull(parseLinkPreview("https://x.org", remote)!!.imageMxc)
    }

    @Test fun neverForEncryptedChatsPhoneOnlySmsOrWhenSwitchedOff() {
        assertTrue(linkPreviewAllowed(settingEnabled = true, roomEncrypted = false, phoneOnlyRoom = false))
        assertFalse(linkPreviewAllowed(settingEnabled = false, roomEncrypted = false, phoneOnlyRoom = false))
        assertFalse(linkPreviewAllowed(settingEnabled = true, roomEncrypted = true, phoneOnlyRoom = false))
        assertFalse(linkPreviewAllowed(settingEnabled = true, roomEncrypted = false, phoneOnlyRoom = true))
    }

    @Test fun apiAsksTheAuthenticatedMediaRouteFirstThenTheOldOne() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = MatrixApi(brainHttpClient(MockEngine { req ->
            seen += req
            if (req.url.encodedPath.startsWith("/_matrix/client/v1/")) respond("""{"errcode":"M_UNRECOGNIZED"}""", HttpStatusCode.NotFound, json)
            else respond("""{"og:title":"T"}""", headers = json)
        }))
        val out = api.previewUrl("https://matrix.example", "tok", "https://example.org/a b")
        assertEquals("T", out["og:title"].toString().trim('"'))
        assertEquals(listOf("/_matrix/client/v1/media/preview_url", "/_matrix/media/v3/preview_url"), seen.map { it.url.encodedPath })
        assertEquals("https://example.org/a b", seen.first().url.parameters["url"])
        assertEquals("Bearer tok", seen.first().headers[HttpHeaders.Authorization])
    }

    @Test fun serverWithPreviewsOffIsA404() = runTest {
        val api = MatrixApi(brainHttpClient(MockEngine { respond("""{"errcode":"M_UNRECOGNIZED"}""", HttpStatusCode.NotFound, json) }))
        assertEquals(404, assertFailsWith<MatrixApiException> { api.previewUrl("https://matrix.example", "t", "https://x.org") }.status)
    }

    @Test fun aRefusedAddressKeepsItsOwnStatus() = runTest {
        val api = MatrixApi(brainHttpClient(MockEngine { respond("""{"errcode":"M_UNKNOWN"}""", HttpStatusCode.Forbidden, json) }))
        assertEquals(403, assertFailsWith<MatrixApiException> { api.previewUrl("https://matrix.example", "t", "http://10.0.0.1/") }.status)
    }
}
