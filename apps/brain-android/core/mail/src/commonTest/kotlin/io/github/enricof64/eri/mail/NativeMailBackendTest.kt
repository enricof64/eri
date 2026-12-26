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

    @Test fun searchConversationMessageAndChangesPaths() = runTest {
        val a = api(body = """{"items":[],"messages":[],"id":"i:p1","cursor":4,"changed":true}""")
        a.search("from:bob invoice", listOf("work"), null); a.conversation("home", "c1"); a.message("home", "i:p1"); a.changes("home", 3)
        assertEquals(listOf("/v1/mail/search", "/v1/mail/conversations/home/c1", "/v1/mail/mailboxes/home/messages/i:p1", "/v1/mail/mailboxes/home/changes"), seen.map { it.url.encodedPath.replace("%3A", ":") })
        assertEquals("from:bob invoice", seen[0].url.parameters["q"]); assertEquals("3", seen[3].url.parameters["cursor"])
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
}
