// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.EarconsApi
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
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class EarconsApiTest {
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: ByteArray, etag: String? = "\"e1\"",
                    type: String = "application/json") =
        EarconsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            val h = if (etag != null) headersOf(HttpHeaders.ContentType to listOf(type), HttpHeaders.ETag to listOf(etag))
            else headersOf(HttpHeaders.ContentType, type)
            respond(body, status, h)
        }))

    private val view = """{"available":true,"enabled":false,"extra":1,"pack":{"name":"Cues","version":"v1",
        "events":{"greet":[{"file":"hi.mp3","size":3,"sha256":"ab","when":["morning"]}],"done":[{"file":"ok.mp3"},{"file":"../up.mp3"}]}}}"""

    @Test fun viewIsReadTolerantlyAndCarriesTheEtag() = runTest {
        val r = api(body = view.encodeToByteArray()).view()
        assertEquals("/v1/app/earcons", seen[0].url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
        assertNull(seen[0].headers[HttpHeaders.IfNoneMatch])
        val v = r.value!!
        assertTrue(v.available)
        assertEquals(listOf("hi.mp3", "ok.mp3"), v.pack!!.files.map { it.file })
        // optional time-of-day tag (SPEC §41.1); absent = any time
        assertEquals(listOf("morning"), v.pack!!.filesFor("greet").single().dayParts)
        assertEquals(emptyList(), v.pack!!.filesFor("done").single().dayParts)
        assertEquals("\"e1\"", r.etag)
    }

    @Test fun notModifiedKeepsTheCache() = runTest {
        val r = api(HttpStatusCode.NotModified, ByteArray(0)).view(etag = "\"e1\"")
        assertEquals("\"e1\"", seen[0].headers[HttpHeaders.IfNoneMatch])
        assertNull(r.value)
        assertEquals("\"e1\"", r.etag)
    }

    @Test fun setEnabledSendsOnlyTheFlag() = runTest {
        api(body = view.encodeToByteArray()).setEnabled(true)
        assertEquals(HttpMethod.Put, seen[0].method)
        assertEquals("/v1/app/earcons/prefs", seen[0].url.encodedPath)
        assertEquals("""{"enabled":true}""", bodies[0])
    }

    @Test fun fileDownloadAndErrors() = runTest {
        val bytes = byteArrayOf(1, 2, 3)
        val f = api(body = bytes, type = "audio/mpeg").file("hi.mp3")
        assertEquals("/v1/app/earcons/files/hi.mp3", seen[0].url.encodedPath)
        assertContentEquals(bytes, f.value)
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.NotFound, """{"error":{"code":"earcons.not_found","message":"no"}}""".encodeToByteArray())
                .file("x.mp3")
        }
        assertEquals("earcons.not_found", e.code)
        assertEquals(404, e.status)
    }
}
