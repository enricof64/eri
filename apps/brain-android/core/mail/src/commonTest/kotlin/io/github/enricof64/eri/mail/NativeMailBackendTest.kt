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
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** The HTTP client against a stub of the mail API: paths, the bearer, the parameters, the body of an action and the error taxonomy. */
class NativeMailBackendTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        NativeMailBackend("https://assist.example", "sbmcp_FAKE", brainHttpClient(MockEngine { req -> seen += req; bodies += req.body.toByteArray().decodeToString(); respond(body, status, json) }))

    @Test fun inboxAsksForTheUnifiedListWithTheTokenAndTheFilter() = runTest {
        api(body = """{"items":[{"cid":"c1","mailbox":{"id":"home"},"subject":"Hi","last_id":"i:1","unread":2,"labels":["INBOX"],"extra":1}],"next_cursor":"n1","accounts":[{"id":"home"}]}""")
            .inbox(InboxFilter(accounts = listOf("home", "work"), unreadOnly = true, view = "people"), "cur", 30).also {
                assertEquals("c1", it.items.single().cid); assertEquals(2, it.items.single().unread); assertEquals("n1", it.nextCursor)
            }
        val r = seen.single()
        assertEquals(HttpMethod.Get, r.method)
        assertEquals("/v1/mail/inbox", r.url.encodedPath)
        assertEquals("Bearer sbmcp_FAKE", r.headers[HttpHeaders.Authorization])
        assertEquals(listOf("home", "work"), r.url.parameters.getAll("account"))
        assertEquals("true", r.url.parameters["unread"]); assertEquals("people", r.url.parameters["view"])
        assertEquals("cur", r.url.parameters["cursor"]); assertEquals("30", r.url.parameters["limit"])
    }

    @Test fun theEventStreamPassesOnOnlyMailboxesChangedAndAnOffServerJustEnds() = runTest {
        val sse = headersOf(HttpHeaders.ContentType, "text/event-stream")
        val body = "retry: 5000\n\nevent: ready\ndata: {}\n\n: hb\n\nevent: new_mail\ndata: {\"mailbox\":\"m\",\"n\":1}\n\nevent: mailboxes_changed\ndata: {\"n\":3,\"at\":1}\n\nevent: mailboxes_changed\ndata: {\"n\":2,\"at\":2}\n\n"
        val on = NativeMailBackend("https://assist.example", "sbmcp_FAKE", brainHttpClient(MockEngine { req -> seen += req; respond(body, HttpStatusCode.OK, sse) }))
        assertEquals(2, on.mailboxEvents().toList().size)
        assertEquals("/v1/mail/events", seen.last().url.encodedPath); assertEquals("Bearer sbmcp_FAKE", seen.last().headers[HttpHeaders.Authorization])
        val off = NativeMailBackend("https://assist.example", "sbmcp_FAKE", brainHttpClient(MockEngine { respond("{}", HttpStatusCode.NotFound, json) }))
        assertEquals(0, off.mailboxEvents().toList().size)
    }

    @Test fun searchConversationMessageAndChangesPaths() = runTest {
        val a = api(body = """{"items":[],"messages":[],"id":"i:p1","cursor":4,"changed":true}""")
        a.search("from:bob invoice", listOf("work"), null); a.conversation("home", "c1"); a.message("home", "i:p1"); a.changes("home", 3)
        assertEquals(listOf("/v1/mail/search", "/v1/mail/conversations/home/c1", "/v1/mail/mailboxes/home/messages/i:p1", "/v1/mail/mailboxes/home/changes"), seen.map { it.url.encodedPath.replace("%3A", ":") })
        assertEquals("from:bob invoice", seen[0].url.parameters["q"]); assertEquals("3", seen[3].url.parameters["cursor"])
    }

    @Test fun theAgentAuditIsOneReadOnlyGetOfTheConversationAndUnknownCodesAreNeverShownRaw() = runTest {
        val got = api(body = """{"audit":{"h.1.7":{"handled":true,"decision":"ignored","reason_code":"automated","reason":"Automatic mail","spam":"clean","trust":"unknown","needs_you":false,"future":1},"h.1.8":{"handled":false,"decision":"unseen"},"h.1.9":{"decision":"brand_new","reason_code":"brand_new_code","trust":"x"}}}""")
            .agentAudit("assistant", "hs.abc")
        val r = seen.single()
        assertEquals(HttpMethod.Get, r.method); assertEquals("/v1/mail/mailboxes/assistant/threads/hs.abc/agent-audit", r.url.encodedPath)
        assertEquals("ignored", got.getValue("h.1.7").shownDecision); assertEquals("automated", got.getValue("h.1.7").shownReason)
        assertEquals("unseen", got.getValue("h.1.8").shownDecision)
        val odd = got.getValue("h.1.9"); assertEquals("received", odd.shownDecision); assertEquals("", odd.shownReason); assertEquals("", odd.shownTrust)
    }

    @Test fun anActionSendsTheIdempotencyKeyAndOnlyTheContractsBody() = runTest {
        val res = api(body = """{"undo_id":"u1","applied":["i:1"],"failed":[{"id":"i:2","code":"mail.provider"}]}""")
            .actions("home", listOf(OutOp(MailOp.ARCHIVE, listOf("i:1", "i:2"))), "o-abc")
        assertEquals(listOf("i:1"), res.applied); assertEquals("mail.provider", res.failed.single().code)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method); assertEquals("/v1/mail/mailboxes/home/actions", r.url.encodedPath)
        assertEquals("o-abc", r.headers["Idempotency-Key"])
        assertEquals("""{"ops":[{"op":"archive","message_ids":["i:1","i:2"]}]}""", bodies.single())
    }

    @Test fun anIdFromTheServerCannotClimbTheUrl() = runTest {
        val a = api()
        for (bad in listOf("..", ".", "a/b", "a b", "", "x?y")) assertFailsWith<MailError> { a.conversation("home", bad) }
        assertFailsWith<MailError> { a.changes("../x", 1) }
        assertFailsWith<MailError> { a.actions("home", listOf(OutOp(MailOp.STAR, listOf("../x"))), "k") }
        assertFailsWith<MailError> { a.actions("home", List(21) { OutOp(MailOp.STAR, listOf("i:$it")) }, "k") }
        assertTrue(seen.isEmpty())
    }

    @Test fun errorsKeepTheServersCodeAndSortIntoRetryOrRefusal() = runTest {
        fun err(status: HttpStatusCode, code: String) = api(status, """{"error":{"code":"$code","message":"m"}}""")
        val cases = listOf(
            Triple(HttpStatusCode.Forbidden, "mail.write_off", MailErrorKind.REFUSED), Triple(HttpStatusCode.Conflict, "mail.scope_needed", MailErrorKind.REFUSED),
            Triple(HttpStatusCode.UnprocessableEntity, "mail.bad_ids", MailErrorKind.REFUSED), Triple(HttpStatusCode.TooManyRequests, "mail.rate", MailErrorKind.RATE),
            Triple(HttpStatusCode.BadGateway, "mail.provider", MailErrorKind.SERVER), Triple(HttpStatusCode.Unauthorized, "auth.token", MailErrorKind.AUTH),
            Triple(HttpStatusCode.NotFound, "mail.mailbox", MailErrorKind.NOT_FOUND),
        )
        for ((status, code, kind) in cases) {
            val e = assertFailsWith<MailError> { err(status, code).actions("home", listOf(OutOp(MailOp.READ, listOf("i:1"))), "k") }
            assertEquals(kind, e.kind, code); assertEquals(code, e.code)
            assertEquals(kind in setOf(MailErrorKind.RATE, MailErrorKind.SERVER), e.retryable, code)
        }
    }

    @Test fun aPageThatIsNotTheMailApiIsAServerErrorNotACrash() = runTest {
        val e = assertFailsWith<MailError> { api(body = "<html>proxy</html>").mailboxes() }
        assertEquals(MailErrorKind.SERVER, e.kind)
    }

    @Test fun canWriteNeedsTheOperatorAndThePersonsSwitch() = runTest {
        val l = api(body = """{"mailboxes":[{"id":"a","write":{"available":true,"enabled":true},"write_enabled":true},{"id":"b","write":{"available":true,"enabled":false},"write_enabled":false},{"id":"c","write":{"available":false},"write_enabled":true}]}""").mailboxes()
        assertEquals(listOf(true, false, false), l.map { it.canWrite })
    }

    // ── the routes of the MVP: folders, the composer card, the assistant, the filter ─────────────────────────

    @Test fun aFolderIsAskedForByItsContainer() = runTest {
        api(body = """{"items":[],"accounts":[]}""").inbox(InboxFilter(accounts = listOf("home"), container = "Sent"), null, 50)
        assertEquals("Sent", seen.single().url.parameters["container"])
        seen.clear(); api(body = """{"items":[],"accounts":[]}""").inbox(InboxFilter(), null, 50)
        assertEquals(null, seen.single().url.parameters["container"], "the Inbox sends no container")
    }

    @Test fun foldersAreReadFromTheMailboxRoute() = runTest {
        val f = api(body = """{"containers":[{"id":"INBOX","name":"Inbox","role":"inbox","unread":3,"total":9}],"views":[]}""").folders("home")
        assertEquals("/v1/mail/mailboxes/home/folders", seen.single().url.encodedPath); assertEquals(3, f.single().unread)
    }

    @Test fun composeAndTheCardSendCarryOnlyTheContractsKeys() = runTest {
        val a = api(body = """{"card_id":"mc_${"a".repeat(32)}","nonce":"n0nce000","card":{"id":"mc_x","subject":"Re: Hi","to":["bob@example.org"]}}""")
        val c = a.compose("home", ComposeMode.REPLY_ALL, "i:1")
        assertEquals("/v1/mail/mailboxes/home/compose", seen.single().url.encodedPath)
        assertEquals("""{"mode":"reply_all","message_id":"i:1"}""", bodies.single()); assertEquals("Re: Hi", c.card.subject)
        a.cardSend(c.cardId, c.nonce, SendMode.DRAFT, "home", CardFields(listOf("bob@example.org"), emptyList(), "Re: Hi", "text", from = "alice@example.org", rev = 2))
        val r = seen.last()
        assertEquals("/v1/mail/cards/${c.cardId}/send", r.url.encodedPath)
        assertEquals("""{"nonce":"n0nce000","mode":"draft","account":"home","fields":{"to":["bob@example.org"],"cc":[],"subject":"Re: Hi","body":"text","from":"alice@example.org","rev":2}}""", bodies.last())
        assertFailsWith<MailError> { a.cardSend("../x", "n", SendMode.NOW, "home", CardFields(emptyList(), emptyList(), "", "")) }
    }

    @Test fun theAssistRouteAndItsErrors() = runTest {
        val r = api(body = """{"text":"Thursday works.","language":"en"}""").assistDraft(AssistRequest("home", AssistMode.REPLY, "i:1", "say Thursday", AssistTone.FRIENDLY))
        assertEquals("/v1/mail/assist/draft", seen.single().url.encodedPath); assertEquals("Thursday works.", r.text)
        val e = assertFailsWith<MailError> { api(HttpStatusCode.ServiceUnavailable, """{"error":{"code":"assist_unavailable","message":"x"}}""").assistDraft(AssistRequest("home", AssistMode.NEW, null, "hello")) }
        assertEquals("mail.assist_unavailable", e.code); assertTrue(e.retryable)
    }

    @Test fun theFilterPolicyPutCarriesOnlyWhatTheAppEdits() = runTest {
        val a = api(body = """{"account_id":"home","mode":"tag_only","notify":"important_only","folders":{"junk":""},"always_notify":[{"kind":"sender","id":"h:ab"}]}""")
        val p = a.setFilterPolicy(FilterPolicy("home", "sort", "none"))
        assertEquals(HttpMethod.Put, seen.single().method); assertEquals("/v1/mail/filter/policy", seen.single().url.encodedPath)
        assertEquals("""{"account_id":"home","mode":"sort","notify":"none"}""", bodies.single()); assertEquals("important_only", p.notify)
        seen.clear(); a.filterPolicy("home"); assertEquals("home", seen.single().url.parameters["account_id"])
        seen.clear(); bodies.clear(); a.filterFeedback("home", "i:1", FilterAction.BLOCK_SENDER)
        assertEquals("/v1/mail/filter/feedback", seen.single().url.encodedPath); assertEquals("""{"account_id":"home","message_id":"i:1","action":"block_sender"}""", bodies.single())
    }

    @Test fun theSignatureIsAPatchOfTheMailboxAndHtmlIsNullWhenThereIsNone() = runTest {
        api().setSignature("home", "Alice")
        assertEquals(HttpMethod.Patch, seen.single().method); assertEquals("/v1/mail/mailboxes/home", seen.single().url.encodedPath); assertEquals("""{"signature":"Alice"}""", bodies.single())
        assertEquals(null, api(HttpStatusCode.NotFound, """{"error":{"code":"mail.no_html"}}""").html("home", "i:1"))
        assertEquals("<p>x</p>", api(body = "<p>x</p>").html("home", "i:1"))
    }
}
