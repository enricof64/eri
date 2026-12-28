// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The extraction card's wire and states, the one-time code finder, the original message and the per-message actions. Invented data only. */
class ThreadExtractTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, status, json) }))

    @Test fun proposalsAreReadWithGetFoundWithPostAndDecidedOneByOne() = runTest {
        val a = api("""{"state":"ready","cached":false,"proposals":[{"id":"d1","kind":"date","title":"Dinner with Nova","start":"2026-12-31T20:00","end":"","all_day":false,"quote":"Friday at eight","status":"proposed"}],"never_applied":true}""")
        val peek = a.extractProposals("home", "t1", run = false)!!
        assertEquals(HttpMethod.Get, seen[0].method); assertEquals("/v1/mail/mailboxes/home/threads/t1/ai/extract", seen[0].url.encodedPath)
        assertEquals("Dinner with Nova", peek.proposals.single().label)
        a.extractProposals("home", "t1", run = true)
        assertEquals(HttpMethod.Post, seen[1].method)
        val d = api("""{"id":"d1","status":"accepted","made":"calendar:abc"}""")
        assertEquals("accepted", d.extractDecide("home", "t1", "d1", accept = true)!!.status)
        assertEquals("/v1/mail/mailboxes/home/threads/t1/ai/extract/d1", seen.last().url.encodedPath); assertEquals("""{"action":"accept"}""", bodies.last())
        d.extractDecide("home", "t1", "d1", accept = false); assertEquals("""{"action":"dismiss"}""", bodies.last())
    }

    @Test fun theExtractSwitchIsReadFromTheFeatures() = runTest {
        assertTrue(api("""{"replies":false,"extract":true}""").aiFeatures().extract)
        val b = FakeMailBackend({ 1L })
        assertTrue(MailRepository(b, MemoryMailCache(), { 1L }).features().aiExtract)
        b.aiFeaturesAnswer = AiFeatures(replies = true)
        assertFalse(MailRepository(b, MemoryMailCache(), { 1L }).features().aiExtract)
    }

    private val b = FakeMailBackend({ 1_798_000_000_000L })

    @Test fun nothingIsAskedUntilThePersonTapsAndStoredProposalsShowAtOnce() = runTest {
        val c = ExtractController(b, this, "home", "t1")
        c.peek(); advanceUntilIdle()
        assertEquals(ExtractUi.Idle, c.state.value); assertTrue(b.extractCalls.isEmpty())
        b.storedExtract = ExtractAnswer("cached", proposals = b.extractAnswer.proposals)
        val c2 = ExtractController(b, this, "home", "t1")
        c2.peek(); advanceUntilIdle()
        assertIs<ExtractUi.Ready>(c2.state.value); assertTrue(b.extractCalls.isEmpty())
    }

    @Test fun findingThenAcceptingCreatesOnlyWhatWasTapped() = runTest {
        val c = ExtractController(b, this, "home", "t1")
        c.find(); advanceUntilIdle()
        assertEquals(listOf("run"), b.extractCalls)
        c.accept("d1"); advanceUntilIdle()
        val s = c.state.value as ExtractUi.Ready
        assertEquals("accepted", s.proposals.first { it.id == "d1" }.status); assertEquals("proposed", s.proposals.first { it.id == "t1" }.status)
        c.accept("d1"); c.dismiss("t1"); advanceUntilIdle()                        // d1 is decided: no second call
        assertEquals(listOf("run", "accept:d1", "dismiss:t1"), b.extractCalls)
    }

    @Test fun aRefusedDecisionKeepsTheProposalAndSaysWhy() = runTest {
        val c = ExtractController(b, this, "home", "t1")
        c.find(); advanceUntilIdle()
        b.decisionError = MailError(MailErrorKind.REFUSED, "mail.no_calendar")
        c.accept("d1"); advanceUntilIdle()
        val s = c.state.value as ExtractUi.Ready
        assertEquals("mail.no_calendar", s.note); assertTrue(s.proposals.first { it.id == "d1" }.proposed)
    }

    @Test fun emptySkippedAndFailedAnswersAreStates() = runTest {
        b.extractAnswer = ExtractAnswer("ready")
        val c = ExtractController(b, this, "home", "t1"); c.find(); advanceUntilIdle()
        assertEquals(ExtractUi.Nothing("empty"), c.state.value)
        b.extractAnswer = ExtractAnswer("skipped", reason = "off")
        c.find(); advanceUntilIdle(); assertEquals(ExtractUi.Nothing("off"), c.state.value)
        b.aiError = MailError(MailErrorKind.NOT_FOUND, "mail.feature_off")
        c.find(); advanceUntilIdle(); assertEquals(ExtractUi.Failed("mail.feature_off"), c.state.value)
    }

    @Test fun oneTimeCodesAreFoundNextToTheirKeyword() {
        assertEquals(listOf("482913"), MailCodes.find("Hello Nova,\nYour verification code is 482913. It expires soon."))
        assertEquals(listOf("A7K29Q"), MailCodes.find("Il tuo codice: A7K29Q"))
        assertEquals(listOf("123 456"), MailCodes.find("Your code is 123 456"))
        assertEquals(emptyList(), MailCodes.find("The code of conduct changed in 2026."))
        assertEquals(emptyList(), MailCodes.find("Call me at 0612345678"))
        assertEquals(emptyList(), MailCodes.find(null))
    }

    @Test fun paymentAndCodeProposalsDecodeAndTheTargetTravelsOnlyWithAnAccept() = runTest {
        val a = api("""{"state":"ready","proposals":[{"id":"c1","kind":"code","title":"482913","code":"482913","valid_minutes":10,"quote":"code 482913","status":"proposed"},{"id":"p2","kind":"payment","title":"89.00 EUR Nova Ltd","amount":"89.00","currency":"EUR","issuer":"Nova Ltd","due":"2027-02-01","reference":"INV-1","quote":"q","status":"proposed"}]}""")
        val ps = a.extractProposals("home", "t1", run = true)!!.proposals
        assertEquals(10, ps[0].validMinutes); assertEquals("INV-1", ps[1].reference); assertEquals("89.00 EUR Nova Ltd", ps[1].label)
        val d = api("""{"id":"p2","status":"accepted","made":"calendar:x"}""")
        d.extractDecide("home", "t1", "p2", accept = true, target = "calendar"); assertEquals("""{"action":"accept","target":"calendar"}""", bodies.last())
        d.extractDecide("home", "t1", "p2", accept = false, target = "calendar"); assertEquals("""{"action":"dismiss"}""", bodies.last())
    }

    @Test fun serverCodesWinOnceTheServerAnsweredAndAreNullBefore() = runTest {
        assertNull(codesOf(ExtractUi.Idle)); assertNull(codesOf(ExtractUi.Nothing("off"))); assertNull(codesOf(ExtractUi.Failed("x")))
        assertEquals(emptyList(), codesOf(ExtractUi.Nothing("empty")))
        val ready = ExtractUi.Ready(listOf(ExtractProposal("c1", "code", code = "482913"), ExtractProposal("c2", "code", code = "111222", status = "dismissed"), ExtractProposal("t1", "task", title = "x")))
        assertEquals(listOf("482913"), codesOf(ready))
        b.extractAnswer = ExtractAnswer("ready", proposals = listOf(ExtractProposal("p1", "payment", title = "9 EUR", amount = "9", currency = "EUR")))
        val c = ExtractController(b, this, "home", "t1"); c.find(); advanceUntilIdle(); c.accept("p1", "task"); advanceUntilIdle()
        assertEquals(listOf("run", "accept:p1@task"), b.extractCalls); assertEquals(emptyList(), c.serverCodes())
    }

    @Test fun aBccIsReadOnlyWhenTheServerSendsOne() {
        val j = kotlinx.serialization.json.Json { ignoreUnknownKeys = true }
        assertEquals(listOf("Luna <luna@example.org>"), j.decodeFromString(ThreadMessage.serializer(), """{"id":"m1","bcc":["Luna <luna@example.org>"]}""").bcc)
        assertEquals(emptyList(), j.decodeFromString(ThreadMessage.serializer(), """{"id":"m2"}""").bcc)
    }

    @Test fun theOriginalIsReadFromTheSourceRoute() = runTest {
        val s = api("""{"headers":{"from":"Bob <bob@example.org>","references":["<a@example.org>","<b@example.org>"],"cc":""},"text":"Hi"}""").messageSource("home", "m1")!!
        assertEquals("/v1/mail/mailboxes/home/messages/m1/source", seen.single().url.encodedPath)
        assertEquals(listOf("from" to "Bob <bob@example.org>", "references" to "<a@example.org>, <b@example.org>"), s.headers); assertEquals("Hi", s.text)
    }

    @Test fun aPreviewComesAsBytesAndNoPreviewIsNull() = runTest {
        assertEquals(3, api("abc").attachmentPreview("home", "m1", "p1")!!.size)
        assertEquals("/v1/mail/mailboxes/home/messages/m1/attachments/p1/preview", seen.single().url.encodedPath)
        assertNull(api("""{"error":"x"}""", HttpStatusCode.NotFound).attachmentPreview("home", "m1", "p1"))
    }

    @Test fun starAndUnreadFromHereGoToTheServerPerMessageAndUpdateTheThread() = runTest {
        var now = 1_798_000_000_000L
        val repo = MailRepository(b, MemoryMailCache(), { now })
        val c = MailController(repo, this) { now }
        c.start(); advanceUntilIdle()
        val item = c.inbox.value.items.first { it.mailbox.id == "home" }
        c.open(item); advanceUntilIdle()
        val ids = c.thread.value!!.messages.map { it.id }
        var err: MailError? = MailError(MailErrorKind.NETWORK, "x")
        c.actOnMessages(MailOp.STAR, listOf(ids.first())) { err = it }; advanceUntilIdle()
        assertNull(err); assertTrue("flagged" in c.thread.value!!.messages.first().flags)
        assertEquals(MailOp.STAR, b.actionLog.last().second.single().op); assertEquals(listOf(ids.first()), b.actionLog.last().second.single().ids)
        c.actOnMessages(MailOp.UNREAD, ids) { err = it }; advanceUntilIdle()
        assertTrue(c.thread.value!!.messages.none { "seen" in it.flags })
        val readOnly = c.inbox.value.items.first { it.mailbox.id == "old" }
        c.open(readOnly); advanceUntilIdle()
        val before = b.actionLog.size
        c.actOnMessages(MailOp.STAR, listOf("whatever")) { err = it }; advanceUntilIdle()
        assertEquals("mail.write_off", err?.code); assertEquals(before, b.actionLog.size)      // a mailbox without the write switch never sends
    }
}
