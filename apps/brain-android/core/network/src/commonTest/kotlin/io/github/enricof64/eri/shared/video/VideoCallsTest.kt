// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.video

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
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
import kotlin.test.assertFalse
import kotlin.test.assertTrue
import kotlin.test.assertFailsWith

/** The video-call client against a fake backend: invented ids and example.org links only. */
class VideoCallsTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val guest = "https://calls.example.org/j/abc#key=XYZ"
    private val ok = """{"call_id":"c1","host_url":"https://calls.example.org/h/abc#key=XYZ","guest_url":"$guest","expires_at":1767000000,"features":{"e2ee_optional":false}}"""

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = ok) =
        VideoCallsApi("https://assist.example", "tok", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    @Test fun createSendsContractBodyAndComposesInviteWithGuestLink() = runTest {
        val prefs = VideoCallPrefs(InMemoryKeyValueStorage())
        val call = api().create(prefs.request(VideoCapability(enabled = true), title = " Chat ", contactRef = "c-7"))
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/calls/video", r.url.encodedPath)
        val body = Json.parseToJsonElement(r.body.toByteArray().decodeToString()).toString()
        assertTrue("\"e2ee\":true" in body && "\"recording\":\"off\"" in body && "\"ttl_s\":86400" in body && "\"title\":\"Chat\"" in body && "\"contact_ref\":\"c-7\"" in body, body)
        val text = VideoInviteText.compose("it", call.guestUrl!!)
        assertTrue(text.endsWith(guest))
        assertTrue(text.startsWith("Ti invito"))
        assertEquals(1767000000L, call.expiresAtEpochS)
    }

    @Test fun inviteTextIsLocalised() {
        assertTrue(VideoInviteText.compose("en", guest).startsWith("I'm inviting"))
        assertTrue(VideoInviteText.compose("fr-FR", guest).startsWith("Je t'invite"))
        assertTrue(VideoInviteText.compose("de", guest).startsWith("I'm inviting"))
    }

    @Test fun e2eeStaysOnUnlessServerAllowsAndPersonChose() {
        val p = VideoCallPrefs(InMemoryKeyValueStorage()); p.e2eeOff = true
        assertTrue(p.request(VideoCapability(enabled = true, e2eeOffAllowed = false)).e2ee)
        assertFalse(p.request(VideoCapability(enabled = true, e2eeOffAllowed = true)).e2ee)
        val fresh = VideoCallPrefs(InMemoryKeyValueStorage())
        assertEquals("off", fresh.request(VideoCapability(true)).recording)
        assertEquals(VideoTtl.DAY, fresh.ttl)
        fresh.ttl = VideoTtl.WEEK
        assertEquals(604_800L, fresh.request(VideoCapability(true)).ttlS)
    }

    @Test fun errorsMapToKinds() = runTest {
        suspend fun kind(s: HttpStatusCode) = VideoErrors.kind(assertFailsWith<BrainApiException> { api(s, """{"error":{"code":"x","message":"m"}}""").create(VideoCallRequest()) })
        assertEquals(VideoErrorKind.DISABLED, kind(HttpStatusCode.NotFound))
        assertEquals(VideoErrorKind.DISABLED, kind(HttpStatusCode.Forbidden))
        assertEquals(VideoErrorKind.EXPIRED, kind(HttpStatusCode.Gone))
        assertEquals(VideoErrorKind.UNAUTHORIZED, kind(HttpStatusCode.Unauthorized))
        assertEquals(VideoErrorKind.INVALID, kind(HttpStatusCode.UnprocessableEntity))
        assertEquals(VideoErrorKind.SERVER, kind(HttpStatusCode.InternalServerError))
        val offline = VideoCallsApi("https://assist.example", "t", brainHttpClient(MockEngine { throw RuntimeException("https://x/j?token=SECRET") }))
        val e = assertFailsWith<BrainApiException> { offline.create(VideoCallRequest()) }
        assertEquals(VideoErrorKind.OFFLINE, VideoErrors.kind(e))
        assertFalse("SECRET" in e.message)
    }

    @Test fun getEndRotateUseContractPaths() = runTest {
        val a = api()
        a.get("c1"); a.end("c1"); val rot = a.rotate("c1")
        assertEquals(listOf("GET /v1/calls/video/c1", "DELETE /v1/calls/video/c1", "POST /v1/calls/video/c1/rotate"), seen.map { "${it.method.value} ${it.url.encodedPath}" })
        assertFalse("XYZ" in rot.toString())   // links never reach a log line
    }

    @Test fun flagIsHiddenUnlessTrue() = runTest {
        fun cap(vararg docs: String) = VideoCapability.parse(*docs.map { Json.parseToJsonElement(it) }.toTypedArray())
        assertFalse(cap("{}").enabled)
        assertFalse(cap("""{"video_calls":false}""").enabled)
        assertFalse(cap("""{"video_calls":"true"}""").enabled)   // a string is not a switch
        assertTrue(cap("""{"modules":{"video_calls":true}}""").enabled)
        assertTrue(cap("""{"features":["files","video_calls"]}""").enabled)
        assertTrue(cap("""{"features":{"video_calls":true}}""").enabled)
        assertTrue(cap("""{"modules":{}}""", """{"video_calls":true}""").enabled)
        assertTrue(cap("""{"video_calls":true,"video_calls_e2ee_off":true}""").e2eeOffAllowed)
        assertFalse(cap("""{"video_calls":false,"video_calls_e2ee_off":true}""").e2eeOffAllowed)
        val boom = brainHttpClient(MockEngine { respond("nope", HttpStatusCode.InternalServerError) })
        assertEquals(VideoCapability.OFF, VideoCallsApi.capability("https://assist.example", "t", boom))
        val offline = brainHttpClient(MockEngine { throw RuntimeException("down") })
        assertEquals(VideoCapability.OFF, VideoCallsApi.capability("https://assist.example", "t", offline))
        val on = brainHttpClient(MockEngine { req -> respond(if (req.url.encodedPath == "/v1/capabilities") """{"modules":{"video_calls":true}}""" else "{}", headers = json) })
        assertTrue(VideoCallsApi.capability("https://assist.example", "t", on).enabled)
    }
}
