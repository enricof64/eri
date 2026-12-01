// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.mailcard

import io.github.enricof64.eri.shared.mail.*
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class MailCardStateTest {
    private val id = "mc_" + "a".repeat(32)
    private val nonce = "b".repeat(32)

    private fun view(state: String = "draft", attempt: Int = 0, body: String = "Sabato?", result: String = "",
                     undoLeft: Double = 0.0, to: List<String> = listOf("mario@example.com"),
                     warnings: List<MailWarning> = emptyList()) =
        MailCardView(id = id, state = state, account = "box", to = to, subject = "Cena", body = body, attempt = attempt,
            result = result, undoLeftS = undoLeft, warnings = warnings,
            fromOptions = listOf(MailFromOption("box", "erin@example.com", true), MailFromOption("alt", "erin@alt.example.org")))

    private fun card(v: MailCardView = view()) = MailCardState(v, nonce)

    @Test fun refAcceptsOnlyAWellFormedIdAndNonce() {
        assertTrue(MailCardRef(id, nonce).valid)
        for (bad in listOf(MailCardRef("x", nonce), MailCardRef(id, "zz"), MailCardRef(id + "x", nonce), MailCardRef(id)))
            assertFalse(bad.valid)
    }

    @Test fun addressesAreParsedAndHeaderInjectionIsRejected() {
        assertEquals(ParsedAddresses(listOf("a@x.org", "b@y.org", "c@z.org"), emptyList()), MailAddress.parse("a@x.org, b@y.org;c@z.org"))
        assertEquals(ParsedAddresses(listOf("a@x.org"), listOf("nope")), MailAddress.parse("<a@x.org> nope"))
        assertFalse(MailAddress.valid("a@x.org\nBcc: e@x.org"))
        assertFalse(MailAddress.valid("a b@x.org"))
        assertFalse(MailAddress.valid("a@x"))
    }

    @Test fun chipsAreDedupedAcrossToAndCcAndCapped() {
        val c = card()
        assertEquals(listOf("luca@example.org"), c.addRecipients("to", "luca@example.org, MARIO@example.com").added)
        c.addRecipients("cc", "luca@example.org anna@example.org")
        assertEquals(listOf("anna@example.org"), c.cc)
        assertTrue(c.removeRecipient("to", "LUCA@example.org"))
        assertEquals(listOf("mario@example.com"), c.to)
        val many = (0 until 25).joinToString(" ") { "u$it@example.org" }
        assertTrue(c.addRecipients("cc", many).over)
        assertEquals(20, c.to.size + c.cc.size)
    }

    @Test fun typingInOneFieldIsOneUndoStepAndAChipIsItsOwn() {
        val c = card()
        c.setBody("Sabato? "); c.setBody("Sabato? Alle 8."); c.setBody("Sabato? Alle 8. Ok?")
        c.addRecipients("to", "luca@example.org")
        c.setSubject("Cena di sabato")
        assertTrue(c.undo()); assertEquals("Cena", c.subject)
        assertTrue(c.undo()); assertEquals(listOf("mario@example.com"), c.to)
        assertTrue(c.undo()); assertEquals("Sabato?", c.body)
        assertFalse(c.canUndo)
        assertTrue(c.redo()); assertEquals("Sabato? Alle 8. Ok?", c.body)
        c.setSubject("Altro")
        assertFalse(c.canRedo)                   // an edit after undo clears redo
    }

    @Test fun helpMeWriteIsOneUndoableStepAndStripsLineBreaksFromTheSubject() {
        val c = card()
        c.applyRewrite(MailRewriteResult("", "Cena sabato?"))
        assertEquals("Cena", c.subject); assertEquals("Cena sabato?", c.body)
        c.applyRewrite(MailRewriteResult("A\nBcc: x@y.org", "ok"))
        assertFalse(c.subject.contains('\n'))
        c.undo(); c.undo()
        assertEquals("Sabato?", c.body)
    }

    @Test fun whatCanBeSent() {
        val c = card()
        assertNull(c.problem())
        c.removeRecipient("to", "mario@example.com")
        assertEquals(MailProblem.RECIPIENT, c.problem()); assertFalse(c.canSend)
        c.addRecipients("to", "luca@example.org")
        c.setBody("   ")
        assertEquals(MailProblem.BODY, c.problem())
        c.setBody("x".repeat(9000))
        assertEquals(8000, c.body.length)
        assertNull(c.problem())
        val b = c.sendBody("now")
        assertEquals(nonce, b.nonce); assertEquals("box", b.account); assertEquals("now", b.mode)
    }

    @Test fun onlyThePersonsOwnMailboxesCanBeChosen() {
        val c = card()
        assertEquals("erin@example.com", c.fromEmail)
        assertFalse(c.setAccount("eri"))
        assertTrue(c.setAccount("alt"))
        assertEquals("alt", c.sendBody().account)
    }

    @Test fun draftToSendingToSent() {
        val c = card()
        c.begin("sending"); assertFalse(c.editable)            // no second click while the request is out
        c.fold(view("sending", 1, undoLeft = 10.0), 1000L); c.end()
        assertEquals(MailCardPhase.SENDING, c.phase); assertFalse(c.editable); assertTrue(c.polling)
        assertEquals(10, c.secondsLeft(1000L)); assertEquals(4, c.secondsLeft(7500L)); assertEquals(0, c.secondsLeft(20000L))
        c.fold(view("sent", 1, result = "Sent from erin@example.com."), 12000L)
        assertTrue(c.terminal); assertFalse(c.polling); assertFalse(c.canUndo)
        assertFalse(c.setBody("late edit"))                    // a sent card is not editable
    }

    @Test fun undoneIsEditableAgainWithTheEditsKept() {
        val c = card()
        c.setBody("Versione A")
        c.fold(view("sending", 1, "Versione A", undoLeft = 8.0), 0L)
        c.fold(view("undone", 1, "Versione A"), 2000L)
        assertEquals(MailCardPhase.UNDONE, c.phase); assertTrue(c.editable)
        c.setBody("Versione B")
        assertEquals("Versione B", c.sendBody().fields.body); assertTrue(c.canSend)
    }

    @Test fun aPollNeverEatsWhatThePersonIsTypingAndUnknownIsFinal() {
        val c = card()
        c.setBody("in corso")
        c.fold(view("draft"), 0L)
        assertEquals("in corso", c.body)
        c.fold(view("failed", result = "no"), 0L); assertTrue(c.editable)   // nothing went out: may be sent again
        c.fold(view("unknown", result = "check Sent"), 0L)
        assertFalse(c.editable); assertTrue(c.terminal)                      // never a second send
    }

    @Test fun theSentTextComesFromTheServer() {
        val c = card()
        c.setBody("locale")
        c.fold(view("sent", body = "inviato davvero", to = listOf("x@example.org")), 0L)
        assertEquals("inviato davvero", c.body); assertEquals(listOf("x@example.org"), c.to)
    }

    @Test fun warningsAndCopyText() {
        val c = card(view(warnings = listOf(MailWarning("Mario@Example.com", new = true))))
        assertEquals(true, c.warningFor("mario@example.com")?.new)
        assertTrue(c.hasWarnings)
        assertEquals("From: erin@example.com\nTo: mario@example.com\nSubject: Cena\n\nSabato?", c.copyText())
        assertFalse(c.copyText().contains(nonce))
    }

    // ── the controller over a fake API ───────────────────────────────────────

    private class FakeApi : MailCardApi {
        var calls = mutableListOf<String>()
        var next: MailCardView? = null
        var fail: Throwable? = null
        override suspend fun get(id: String) = next!!.also { calls += "get" }
        override suspend fun send(id: String, body: MailSendBody): MailCardView { calls += "send:${body.mode}"; fail?.let { throw it }; return next!! }
        override suspend fun undo(id: String, body: MailUndoBody): MailCardView { calls += "undo"; return next!! }
        override suspend fun rewrite(id: String, body: MailRewriteBody): MailRewriteResult { calls += "rewrite"; return MailRewriteResult("", "Più corta.") }
        var warn: List<MailWarning> = emptyList()
        override suspend fun check(id: String, body: MailCheckBody): List<MailWarning> { calls += "check"; fail?.let { throw it }; return warn }
    }

    @Test fun sendThenUndoThroughTheController() = runTest {
        val api = FakeApi()
        val ctl = MailCardController(card(), api, { 1000L }, { it.message ?: "err" })
        api.next = view("sending", 1, undoLeft = 10.0)
        ctl.send()
        assertEquals(listOf("send:now"), api.calls); assertEquals(MailCardPhase.SENDING, ctl.state.phase)
        ctl.send()                                              // not editable now: no second request
        assertEquals(1, api.calls.size)
        api.next = view("undone", 1)
        ctl.undoSend()
        assertEquals(MailCardPhase.UNDONE, ctl.state.phase); assertTrue(ctl.state.editable)
    }

    @Test fun aFailedSendShowsTheErrorAndKeepsTheCardEditable() = runTest {
        val api = FakeApi().also { it.fail = IllegalStateException("rate") }
        val ctl = MailCardController(card(), api, { 0L }, { "E:" + it.message })
        ctl.send()
        assertEquals("E:rate", ctl.state.error); assertEquals(MailCardPhase.DRAFT, ctl.state.phase); assertTrue(ctl.state.editable)
    }

    @Test fun rewriteAppliesInPlaceAndNeverSends() = runTest {
        val api = FakeApi()
        val ctl = MailCardController(card(), api, { 0L }, { "err" })
        ctl.rewrite("più corta")
        assertEquals("Più corta.", ctl.state.body); assertEquals(listOf("rewrite"), api.calls)
        ctl.state.undo(); assertEquals("Sabato?", ctl.state.body)
    }

    @Test fun saveToDraftsIsAModeNotASend() = runTest {
        val api = FakeApi().also { it.next = view("draft", result = "saved to Drafts") }
        val ctl = MailCardController(card(), api, { 0L }, { "err" })
        ctl.send("draft")
        assertEquals(listOf("send:draft"), api.calls); assertEquals(MailCardPhase.DRAFT, ctl.state.phase)
    }

    @Test fun aDoubleTapOnSendSendsOnce() = runTest {
        val api = FakeApi().also { it.next = view("sending", 1, undoLeft = 10.0) }
        val ctl = MailCardController(card(), api, { 0L }, { "err" })
        val a = launch { ctl.send() }; val b = launch { ctl.send() }
        a.join(); b.join()
        assertEquals(1, api.calls.count { it.startsWith("send") })
    }

    @Test fun recheckShowsTheServersWarningsAndIsQuietOnFailure() = runTest {
        val api = FakeApi().also { it.warn = listOf(MailWarning("mario@example.com", new = true, external = true)) }
        val ctl = MailCardController(card(), api, { 0L }, { "err" })
        ctl.recheck()
        assertTrue(ctl.state.hasWarnings); assertEquals("", ctl.state.error)
        api.fail = IllegalStateException("x"); api.warn = emptyList()
        ctl.recheck()
        assertTrue(ctl.state.hasWarnings); assertEquals("", ctl.state.error)     // kept, no error shown
    }

    @Test fun aSendWhoseReplyWasLostIsResolvedByAskingTheServer() = runTest {
        val api = FakeApi().also { it.fail = IllegalStateException("timeout") }
        val ctl = MailCardController(card(), api, { 0L }, { "E" })
        api.next = view("sending", 1, undoLeft = 9.0)           // the server did start the window
        ctl.send()
        assertEquals(MailCardPhase.SENDING, ctl.state.phase); assertEquals("", ctl.state.error)
    }

    @Test fun errorsAreShortAndLocalisedNeverTheServersText() {
        val en = MailCardStrings.english(); val it = MailCardStrings.italian()
        fun api(status: Int, code: String) = io.github.enricof64.eri.shared.net.BrainApiException(status, code, "raw server text with details")
        assertEquals(en.errPerson, en.errorOf(api(403, "mail.person_only")))
        assertEquals(it.errRate, it.errorOf(api(429, "mail.rate")))
        assertEquals(en.errOffline, en.errorOf(api(0, "network")))
        assertEquals(en.errGone, en.errorOf(api(404, "x")))
        assertEquals(en.errGeneric, en.errorOf(IllegalStateException("raw")))
        assertFalse(en.errorOf(api(500, "boom")).contains("raw"))
        assertEquals("it", MailCardStrings.forLanguage("it").let { "it" }); assertEquals(it.send, MailCardStrings.forLanguage("it-IT").send)
    }
}
