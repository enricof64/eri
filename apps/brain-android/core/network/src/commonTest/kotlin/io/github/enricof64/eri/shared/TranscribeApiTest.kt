// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.LiveSttCodec
import io.github.enricof64.eri.shared.net.LiveSttEvent
import io.github.enricof64.eri.shared.net.liveTranscribeUrl
import io.github.enricof64.eri.shared.net.TranscribeApi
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

class TranscribeApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        TranscribeApi("https://assist.example/", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun postsAWavWithTheToken() = runTest {
        val t = api(body = """{"text":"compra il pane"}""").transcribe(byteArrayOf(82, 73, 70, 70), "it")
        assertEquals("compra il pane", t)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/app/transcribe", r.url.encodedPath)
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        val body = bodies.single()
        assertTrue(body.contains("dictation.wav"))
        assertTrue(body.contains("audio/wav"))
        assertTrue(body.contains("name=lang") || body.contains("name=\"lang\""))
    }

    @Test fun noLanguageMeansNoField() = runTest {
        api(body = """{"text":"x"}""").transcribe(byteArrayOf(1), null)
        assertTrue(!bodies.single().contains("name=lang") && !bodies.single().contains("name=\"lang\""))
    }

    @Test fun errorsKeepCodeAndStatus() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.UnprocessableEntity, """{"error":{"code":"audio.empty","message":"empty audio"}}""").transcribe(byteArrayOf(), null)
        }
        assertEquals("audio.empty", e.code)
        assertEquals(422, e.status)
    }

    @Test fun unreachableIsNetwork() = runTest {
        val a = TranscribeApi("https://assist.example", "t", brainHttpClient(MockEngine { error("offline") }))
        assertTrue(assertFailsWith<BrainApiException> { a.transcribe(byteArrayOf(1), null) }.isNetwork)
    }

    @Test fun liveSocketUrlAndMessages() {
        assertEquals("wss://assist.example/v1/app/transcribe/ws", liveTranscribeUrl("https://assist.example/"))
        assertEquals("ws://192.0.2.1:8780/v1/app/transcribe/ws", liveTranscribeUrl("http://192.0.2.1:8780"))
        assertEquals("""{"type":"hello","lang":"it"}""", LiveSttCodec.hello("it"))
        assertEquals("""{"type":"hello"}""", LiveSttCodec.hello(null))
        assertEquals(LiveSttEvent.Ready(true), LiveSttCodec.decode("""{"type":"ready","partials":true}"""))
        assertEquals(LiveSttEvent.Partial("scrivi a"), LiveSttCodec.decode("""{"type":"partial","text":"scrivi a"}"""))
        assertEquals(LiveSttEvent.Final("Scrivi a Bianca"), LiveSttCodec.decode("""{"type":"final","text":"Scrivi a Bianca"}"""))
        assertEquals(LiveSttEvent.Error("audio.empty", "empty audio"),
            LiveSttCodec.decode("""{"type":"error","code":"audio.empty","message":"empty audio"}"""))
        assertEquals(null, LiveSttCodec.decode("""{"type":"something_new"}"""))
        assertEquals(null, LiveSttCodec.decode("not json"))
    }
}
