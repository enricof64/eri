// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.desktopfiles

import com.sun.net.httpserver.HttpServer
import io.github.enricof64.eri.shared.net.brainHttpClient
import java.net.InetAddress
import java.net.InetSocketAddress
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertTrue
import kotlinx.coroutines.runBlocking

/** The notice list of what the filing assistant moved (E12): the screen's state against a fake source, the HTTP client against a loopback stand-in. Invented data. */
class NoticesTest {
    private val t = MacTexts.ENGLISH.notices

    private class FakeSource(var result: NoticeResult, var undoResult: UndoResult = UndoResult.Done) : FilingNoticeSource {
        val undone = ArrayList<String>()
        override suspend fun notices(limit: Int) = result
        override suspend fun undo(id: String): UndoResult { undone += id; return undoResult }
    }

    private val moved = FilingNotice("r1", 1_800_000_000, "move", "done", listOf("rule:r1"), "inbox", "alice", nameTo = "Gas bill.pdf", folderTo = "Home / Bills")

    @Test
    fun aMoveReadsAsASentenceWithItsReason() {
        assertEquals("Filed by ERI: Gas bill.pdf -> alice / Home / Bills (one of your rules)", NoticeLine.text(moved, t))
        // the log sends no names: "a file" and the space, never an empty or a raw code
        val bare = FilingNotice("r2", kind = "move", spaceTo = "alice", evidence = listOf("zzz:1"))
        assertEquals("Filed by ERI: a file -> alice", NoticeLine.text(bare, t))
        assertEquals("Archiviato da ERI: un file -> alice", NoticeLine.text(bare, MacTexts.ITALIAN.notices))
        assertTrue(FilingNotice("m", kind = "mkdir", spaceTo = "alice").let { !it.undoable })
    }

    @Test
    fun onlyADoneMoveThatIsNotAnUndoCanBePutBack() {
        assertTrue(moved.undoable)
        assertFalse(moved.copy(state = "undone").undoable)
        assertFalse(moved.copy(undoOf = "r0").undoable)
        assertFalse(moved.copy(state = "failed").undoable)
    }

    @Test
    fun theScreenShowsTheListOrTheOneSentenceThatSaysWhyThereIsNone() = runBlocking<Unit> {
        val src = FakeSource(NoticeResult.Ok(listOf(moved)))
        val m = NoticesModel(src, t)
        m.refresh()
        assertEquals(listOf("r1"), m.rows.map { it.id }); assertEquals(null, m.message)
        src.result = NoticeResult.Ok(emptyList()); m.refresh()
        assertEquals(t.empty, m.message)
        src.result = NoticeResult.Off; m.refresh()
        assertEquals(t.off, m.message); assertTrue(m.rows.isEmpty())
        src.result = NoticeResult.NotAllowed; m.refresh()
        assertEquals(t.needsEriToken, m.message)
        // a network error keeps the list that was there
        src.result = NoticeResult.Ok(listOf(moved)); m.refresh()
        src.result = NoticeResult.Unreachable("x"); m.refresh()
        assertEquals(t.unreachable, m.message); assertEquals(1, m.rows.size)
    }

    @Test
    fun undoIsOneTapAndEachAnswerHasItsOwnSentence() = runBlocking<Unit> {
        val src = FakeSource(NoticeResult.Ok(listOf(moved)))
        val m = NoticesModel(src, t)
        m.undo("r1")
        assertEquals(listOf("r1"), src.undone); assertEquals(t.undone, m.note)
        src.undoResult = UndoResult.MovedByPerson; m.undo("r1"); assertEquals(t.movedByYou, m.note)
        src.undoResult = UndoResult.NotUndoable; m.undo("r1"); assertEquals(t.notUndoable, m.note)
        src.undoResult = UndoResult.Failed("x"); m.undo("r1"); assertEquals(t.undoFailed, m.note)
    }

    @Test
    fun theEnglishAndItalianTextsAreFilledIn() {
        for (x in listOf(MacTexts.ENGLISH.notices, MacTexts.ITALIAN.notices)) {
            for (k in listOf("done", "undone", "failed", "unknown", "planned")) assertTrue(x.state[k].orEmpty().isNotBlank(), k)
            for (k in listOf("rule", "habit", "name", "content")) assertTrue(x.why[k].orEmpty().isNotBlank(), k)
            assertTrue("%1" in x.filedLine && "%2" in x.filedLine)
        }
    }

    // ---- the HTTP client, against a stand-in of the two routes on loopback

    private fun server(handler: (String, String, String?) -> Pair<Int, String>): HttpServer {
        val s = HttpServer.create(InetSocketAddress(InetAddress.getLoopbackAddress(), 0), 0)
        s.createContext("/") { ex ->
            val (code, body) = handler(ex.requestMethod, ex.requestURI.toString(), ex.requestHeaders.getFirst("Authorization"))
            val b = body.toByteArray(); ex.sendResponseHeaders(code, b.size.toLong()); ex.responseBody.use { it.write(b) }
        }
        s.start(); return s
    }

    @Test
    fun theClientReadsTheLogAndSendsTheTokenToBrainAssistOnly() = runBlocking<Unit> {
        val seen = ArrayList<String?>()
        val s = server { m, u, auth ->
            seen += auth
            when {
                m == "GET" && u.startsWith("/v1/filing/log") -> 200 to """{"rows":[{"id":"r1","ts":5,"kind":"move","state":"done","evidence":["rule:r1"],"space_to":"alice","extra":1},{"nope":true}]}"""
                m == "POST" && u == "/v1/filing/log/r1/undo" -> 200 to """{"ok":true}"""
                m == "POST" && u == "/v1/filing/log/r2/undo" -> 409 to """{"error":{"code":"filing.moved_by_person"}}"""
                m == "POST" && u == "/v1/filing/log/r3/undo" -> 409 to """{"error":{"code":"filing.not_undoable"}}"""
                else -> 404 to "{}"
            }
        }
        val http = brainHttpClient()
        try {
            val c = HttpFilingNotices(http, "http://127.0.0.1:${s.address.port}/", "eri_token")
            val r = assertIs<NoticeResult.Ok>(c.notices())
            assertEquals(listOf("r1"), r.notices.map { it.id }, "a row that does not read is skipped")
            assertEquals("Bearer eri_token", seen.first())
            assertEquals(UndoResult.Done, c.undo("r1"))
            assertEquals(UndoResult.MovedByPerson, c.undo("r2"))
            assertEquals(UndoResult.NotUndoable, c.undo("r3"))
            assertIs<UndoResult.Failed>(c.undo("r4"))
        } finally { http.close(); s.stop(0) }
    }

    @Test
    fun offAndNotAllowedAreTold() = runBlocking<Unit> {
        var code = 409; var body = """{"error":{"code":"filing.off"}}"""
        val s = server { _, _, _ -> code to body }
        val http = brainHttpClient()
        try {
            val base = "http://127.0.0.1:${s.address.port}"
            assertEquals(NoticeResult.Off, HttpFilingNotices(http, base, "eri_token").notices())
            code = 403; body = "{}"
            assertEquals(NoticeResult.NotAllowed, HttpFilingNotices(http, base, "eri_token").notices())
            // a device token is the Files server's credential: it is never sent to brain-assist
            assertEquals(NoticeResult.NotAllowed, HttpFilingNotices(http, base, "erif_dev").notices())
            // and no plain http:// to another host
            assertIs<NoticeResult.Unreachable>(HttpFilingNotices(http, "http://eri.example.org", "eri_token").notices())
        } finally { http.close(); s.stop(0) }
    }
}
