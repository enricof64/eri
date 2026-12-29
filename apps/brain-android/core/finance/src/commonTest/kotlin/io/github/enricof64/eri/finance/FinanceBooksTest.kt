// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.content.TextContent
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The «Categories» screen: the model, the two-step edit over a scripted source, the controller, and the HTTP client's whitelist. Invented data only. */
class FinanceBooksTest {
    /** The demo list, with the calls recorded; [failWrite] makes the write fail like the server would. */
    private class Script(var failWrite: FinanceException? = null, var read: String? = null) : FinanceSource {
        val calls = mutableListOf<Triple<Boolean, String, JsonObject>>()
        var reads = 0
        private val demo = FinanceDemoSource()
        override suspend fun fetch(path: String, query: Map<String, String>): String {
            if (path == "books/classification") { reads++; read?.let { return it } }
            return demo.fetch(path, query)
        }
        override suspend fun booksCall(write: Boolean, operation: String, args: JsonObject): String {
            calls += Triple(write, operation, args)
            if (write) failWrite?.let { throw it }
            return demo.booksCall(write, operation, args)
        }
    }

    private fun repo(s: FinanceSource) = FinanceRepository(s, "alice") { 0L }

    @Test fun theModelReadsTheQueueAndTheAutomaticRows() = runTest {
        val v = (repo(Script()).classification() as FinanceLoad.Ready).data
        assertTrue(v.rulesOn)
        assertEquals(3, v.queue.size)
        assertEquals("Nova Market", v.queue[0].merchant)
        assertEquals(-2399L, v.queue[0].cents)
        assertEquals(1, v.autoApplied.size)
        assertTrue(v.learning.on)
    }

    @Test fun everyEditBuildsExactlyTheKeysTheValidatorAccepts() {
        assertEquals("""{"days":90,"use_model":false}""", ClassifyEdit.Run().toArgs().toString())
        assertEquals("classify_run", ClassifyEdit.Run().operation)
        for ((e, op) in listOf(
            ClassifyEdit.Accept("t1") to "suggestion_accept", ClassifyEdit.Dismiss("t1") to "suggestion_reject",
            ClassifyEdit.Keep("t1") to "auto_keep", ClassifyEdit.Undo("t1") to "auto_undo",
        )) {
            assertEquals(op, e.operation)
            assertEquals("""{"tx_id":"t1"}""", e.toArgs().toString())
            assertTrue(e.operation in FinanceApi.BOOKS_OPS)
        }
    }

    @Test fun anEditIsPreparedFirstAndWrittenWithTheFrozenRevision() = runTest {
        val s = Script()
        assertIs<EditResult.Ok<Unit>>(repo(s).booksEdit(ClassifyEdit.Accept("demo-tx-01")))
        assertEquals(listOf(false, true), s.calls.map { it.first })
        assertNull(s.calls[0].third["rev"])
        assertEquals("demo-rev", s.calls[1].third["rev"]?.toString()?.trim('"'))
        assertEquals("demo-tx-01", s.calls[1].third["tx_id"]?.toString()?.trim('"'))
    }

    @Test fun theControllerAcceptsAndReadsTheListAgain() = runTest {
        val s = Script()
        val c = ClassifyController(repo(s), this)
        c.start(); advanceUntilIdle()
        c.accept("demo-tx-01"); advanceUntilIdle()
        val ui = c.state.value
        assertEquals(ClassifyDone.ACCEPTED, ui.done)
        assertFalse(ui.busy)
        assertEquals(listOf("demo-tx-02", "demo-tx-03"), (ui.view as FinanceLoad.Ready).data.queue.map { it.txId })
        c.undo("demo-tx-04"); advanceUntilIdle()
        assertTrue((c.state.value.view as FinanceLoad.Ready).data.autoApplied.isEmpty())
        c.run(); advanceUntilIdle()
        assertEquals(ClassifyDone.RAN, c.state.value.done)
    }

    @Test fun aStaleWriteReadsTheListAgainAndSaysSo() = runTest {
        val s = Script(failWrite = FinanceException(FinanceFailure.SERVER, "finance.provider_error", "x", status = 502, detail = "the data changed since the request"))
        val c = ClassifyController(repo(s), this)
        c.start(); advanceUntilIdle()
        val before = s.reads
        c.dismiss("demo-tx-02"); advanceUntilIdle()
        assertEquals(EditFailure.Stale, c.state.value.failure)
        assertEquals(before + 1, s.reads)
        assertFalse(c.state.value.busy)
    }

    @Test fun aServerWithTheBooksOffHidesTheScreen() = runTest {
        val src = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "x", status = 404)
        }
        val c = ClassifyController(repo(src), this)
        c.start(); advanceUntilIdle()
        assertTrue(c.state.value.view.isHidden())
    }

    @Test fun aBodyOfAnOlderServerWithFewerFieldsStillReads() = runTest {
        val s = Script(read = """{"rules_on":true,"queue":[{"tx_id":"a1","category":"Gifts"}]}""")
        val v = (repo(s).classification() as FinanceLoad.Ready).data
        assertEquals("a1", v.queue.single().txId)
        assertNull(v.queue.single().cents)
        assertFalse(v.learning.on)
    }

    // ── the HTTP client ──

    private val seen = mutableListOf<HttpRequestData>()
    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = """{"rev":"r1"}""") =
        FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, headersOf(HttpHeaders.ContentType, "application/json")) }))

    @Test fun theBooksCallsGoToTheTwoRoutesWithOnlyOperationAndArgs() = runTest {
        api().booksCall(false, "auto_keep", ClassifyEdit.Keep("t1").toArgs())
        api().booksCall(true, "auto_keep", ClassifyEdit.Keep("t1").toArgs())
        assertEquals(listOf("/v1/finance/view/books/prepare", "/v1/finance/view/books/write"), seen.map { it.url.encodedPath })
        assertTrue(seen.all { it.method == HttpMethod.Post && it.headers[HttpHeaders.Authorization] == "Bearer sbmcp_t" })
        assertEquals("""{"operation":"auto_keep","args":{"tx_id":"t1"}}""", (seen[0].body as TextContent).text)
    }

    @Test fun onlyTheClassificationOperationsLeaveThePhone() = runTest {
        for (bad in listOf("account_create", "category_set", "attribution_set", "security_link", "")) assertFailsWith<FinanceException>(bad) { api().booksCall(true, bad, JsonObject(emptyMap())) }
        assertTrue(seen.isEmpty())
    }

    @Test fun theReadIsAnAllowedPathAndItsNeighboursAreNot() {
        assertTrue(FinanceApi.allowed("books/classification"))
        for (bad in listOf("books/prepare", "books/write", "books", "books/accounts", "books/classification/x")) assertFalse(FinanceApi.allowed(bad), bad)
    }
}
