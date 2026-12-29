// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals

/** Tags of the document info card (invented data). */
class DocTagsTest {
    @Test fun parseTrimsLowercasesAndDropsEmptyAndRepeated() {
        assertEquals(listOf("tax", "luna", "nova"), DocTags.parse(" Tax, luna ,, TAX;Nova\n"))
        assertEquals(emptyList(), DocTags.parse("  , ;"))
        assertEquals(DocTags.MAX, DocTags.parse((1..40).joinToString(",") { "t$it" }).size)
    }

    @Test fun setDocTagsPatchesTheDocRouteWithTheTagsOnly() = runTest {
        var method: HttpMethod? = null; var url = ""; var sent = ""
        val engine = MockEngine { req ->
            method = req.method; url = req.url.toString(); sent = req.body.toString()
            respond("""{"id":"u1","name":"a.pdf","doc":{"tags":["tax"]}}""", HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json"))
        }
        val it = NativeBackend("https://files.example.test", { "tok" }, HttpClient(engine)).setDocTags("nova", "u1", listOf("tax"))
        assertEquals(HttpMethod.Patch, method)
        assertEquals("https://files.example.test/v1/files/nova/docs/u1", url)
        assertEquals(listOf("tax"), it.doc?.tags)
    }
}
