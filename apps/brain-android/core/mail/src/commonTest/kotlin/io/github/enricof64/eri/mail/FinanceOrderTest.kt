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

/** «Send to the Finance agent»: the wire, the feature switch and the states of the sender. Invented data only. */
class FinanceOrderTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, HttpStatusCode.OK, json) }))

    @Test fun theStateIsReadWithGetAndTheOrderIsSentWithPostOnTheMessage() = runTest {
        val a = api("""{"state":"pending","summary":"BUY 25 Atlas World ETF","approval_id":"ap-1"}""")
        val read = a.financeOrder("home", "m1", send = false)!!
        assertEquals(HttpMethod.Get, seen[0].method); assertEquals("/v1/mail/mailboxes/home/messages/m1/ai/finance-order", seen[0].url.encodedPath)
        assertEquals("pending", read.state); assertEquals("ap-1", read.approvalId)
        a.financeOrder("home", "m1", send = true)
        assertEquals(HttpMethod.Post, seen[1].method); assertEquals("{}", bodies[1])
    }

    @Test fun unknownKeysAndMissingOnesAreTolerated() = runTest {
        val a = api("""{"state":"needs_info","missing":["account"],"choices":["Main","Second"],"future_key":1}""").financeOrder("home", "m1", send = true)!!
        assertEquals(listOf("account"), a.missing); assertEquals(listOf("Main", "Second"), a.choices); assertEquals("", a.summary)
    }

    @Test fun theSwitchIsReadFromTheFeaturesAndDefaultsToOff() = runTest {
        assertTrue(api("""{"replies":false,"finance_order":true}""").aiFeatures().financeOrder)
        assertFalse(api("""{"replies":true}""").aiFeatures().financeOrder)
        val b = FakeMailBackend({ 1L })
        assertFalse(MailRepository(b, MemoryMailCache(), { 1L }).features().aiFinanceOrder)
        b.aiFeaturesAnswer = AiFeatures(financeOrder = true)
        assertTrue(MailRepository(b, MemoryMailCache(), { 1L }).features().aiFinanceOrder)
    }

    private val b = FakeMailBackend({ 1_798_000_000_000L })

    @Test fun nothingIsSentUntilThePersonTapsAndAPeekOnlyReads() = runTest {
        val s = FinanceOrderSender(b, this, "home")
        s.peek("m1"); advanceUntilIdle()
        assertEquals(listOf("read:m1"), b.financeOrderCalls); assertTrue(s.state.value.isEmpty())        // «none» is not kept: the menu stays as it was
        s.send("m1"); advanceUntilIdle()
        assertEquals(listOf("read:m1", "send:m1"), b.financeOrderCalls)
        val ui = assertIs<FinanceOrderUi.Answer>(s.state.value["m1"]); assertEquals("pending", ui.state); assertEquals("BUY 25 Atlas World ETF", ui.summary)
    }

    @Test fun aMessageSentBeforeShowsItsStateWithoutAskingAModel() = runTest {
        b.financeOrderSent = true
        val s = FinanceOrderSender(b, this, "home")
        s.peek("m1"); advanceUntilIdle()
        assertEquals(listOf("read:m1"), b.financeOrderCalls); assertEquals("pending", assertIs<FinanceOrderUi.Answer>(s.state.value["m1"]).state)
        b.financeOrderAnswer = FinanceOrderAnswer("recorded", summary = "BUY 25 Atlas World ETF")
        s.refresh("m1"); advanceUntilIdle()
        assertEquals("recorded", assertIs<FinanceOrderUi.Answer>(s.state.value["m1"]).state)
    }

    @Test fun aSecondTapWhileSendingDoesNotSendAgainAndAFailureIsShownNotHidden() = runTest {
        val s = FinanceOrderSender(b, this, "home")
        s.send("m1"); s.send("m1"); advanceUntilIdle()
        assertEquals(1, b.financeOrderCalls.count { it == "send:m1" })
        b.offline = true
        s.send("m2"); advanceUntilIdle()
        assertIs<FinanceOrderUi.Failed>(s.state.value["m2"])
    }

    @Test fun needsInfoKeepsWhatIsMissing() = runTest {
        b.financeOrderAnswer = FinanceOrderAnswer("needs_info", missing = listOf("date"), choices = listOf("Main"))
        val s = FinanceOrderSender(b, this, "home")
        s.send("m1"); advanceUntilIdle()
        val ui = assertIs<FinanceOrderUi.Answer>(s.state.value["m1"]); assertEquals(listOf("date"), ui.missing); assertEquals(listOf("Main"), ui.choices)
    }
}
