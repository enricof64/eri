// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.NotesApi
import io.github.enricof64.eri.shared.net.NotesConflictException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.notes.NoteEriRequest
import io.github.enricof64.eri.shared.notes.NoteWrite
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NotesApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        NotesApi("https://assist.example/", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun incrementalListSendsPruneAndEtag() = runTest {
        val l = api(body = """{"notes":[{"id":1,"etag":"e1","title":"A","content":"A","category":"Work","favorite":true,"modified":10},
            {"id":2}],"last_modified":99,"etag":"\"L\""}""").list(pruneBefore = 50, ifNoneMatch = "\"L0\"")
        val r = seen.single()
        assertEquals("/v1/notes", r.url.encodedPath)
        assertEquals("50", r.url.parameters["prune_before"])
        assertEquals("\"L0\"", r.headers[HttpHeaders.IfNoneMatch])
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        assertEquals(99L, l!!.lastModified)
        assertEquals(listOf(false, true), l.notes.map { it.pruned })
        assertEquals("Work", l.notes[0].category)
    }

    @Test fun firstListHasNoPrune() = runTest {
        api(body = """{"notes":[]}""").list()
        assertTrue(seen.single().url.parameters.isEmpty())
        assertNull(seen.single().headers[HttpHeaders.IfNoneMatch])
    }

    @Test fun notModifiedIsNull() = runTest {
        assertNull(api(status = HttpStatusCode.NotModified, body = "").list(10, "\"x\""))
    }

    @Test fun updateSendsQuotedIfMatchAndBody() = runTest {
        val a = api(body = """{"id":7,"etag":"e2","title":"T","content":"new"}""")
        val n = a.update(7, NoteWrite(content = "new", title = "T", modified = 5), ifMatch = "e1")
        val r = seen.single()
        assertEquals(HttpMethod.Put, r.method)
        assertEquals("/v1/notes/7", r.url.encodedPath)
        assertEquals("\"e1\"", r.headers[HttpHeaders.IfMatch])
        assertTrue(bodies.single().contains("\"content\":\"new\""))
        assertTrue(!bodies.single().contains("category"), "absent fields do not travel as null")
        assertEquals("e2", n.etag)
    }

    @Test fun conflictCarriesTheServerVersion() = runTest {
        val e = assertFailsWith<NotesConflictException> {
            api(HttpStatusCode.PreconditionFailed, """{"error":{"code":"notes.conflict","message":"x"},
                "note":{"id":7,"etag":"e9","title":"T","content":"theirs"}}""").update(7, NoteWrite("mine"), "e1")
        }
        assertEquals("theirs", e.current?.content)
        assertEquals(412, e.status)
    }

    @Test fun errorsKeepCodeAndStatus() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.ServiceUnavailable, """{"error":{"code":"notes.not_configured","message":"no"}}""").list()
        }
        assertEquals("notes.not_configured", e.code)
        assertEquals(503, e.status)
        val nf = assertFailsWith<BrainApiException> { api(HttpStatusCode.NotFound, """{"error":{"code":"notes.not_found"}}""").delete(3) }
        assertEquals(404, nf.status)
    }

    @Test fun networkFailureIsNetwork() = runTest {
        val a = NotesApi("https://assist.example", "t", brainHttpClient(MockEngine { error("offline") }))
        assertTrue(assertFailsWith<BrainApiException> { a.status() }.isNetwork)
    }

    @Test fun transcribeIsMultipart() = runTest {
        val t = api(body = """{"text":"buy coffee"}""").transcribe(byteArrayOf(1, 2), "audio/mp4", "it")
        assertEquals("buy coffee", t)
        assertEquals("/v1/notes/transcribe", seen.single().url.encodedPath)
        assertTrue(bodies.single().contains("name=lang") || bodies.single().contains("name=\"lang\""))
    }

    @Test fun eriPostsTheNoteAndReadsTasks() = runTest {
        val a = api(body = """{"tasks":["Call Marco","Book the train"]}""")
        val out = a.eri(NoteEriRequest(action = "tasks", title = "Trip", content = "- [ ] call", lang = "it"))
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/notes/eri", r.url.encodedPath)
        assertTrue(bodies.single().contains("\"action\":\"tasks\"") && bodies.single().contains("\"lang\":\"it\""))
        assertEquals(listOf("Call Marco", "Book the train"), out.tasks)
        assertEquals("", out.text)
    }

    @Test fun addImageIsMultipartAndImageReadsBytes() = runTest {
        val img = api(body = """{"path":".attachments.7/a.png","markdown":"![](.attachments.7/a.png)"}""")
            .addImage(7, byteArrayOf(1, 2, 3), "image/png", "photo.png")
        assertEquals("/v1/notes/7/attachments", seen.last().url.encodedPath)
        assertTrue((bodies.last().contains("name=file") || bodies.last().contains("name=\"file\"")) && bodies.last().contains("image/png"))
        assertEquals("![](.attachments.7/a.png)", img.markdown)
        val bytes = api(body = "PNG").image(7, ".attachments.7/a.png")
        assertEquals("/v1/notes/7/attachment", seen.last().url.encodedPath)
        assertEquals(".attachments.7/a.png", seen.last().url.parameters["path"])
        assertEquals("PNG", bytes.decodeToString())
    }

    @Test fun eriErrorsAreApiExceptions() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.BadGateway, """{"error":{"code":"llm.error","message":"down"}}""").eri(NoteEriRequest("brief", content = "x"))
        }
        assertEquals("llm.error", e.code)
    }

    @Test fun drawingIsPngPlusInkAndReadsBack() = runTest {
        val d = api(body = """{"path":".attachments.7/drawing-0123456789abcdef.png","ink_path":".attachments.7/drawing-0123456789abcdef.ink.json",
            "markdown":"![drawing](.attachments.7/drawing-0123456789abcdef.png)"}""")
            .saveDrawing(7, byteArrayOf(1, 2), """{"format":"eri-ink"}""")
        assertEquals("/v1/notes/7/drawings", seen.last().url.encodedPath)
        val body = bodies.last()
        assertTrue(body.contains("name=png") || body.contains("name=\"png\""))
        assertTrue(body.contains("image/png") && body.contains("application/json") && body.contains("eri-ink"))
        assertEquals(".attachments.7/drawing-0123456789abcdef.ink.json", d.inkPath)
        assertEquals("![drawing](.attachments.7/drawing-0123456789abcdef.png)", d.markdown)
        val ink = api(body = """{"format":"eri-ink","version":1,"strokes":[]}""").drawing(7, d.path)
        assertEquals("/v1/notes/7/drawing", seen.last().url.encodedPath)
        assertEquals(d.path, seen.last().url.parameters["path"])
        assertTrue(ink.contains("eri-ink"))
    }

    @Test fun trashIsNextcloudsTrashBin() = runTest {
        val t = api(body = """{"available":true,"retention_days":30,"items":[{"id":"Spesa.md.d1700000000","title":"Spesa","category":"Casa","deleted_at":1700000000,"purge_after":1702592000,"size":4}]}""").trash()
        assertEquals("/v1/notes/trash", seen.last().url.encodedPath)
        assertEquals("Spesa", t.items.single().title)
        assertEquals("Casa", t.items.single().category)
        api().restoreFromTrash("Spesa.md.d1700000000")
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("/v1/notes/trash/Spesa.md.d1700000000/restore", seen.last().url.encodedPath)
        api().purgeFromTrash("A b.md.d1")
        assertEquals(HttpMethod.Delete, seen.last().method)
        assertEquals("/v1/notes/trash/A%20b.md.d1", seen.last().url.encodedPath)
        api().emptyTrash()
        assertEquals("/v1/notes/trash", seen.last().url.encodedPath)
        val off = api(body = """{"available":false,"retention_days":30,"items":[]}""").trash()
        assertTrue(!off.available && off.items.isEmpty())
    }
}
