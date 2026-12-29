// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The offline queue of per-message changes and the translate wire. Invented data only. */
class MessageQueueTest {
    private var now = 1_798_000_000_000L
    private val b = FakeMailBackend({ now })

    private suspend fun open(c: MailController, scope: kotlinx.coroutines.test.TestScope): List<String> {
        c.start(); scope.advanceUntilIdle()
        c.open(c.inbox.value.items.first { it.mailbox.id == "home" }); scope.advanceUntilIdle()
        return c.thread.value!!.messages.map { it.id }
    }

    @Test fun offlineStarIsQueuedShownAtOnceAndResumesByItselfWithTheSameKey() = runTest {
        val cache = MemoryMailCache()
        val c = MailController(MailRepository(b, cache, { now }), this) { now }
        val ids = open(c, this)
        b.offline = true
        var queued = 0; var err: MailError? = null
        c.actOnMessages(MailOp.STAR, listOf(ids.first()), onQueued = { queued++ }) { err = it }; advanceUntilIdle()
        assertEquals(1, queued); assertNull(err)
        assertTrue("flagged" in c.thread.value!!.messages.first().flags)                       // shown at once
        val e = c.queued.value.single()
        assertEquals(QueueState.PENDING, e.state); assertEquals("star", e.op); assertEquals(1, c.inbox.value.pending)
        assertNotNull(cache.setting(MessageOpQueue.KEY))                                      // survives a restart
        assertEquals(1, MessageOpQueue(cache, b, { now }).entries.value.size)
        b.offline = false; now += 1_000
        c.refresh(); advanceUntilIdle()
        assertEquals(QueueState.SENT, c.queued.value.single().state); assertEquals(0, c.inbox.value.pending)
        assertEquals(e.key, b.idempotencyKeys.last()); assertEquals(MailOp.STAR, b.actionLog.last().second.single().op)
        now += 61_000; c.refresh(); advanceUntilIdle()
        assertTrue(c.queued.value.isEmpty())                                                    // sent ones leave after a minute
    }

    @Test fun cancelTakesTheLocalChangeBackAndSendsNothing() = runTest {
        val c = MailController(MailRepository(b, MemoryMailCache(), { now }), this) { now }
        val ids = open(c, this)
        val before = c.thread.value!!.messages.first().flags
        b.offline = true
        c.actOnMessages(MailOp.UNREAD, ids, onQueued = {}) {}; advanceUntilIdle()
        assertTrue(c.thread.value!!.messages.none { "seen" in it.flags })
        c.cancelQueued(c.queued.value.single().id)
        assertTrue(c.queued.value.isEmpty()); assertEquals(before, c.thread.value!!.messages.first().flags)
        val sent = b.actionLog.size
        b.offline = false; c.refresh(); advanceUntilIdle()
        assertEquals(sent, b.actionLog.size)
    }

    @Test fun aRefusalIsKeptVisibleAndTheLocalChangeIsTakenBack() = runTest {
        val c = MailController(MailRepository(b, MemoryMailCache(), { now }), this) { now }
        val ids = open(c, this)
        b.offline = true
        c.actOnMessages(MailOp.STAR, listOf(ids.first()), onQueued = {}) {}; advanceUntilIdle()
        b.offline = false; b.failActionsWith = MailError(MailErrorKind.REFUSED, "mail.write_off")
        c.refresh(); advanceUntilIdle()
        val e = c.queued.value.single()
        assertEquals(QueueState.FAILED, e.state); assertEquals("mail.write_off", e.code)
        assertFalse("flagged" in c.thread.value!!.messages.first().flags)
        c.dismissQueued(e.id); assertTrue(c.queued.value.isEmpty())
    }

    @Test fun starThenUnstarOfflineCancelsBothAndAnOnlineErrorStillShowsNormally() = runTest {
        val c = MailController(MailRepository(b, MemoryMailCache(), { now }), this) { now }
        val ids = open(c, this)
        b.offline = true
        c.actOnMessages(MailOp.STAR, listOf(ids.first()), onQueued = {}) {}; advanceUntilIdle()
        c.actOnMessages(MailOp.UNSTAR, listOf(ids.first()), onQueued = {}) {}; advanceUntilIdle()
        assertTrue(c.queued.value.isEmpty())
        var err: MailError? = null
        c.actOnMessages(MailOp.STAR, listOf(ids.first())) { err = it }; advanceUntilIdle()           // no onQueued: the old behaviour, the error is reported
        assertEquals(MailErrorKind.NETWORK, err?.kind); assertTrue(c.queued.value.isEmpty())
    }

    @Test fun aNewerChangeNeverOvertakesAnOlderOneStillWaiting() = runTest {
        val c = MailController(MailRepository(b, MemoryMailCache(), { now }), this) { now }
        val ids = open(c, this)
        val first = ids.first()
        b.offline = true
        c.actOnMessages(MailOp.STAR, listOf(first), onQueued = {}) {}; advanceUntilIdle()
        b.offline = false                                                                          // the network is back, but nothing refreshed yet
        var queued = 0; var err: MailError? = null
        c.actOnMessages(MailOp.STAR, listOf(first, ids.last()), onQueued = { queued++ }) { err = it }; advanceUntilIdle()
        c.actOnMessages(MailOp.UNSTAR, listOf(first), onQueued = { queued++ }) { err = it }; advanceUntilIdle()
        assertNull(err); assertEquals(0, queued)
        assertEquals(listOf(MailOp.STAR, MailOp.STAR, MailOp.UNSTAR), b.actionLog.takeLast(3).map { it.second.single().op })   // in the order they were made
        assertFalse("flagged" in c.thread.value!!.messages.first { it.id == first }.flags)
        assertTrue(c.queued.value.none { it.state == QueueState.PENDING })
    }

    @Test fun aRetriedChangeShowsAsDoneAndAReopenedThreadShowsWhatIsWaiting() = runTest {
        val c = MailController(MailRepository(b, MemoryMailCache(), { now }), this) { now }
        val ids = open(c, this)
        b.offline = true
        c.actOnMessages(MailOp.STAR, listOf(ids.first()), onQueued = {}) {}; advanceUntilIdle()
        c.close(); c.open(c.inbox.value.items.first { it.mailbox.id == "home" }); advanceUntilIdle()
        assertTrue("flagged" in c.thread.value!!.messages.first().flags)                           // still waiting, still shown
        b.offline = false; b.failActionsWith = MailError(MailErrorKind.REFUSED, "mail.write_off")
        c.refresh(); advanceUntilIdle()
        assertFalse("flagged" in c.thread.value!!.messages.first().flags)
        b.failActionsWith = null
        c.retryQueued(c.queued.value.single().id); advanceUntilIdle()
        assertTrue("flagged" in c.thread.value!!.messages.first().flags); assertEquals(QueueState.SENT, c.queued.value.single().state)
    }

    @Test fun languageGuessOnlyOffersWhenThereIsAClearForeignText() {
        val en = "Hi Luna, could you please send the budget sheet before Friday? Thanks for your help with the project and have a good week."
        val it = "Ciao Luna, puoi mandare il foglio del budget prima di venerdì? Grazie per l'aiuto con il progetto, non vorrei che slittasse ancora."
        assertEquals("en", LangGuess.foreign(en, "it-IT")); assertNull(LangGuess.foreign(it, "de")); assertNull(LangGuess.foreign(it, "it")); assertNull(LangGuess.foreign("ok thanks", "it")); assertNull(LangGuess.foreign(en, ""))
        assertEquals("en", LangGuess.code("en_GB"))
    }

    @Test fun translateGoesToItsRouteAndOnlyReadsAndTheTranslatorKeepsStatePerMessage() = runTest {
        val seen = mutableListOf<String>(); val bodies = mutableListOf<String>()
        val json = headersOf(HttpHeaders.ContentType, "application/json")
        val api = NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r ->
            seen += r.method.value + " " + r.url.encodedPath; bodies += r.body.toByteArray().decodeToString()
            respond("""{"state":"ready","translation":"Ciao","source_lang":"en","lang":"it","warnings":["unverified:22:45"]}""", HttpStatusCode.OK, json)
        }))
        val a = api.translateMessage("home", "m1", "it")!!
        assertEquals(listOf("POST /v1/mail/mailboxes/home/messages/m1/ai/translate"), seen); assertEquals("""{"lang":"it"}""", bodies.single())
        assertEquals("Ciao", a.translation); assertEquals("en", a.sourceLang)
        val tr = MessageTranslator(b, this, "home") { "it" }
        tr.translate("m1"); advanceUntilIdle()
        assertTrue(tr.state.value["m1"] is TranslateUi.Ready); assertEquals(listOf("home", "m1", "it"), b.translateCalls.single())
        tr.hide("m1"); assertNull(tr.state.value["m1"])
        b.translateAnswer = TranslateAnswer("same_language", sourceLang = "it", lang = "it")
        tr.translate("m2"); advanceUntilIdle()
        assertEquals(TranslateUi.Skipped("same_language"), tr.state.value["m2"])
        b.offline = true; tr.translate("m3"); advanceUntilIdle()
        assertEquals(TranslateUi.Failed("network"), tr.state.value["m3"])
    }
}
