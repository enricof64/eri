// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runCurrent
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Hidden recipients and files from the device in the composer, over the fake server and over a stub of the real routes (invented data only). */
class ComposeFilesTest {
    private var now = 1_798_000_000_000L
    private val backend = FakeMailBackend({ now })

    private fun TestScope.composer() = ComposeController(backend, this, { now }, autosaveMs = 0)
    private fun file(name: String, size: Int = 100, fail: MailError? = null) = OutgoingFile(name, size.toLong()) { if (fail != null) throw fail else ByteArray(size) { 7 } }

    private suspend fun TestScope.started(mode: ComposeMode = ComposeMode.NEW, id: String? = null): ComposeController {
        val c = composer(); c.start("home", mode, id); advanceUntilIdle(); return c
    }

    // ── Bcc ─────────────────────────────────────────────────────────────────────

    @Test fun bccIsAFieldOfItsOwnAndGoesToTheServerWithTheCard() = runTest {
        val c = started()
        assertTrue(c.addTo("bob@example.org")); assertTrue(c.addBcc("Hidden Person <hidden@example.org>")); assertTrue(c.addBcc("hidden@example.org"))
        assertFalse(c.addBcc("not an address"))
        assertEquals(listOf("hidden@example.org"), c.state.value!!.bcc, "no duplicates, nothing but an address")
        assertTrue(c.state.value!!.cc.isEmpty() && c.state.value!!.to == listOf("bob@example.org"))
        c.send(); runCurrent()
        assertEquals(listOf("hidden@example.org"), backend.sent.single().bcc)
        c.undoSend(); runCurrent()
        assertEquals(listOf("hidden@example.org"), c.state.value!!.bcc, "undo brings the hidden recipients back")
        c.removeBcc("hidden@example.org")
        assertTrue(c.state.value!!.bcc.isEmpty())
    }

    // ── files ───────────────────────────────────────────────────────────────────

    @Test fun filesGoUpOneByOneAndTheListComesFromTheServer() = runTest {
        val c = started(); c.addTo("bob@example.org")
        c.attach(listOf(file("a.pdf", 300), file("b.png", 50))); advanceUntilIdle()
        val s = c.state.value!!
        assertEquals(listOf("a.pdf", "b.png"), s.files.map { it.name }); assertEquals(350, s.attachments!!.total)
        assertTrue(s.uploading.isEmpty() && s.attachError == null && s.dirty)
        c.detach(0); advanceUntilIdle()
        assertEquals(listOf("b.png"), c.state.value!!.files.map { it.name })
        assertEquals(0, c.state.value!!.files.first().i, "the indexes close up: the next tap uses the new ones")
    }

    @Test fun sendWaitsForTheUploadsAndSendsWhenTheyAreDone() = runTest {
        val c = started(); c.addTo("bob@example.org")
        c.attach(listOf(file("a.pdf")))
        assertEquals(listOf("a.pdf"), c.state.value!!.uploading)
        c.send(); runCurrent()
        assertTrue(backend.sent.isEmpty(), "nothing leaves while a file is still going up")
        advanceUntilIdle()
        c.send(); runCurrent()
        assertEquals(1, backend.sent.size)
    }

    @Test fun aRefusedFileIsNamedAndTheOthersStillGo() = runTest {
        val c = started()
        c.attach(listOf(file("virus.exe"), file("ok.txt"))); advanceUntilIdle()
        val s = c.state.value!!
        assertEquals(listOf("ok.txt"), s.files.map { it.name }); assertEquals("mail.attach_blocked", s.attachError!!.code)
        assertTrue(s.uploading.isEmpty())
    }

    @Test fun theCapsAreCheckedOnThePhoneFromTheSizesBeforeAnythingIsRead() = runTest {
        backend.attachLimits = CardLimits(files = 2, totalBytes = 1000)
        val c = started()
        c.attach(listOf(file("1.txt"))); advanceUntilIdle()                      // the first answer tells the phone the caps
        var read = false
        c.attach(listOf(OutgoingFile("huge.bin", 5000) { read = true; ByteArray(5000) })); advanceUntilIdle()
        assertFalse(read, "an oversized file is refused from its size, never loaded"); assertEquals("mail.attach_size", c.state.value!!.attachError!!.code)
        c.attach(listOf(file("2.txt"), file("3.txt"))); advanceUntilIdle()
        assertEquals(2, c.state.value!!.files.size); assertEquals("mail.attach_count", c.state.value!!.attachError!!.code)
    }

    @Test fun anUnreadableFileGivesAClearErrorNotACrash() = runTest {
        val c = started()
        c.attach(listOf(file("gone.txt", fail = MailError(MailErrorKind.REFUSED, "mail.attach_unreadable")), OutgoingFile("boom.txt", -1) { error("x") })); advanceUntilIdle()
        assertEquals("mail.attach_unreadable", c.state.value!!.attachError!!.code); assertTrue(c.state.value!!.files.isEmpty() && c.state.value!!.uploading.isEmpty())
    }

    // ── forward ─────────────────────────────────────────────────────────────────

    private fun withFiles(id: String) {
        val i = backend.convs.indexOfFirst { c -> c.messages.any { it.id == id } }
        val j = backend.convs[i].messages.indexOfFirst { it.id == id }
        backend.convs[i].messages[j] = backend.convs[i].messages[j].copy(attachments = listOf(AttachmentInfo("a0", "contract.pdf", 120), AttachmentInfo("a1", "huge.bin", 10_000_000_000)))
    }

    @Test fun aForwardOffersTheOriginalsFilesAndAddsThemOnlyWhenAsked() = runTest {
        val id = backend.convs.first { it.cid == "c01" }.messages.first().id; withFiles(id)
        val c = started(ComposeMode.FORWARD, id)
        assertEquals(listOf("contract.pdf", "huge.bin"), c.state.value!!.originalFiles.map { it.name })
        assertTrue(c.state.value!!.files.isEmpty(), "nothing is attached until the person says so")
        c.carryOriginalFiles(); advanceUntilIdle()
        val s = c.state.value!!
        assertEquals(listOf("contract.pdf"), s.files.map { it.name }); assertEquals(listOf("huge.bin"), s.skippedFiles.map { it.name })
        assertTrue(s.originalFiles.isEmpty() && !s.carrying)
        val d = started(ComposeMode.FORWARD, id); d.skipOriginalFiles()
        assertTrue(d.state.value!!.originalFiles.isEmpty() && d.state.value!!.files.isEmpty())
    }

    @Test fun aReplyNeverOffersTheOriginalsFiles() = runTest {
        val id = backend.convs.first { it.cid == "c01" }.messages.first().id; withFiles(id)
        assertTrue(started(ComposeMode.REPLY, id).state.value!!.originalFiles.isEmpty())
    }

    // ── the real routes (a stub) ────────────────────────────────────────────────

    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<ByteArray>()
    private fun api(body: String = "{}") = NativeMailBackend("https://assist.example", "sbmcp_FAKE",
        brainHttpClient(MockEngine { req -> seen += req; bodies += req.body.toByteArray(); respond(body, io.ktor.http.HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")) }))
    private val card = "mc_" + "a".repeat(32)

    @Test fun anUploadIsTheRawBytesWithTheNamePercentEncodedInAHeader() = runTest {
        val v = api("""{"card":{"id":"$card","attachments":{"files":[{"i":0,"name":"Relazione città.pdf","size":3,"source":"upload"}],"count":1,"total":3}}}""")
            .cardAttach(card, "Relazione città.pdf", byteArrayOf(1, 2, 3))
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method); assertEquals("/v1/mail/cards/$card/attachments", r.url.encodedPath)
        assertEquals("Relazione%20citt%C3%A0.pdf", r.headers["X-Filename"]); assertEquals("Bearer sbmcp_FAKE", r.headers[HttpHeaders.Authorization])
        assertEquals(listOf<Byte>(1, 2, 3), bodies.single().toList()); assertEquals("application/octet-stream", r.body.contentType.toString())
        assertEquals("Relazione città.pdf", v.attachments!!.files.single().name)
    }

    @Test fun aNameCannotCarryAHeaderBreak() {
        val e = NativeMailBackend.encodeName("a.pdf\r\nBcc: spy@example.org/../x")
        assertFalse('\r' in e || '\n' in e || ' ' in e || '/' in e || ':' in e)
    }

    @Test fun detachAndCarryUseTheirOwnRoutesAndTheCardIdIsChecked() = runTest {
        val a = api("""{"card":{"id":"$card"},"attachments_skipped":[{"name":"huge.bin","why":"limit"}]}""")
        a.cardDetach(card, 2); a.cardCarryAttachments("home", card, "i:1")
        assertEquals(listOf(HttpMethod.Delete, HttpMethod.Post), seen.map { it.method })
        assertEquals(listOf("/v1/mail/cards/$card/attachments/2", "/v1/mail/mailboxes/home/cards/$card/carry-attachments"), seen.map { it.url.encodedPath })
        assertEquals("""{"message_id":"i:1"}""", bodies.last().decodeToString())
        assertFailsWith<MailError> { a.cardAttach("../x", "a", ByteArray(1)) }
        assertFailsWith<MailError> { a.cardDetach("../x", 0) }
        assertEquals(2, seen.size, "the refused ids never made a request")
    }

    @Test fun bccIsOnlyInTheBodyWhenThereIsOne() = runTest {
        val a = api("""{"card":{"id":"$card"}}""")
        a.cardSend(card, "n0nce000", SendMode.NOW, "home", CardFields(listOf("bob@example.org"), emptyList(), "S", "B"))
        a.cardSend(card, "n0nce000", SendMode.NOW, "home", CardFields(listOf("bob@example.org"), emptyList(), "S", "B", bcc = listOf("h@example.org")))
        assertFalse("bcc" in bodies[0].decodeToString()); assertTrue(""""bcc":["h@example.org"]""" in bodies[1].decodeToString())
    }
}
