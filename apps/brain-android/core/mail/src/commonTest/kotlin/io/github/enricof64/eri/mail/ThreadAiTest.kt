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
import kotlin.test.assertTrue

/** The structured summary and the smart replies: the wire, the states, and that a stored summary costs no model call. Invented data only. */
class ThreadAiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, status, json) }))

    @Test fun aSummaryIsReadWithGetAndMadeWithPostOnDemand() = runTest {
        val a = api("""{"thread_id":"t1","state":"ready","cached":false,"lang":"en","long":true,"messages":4,"summary":{"bullets":["Bob moves the meeting."],"open_questions":["Which day?"],"actions":[{"text":"Reply","owner":"me","due":"2026-12-30"}],"cut":false}}""")
        val peek = a.threadSummary("home", "t1", run = false)!!
        assertEquals(HttpMethod.Get, seen[0].method); assertEquals("/v1/mail/mailboxes/home/threads/t1/ai/summary", seen[0].url.encodedPath)
        assertEquals(listOf("Bob moves the meeting."), peek.summary!!.bullets)
        val run = a.threadSummary("home", "t1", run = true, force = true)!!
        assertEquals(HttpMethod.Post, seen[1].method); assertEquals("""{"mode":"on_demand","force":true}""", bodies[1])
        assertEquals("me", run.summary!!.actions.single().owner); assertEquals("2026-12-30", run.summary!!.actions.single().due)
    }

    @Test fun smartRepliesPostToTheirRoute() = runTest {
        val r = api("""{"state":"ready","replies":["Yes.","No."],"lang":"en","never_sent":true}""").smartReplies("home", "t1")!!
        assertEquals(HttpMethod.Post, seen.single().method); assertEquals("/v1/mail/mailboxes/home/threads/t1/ai/smart-replies", seen.single().url.encodedPath)
        assertEquals(listOf("Yes.", "No."), r.replies)
    }

    @Test fun askingAboutAThreadPostsTheQuestionHistoryAndFocus() = runTest {
        val a = api("""{"state":"ready","answer":"Bob proposes Friday.","cites":[{"id":"m1","from":"Bob","date":"2026-12-01T09:00:00","n":"1"}],"warnings":["unverified:22:45"],"read_only":true,"never_sent":true}""")
        val r = a.askThread("home", "t1", "When?", listOf(AskTurn("user", "Who wrote?"), AskTurn("assistant", "Bob.")), "m3")!!
        assertEquals(HttpMethod.Post, seen.single().method); assertEquals("/v1/mail/mailboxes/home/threads/t1/ai/ask", seen.single().url.encodedPath)
        assertEquals("""{"question":"When?","history":[{"role":"user","text":"Who wrote?"},{"role":"assistant","text":"Bob."}],"message_id":"m3"}""", bodies.single())
        assertEquals("Bob proposes Friday.", r.answer); assertEquals("m1", r.cites.single().id); assertEquals(listOf("unverified:22:45"), r.warnings)
        api("""{"state":"ready","answer":"x"}""").askThread("home", "t1", "Hi")
        assertEquals("""{"question":"Hi"}""", bodies.last())                       // no history and no focus: neither key is sent
    }

    @Test fun theAskSwitchIsReadFromTheFeatures() = runTest {
        assertTrue(api("""{"replies":false,"ask":true}""").aiFeatures().ask)
        assertFalse(api("""{"replies":true}""").aiFeatures().ask)
    }

    @Test fun theAiFeaturesAreReadAndFoldedIntoTheFeatures() = runTest {
        assertTrue(api("""{"agents_page":false,"replies":true,"extract":false}""").aiFeatures().replies)
        val b = FakeMailBackend({ 1L })
        assertTrue(MailRepository(b, MemoryMailCache(), { 1L }).features().aiReplies)
        b.aiFeaturesAnswer = AiFeatures(replies = false)
        assertFalse(MailRepository(b, MemoryMailCache(), { 1L }).features().aiReplies)
    }

    private val b = FakeMailBackend({ 1_798_000_000_000L })

    @Test fun aStoredSummaryShowsWithoutAskingAModel() = runTest {
        b.storedSummary = SummaryAnswer("cached", summary = ThreadSummary(listOf("Stored.")))
        val c = ThreadAiController(b, this, "home", "t1")
        c.peek(); advanceUntilIdle()
        assertEquals(SummaryUi.Ready(ThreadSummary(listOf("Stored.")), cached = true), c.summary.value); assertTrue(b.summaryCalls.isEmpty())
    }

    @Test fun nothingStoredLeavesTheButton() = runTest {
        val c = ThreadAiController(b, this, "home", "t1")
        c.peek(); advanceUntilIdle()
        assertEquals(SummaryUi.Idle, c.summary.value)
    }

    @Test fun summariseAsksTheModelAndRegenerateForcesIt() = runTest {
        val c = ThreadAiController(b, this, "home", "t1")
        c.summarize(); advanceUntilIdle()
        val r = assertIs<SummaryUi.Ready>(c.summary.value); assertEquals("Reply to Bob", r.summary.actions.single().text)
        c.summarize(force = true); advanceUntilIdle()
        assertEquals(listOf(false, true), b.summaryCalls)
    }

    @Test fun aSkippedRunSaysWhy() = runTest {
        b.summaryAnswer = { SummaryAnswer("skipped", reason = "budget") }
        val c = ThreadAiController(b, this, "home", "t1")
        c.summarize(); advanceUntilIdle()
        assertEquals(SummaryUi.Skipped("budget"), c.summary.value)
    }

    @Test fun aModelFailureAndAMissingRouteAreTold() = runTest {
        val c = ThreadAiController(b, this, "home", "t1")
        b.aiError = MailError(MailErrorKind.SERVER, "mail.ai_bad_answer"); c.summarize(); advanceUntilIdle()
        assertEquals(SummaryUi.Failed("mail.ai_bad_answer", unavailable = true, cloudNotAllowed = false), c.summary.value)
        b.aiError = MailError(MailErrorKind.REFUSED, "http_403"); c.summarize(); advanceUntilIdle()
        assertEquals(SummaryUi.Failed("http_403", unavailable = false, cloudNotAllowed = true), c.summary.value)
        b.aiError = null; c.dismissSummary(); assertEquals(SummaryUi.Idle, c.summary.value)
    }

    @Test fun smartRepliesAreAtMostThreeCleanLines() = runTest {
        b.smartAnswer = SmartRepliesAnswer("ready", replies = listOf(" Yes. ", "Yes.", "", "No.", "Maybe.", "Later."))
        val c = ThreadAiController(b, this, "home", "t1")
        c.suggestReplies(); advanceUntilIdle()
        assertEquals(RepliesUi.Ready(listOf("Yes.", "No.", "Maybe.")), c.replies.value)
    }

    @Test fun noSuggestionIsNotAnError() = runTest {
        val c = ThreadAiController(b, this, "home", "t1")
        b.smartAnswer = SmartRepliesAnswer("skipped", reason = "last_is_mine"); c.suggestReplies(); advanceUntilIdle()
        assertEquals(RepliesUi.Nothing("last_is_mine"), c.replies.value)
        b.smartAnswer = SmartRepliesAnswer("empty"); c.suggestReplies(); advanceUntilIdle()
        assertEquals(RepliesUi.Nothing("empty"), c.replies.value)
    }

    @Test fun aFailedSuggestionCanBeRetried() = runTest {
        val c = ThreadAiController(b, this, "home", "t1")
        b.offline = true; c.suggestReplies(); advanceUntilIdle()
        assertEquals(RepliesUi.Failed("network"), c.replies.value)
        b.offline = false; c.suggestReplies(); advanceUntilIdle()
        assertIs<RepliesUi.Ready>(c.replies.value)
    }
}

class ThreadDraftTest {
    private val backend = FakeMailBackend()

    @kotlin.test.Test fun draftsComeFromTheThreadRouteAndNeverSendAnything() = runTest {
        val c = ThreadDraftController(backend, this, "home", "t1")
        c.run("say yes", AssistTone.FRIENDLY); advanceUntilIdle()
        val r = kotlin.test.assertIs<ThreadDraftUi.Ready>(c.state.value)
        kotlin.test.assertEquals(2, r.variants.size)
        kotlin.test.assertEquals(listOf("t1", "say yes", "warm", "medium"), backend.threadReplyCalls.single())
        kotlin.test.assertTrue(backend.sent.isEmpty())
    }

    @kotlin.test.Test fun refiningAddsTheFollowUpAndShorterAsksForShort() = runTest {
        val c = ThreadDraftController(backend, this, "home", "t1")
        c.run("say yes", AssistTone.NEUTRAL); advanceUntilIdle()
        c.refine("more formal", shorter = true); advanceUntilIdle()
        kotlin.test.assertEquals(listOf("t1", "say yes more formal", "neutral", "short"), backend.threadReplyCalls.last())
    }

    @kotlin.test.Test fun anOffMailboxIsSaidNotFailed() = runTest {
        backend.replyAnswer = ThreadReplyAnswer("skipped", "off")
        val c = ThreadDraftController(backend, this, "home", "t1")
        c.run("", AssistTone.NEUTRAL); advanceUntilIdle()
        kotlin.test.assertEquals(ThreadDraftUi.Skipped("off"), c.state.value)
    }
}

class ThreadAskDialogueTest {
    private val backend = FakeMailBackend()

    @kotlin.test.Test fun aFollowUpCarriesTheEarlierTurnsAndNothingIsActedOn() = kotlinx.coroutines.test.runTest {
        val c = ThreadAskController(backend, this, "home", "t1")
        c.ask("When?"); advanceUntilIdle()
        val r1 = kotlin.test.assertIs<AskUi.Ready>(c.state.value)
        kotlin.test.assertEquals(listOf("user", "assistant"), r1.turns.map { it.role })
        c.ask("And where?"); advanceUntilIdle()
        kotlin.test.assertEquals("2", backend.askCalls.last()[2], "the first question and its answer go along")
        kotlin.test.assertEquals(4, kotlin.test.assertIs<AskUi.Ready>(c.state.value).turns.size)
        kotlin.test.assertTrue(backend.actionLog.isEmpty())
    }
}
