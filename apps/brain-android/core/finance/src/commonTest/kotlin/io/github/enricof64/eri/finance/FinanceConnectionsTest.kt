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

/** The Connections page: the model, the controller's card flow over a scripted source, and the HTTP client's whitelist. Invented data only. */
class FinanceConnectionsTest {
    private val id = "ab".repeat(16)

    /** The demo connections plus a scripted card: [statuses] are what the approval answers on each poll; [refuse] makes the post fail like the server's 409. */
    private class Script(
        var statuses: MutableList<String> = mutableListOf("executed"),
        var summary: String = "Synced: 3 new movement(s), 2 bank request(s).",
        var refuse: FinanceException? = null,
        var address: String = "https://bank.example/consent?s=1",
    ) : FinanceSource {
        val posts = mutableListOf<Pair<String, JsonObject>>()
        var polls = 0
        var reads = 0
        var addressReads = 0
        private val demo = FinanceDemoSource()
        override suspend fun fetch(path: String, query: Map<String, String>): String { if (path == "native/connections") reads++; return demo.fetch(path, query) }
        override suspend fun card(path: String, body: JsonObject): String {
            refuse?.let { throw it }
            posts += path to body
            return """{"status":"approval_pending","approval_id":"${"ab".repeat(16)}"}"""
        }
        override suspend fun approval(id: String): String {
            polls++
            val s = if (statuses.size > 1) statuses.removeAt(0) else statuses[0]
            return """{"status":"$s","summary":"${if (s == "executed") summary else ""}"}"""
        }
        override suspend fun linkAddress(approvalId: String): String { addressReads++; return """{"url":"$address"}""" }
    }

    private fun repo(s: FinanceSource) = FinanceRepository(s, "alice") { 0L }

    private suspend fun connections(s: FinanceSource): ConnectionsView = (repo(s).connections() as FinanceLoad.Ready).data

    @Test fun theModelReadsTheStateInCodesAndKeepsOnlyAMaskedTail() = runTest {
        val v = connections(Script())
        assertEquals(2, v.connections.size)
        val a = v.connections[0]
        val b = v.connections[1]
        assertEquals("enable_banking", a.provider)
        assertEquals("ok", a.consent.state)
        assertTrue(a.sync.can && a.budget!!.remaining == 3 && !a.renewable && !a.stale)
        assertEquals("•••• 1234", a.accounts[0].mask)
        assertEquals("powens", b.provider)
        assertEquals("expiring", b.consent.state)
        assertTrue(b.renewable && b.canRenew && b.stale && !b.sync.can)
        assertEquals("daily_budget", b.sync.code)
        assertEquals("provider_error", b.lastError!!.code)
        assertEquals(0, b.budget!!.remaining)
        assertEquals(1, v.withoutFeed)
        assertTrue(v.connections.none { it.accounts.any { x -> x.mask.contains(Regex("[0-9]{5,}")) } })
    }

    @Test fun aConnectionWithoutACountryCannotBeRenewedByTheApp() {
        val c = BankConnection(ref = "0123456789ab", institutionId = "x:y", country = "", consent = ConnectionConsent(state = "expired"))
        assertTrue(c.renewable)
        assertFalse(c.canRenew)
    }

    @Test fun syncNowPostsTheAccountWaitsForThePhoneThenReloadsTheState() = runTest {
        val s = Script(statuses = mutableListOf("pending", "pending", "executed"))
        val c = ConnectionsController(repo(s), this) {}
        c.start(); advanceUntilIdle()
        c.syncNow("demo-1", "Example Bank")
        assertIs<ConnectionAction.Waiting>(c.state.value.action)
        assertTrue(c.state.value.busy)
        advanceUntilIdle()
        assertEquals("sync", s.posts.single().first)
        assertEquals("""{"account":"demo-1"}""", s.posts.single().second.toString())
        assertEquals(3, s.polls)
        val f = c.state.value.action as ConnectionAction.Finished
        assertEquals("sync", f.kind)
        assertEquals("Example Bank", f.bank)
        val done = f.outcome as ConnectionOutcome.Done
        assertTrue(done.detail.contains("3 new movement"))
        assertNull(done.openUrl)
        assertEquals(2, s.reads)                                           // the state is read again after the card ran
        assertFalse(c.state.value.busy)
    }

    @Test fun syncAllSendsAnEmptyAccount() = runTest {
        val s = Script()
        val c = ConnectionsController(repo(s), this) {}
        c.syncNow(); advanceUntilIdle()
        assertEquals("""{"account":""}""", s.posts.single().second.toString())
    }

    @Test fun aRefusalBeforeTheCardIsShownAsItIsAndNoApprovalIsPolled() = runTest {
        val why = "Not synced, and no bank call was made: Example Bank: today's bank call allowance for this account is used up."
        val s = Script(refuse = FinanceException(FinanceFailure.SERVER, "finance.sync_deferred", "finance request failed (409)", status = 409, detail = why))
        val c = ConnectionsController(repo(s), this) {}
        c.syncNow("demo-1", "Example Bank"); advanceUntilIdle()
        val o = (c.state.value.action as ConnectionAction.Finished).outcome
        assertEquals(ConnectionOutcome.Refused(why), o)
        assertEquals(0, s.polls)
        assertTrue(s.posts.isEmpty())
    }

    @Test fun aDeclinedExpiredOrFailedCardIsNeverShownAsDone() = runTest {
        for (status in listOf("denied", "expired", "failed", "cancelled")) {
            val s = Script(statuses = mutableListOf(status))
            val c = ConnectionsController(repo(s), this) {}
            c.start(); advanceUntilIdle()
            c.syncNow("demo-1", "Example Bank"); advanceUntilIdle()
            val o = (c.state.value.action as ConnectionAction.Finished).outcome
            assertIs<ConnectionOutcome.NotDone>(o, status)
            assertEquals(status, o.status)
            assertEquals(1, s.reads, "no reload after a refusal: $status")
        }
    }

    @Test fun renewStartsTheLinkAgainWithTheSameProviderAndBankThenReadsTheAddressOnce() = runTest {
        val s = Script(summary = "Ready: Link a bank: Sample Credit")
        val c = ConnectionsController(repo(s), this) {}
        c.start(); advanceUntilIdle()
        val sample = (c.state.value.view as FinanceLoad.Ready).data.connections[1]
        c.renew(sample); advanceUntilIdle()
        val (path, body) = s.posts.single()
        assertEquals("link/start", path)
        assertEquals("""{"institution_id":"FR:sample-credit","country":"FR","provider":"powens"}""", body.toString())
        val done = (c.state.value.action as ConnectionAction.Finished).outcome as ConnectionOutcome.Done
        assertEquals("https://bank.example/consent?s=1", done.openUrl)
        assertEquals(1, s.addressReads)
    }

    @Test fun anAddressThatIsNotHttpsIsDropped() = runTest {
        val s = Script(address = "javascript:alert(1)")
        val c = ConnectionsController(repo(s), this) {}
        c.start(); advanceUntilIdle()
        c.renew((c.state.value.view as FinanceLoad.Ready).data.connections[1]); advanceUntilIdle()
        assertNull(((c.state.value.action as ConnectionAction.Finished).outcome as ConnectionOutcome.Done).openUrl)
    }

    @Test fun renewWithoutACountryOrWhileBusySendsNothing() = runTest {
        val s = Script(statuses = mutableListOf("pending"))
        val c = ConnectionsController(repo(s), this) {}
        c.renew(BankConnection(ref = "0123456789ab", consent = ConnectionConsent(state = "expired")))
        advanceUntilIdle()
        assertTrue(s.posts.isEmpty())
        c.syncNow("demo-1", "Example Bank")
        c.syncNow("demo-1", "Example Bank")                                  // busy (the first still waits for the phone): the second request is not sent
        advanceUntilIdle()
        assertEquals(1, s.posts.size)
        c.stopWaiting(); advanceUntilIdle()
        assertEquals(ConnectionAction.Idle, c.state.value.action)
    }

    @Test fun removeSendsTheOpaqueHandleOnly() = runTest {
        val s = Script(summary = "Removed: the bank feed is stopped; 1 account(s) and their movements stay.")
        val c = ConnectionsController(repo(s), this) {}
        c.start(); advanceUntilIdle()
        c.remove((c.state.value.view as FinanceLoad.Ready).data.connections[0]); advanceUntilIdle()
        assertEquals("connections/remove", s.posts.single().first)
        assertEquals("""{"ref":"a1b2c3d4e5f6"}""", s.posts.single().second.toString())
    }

    @Test fun anOldServerWithoutTheRouteLeavesThePageUnavailableNotBroken() = runTest {
        val off = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "x", status = 404)
        }
        val c = ConnectionsController(repo(off), this) {}
        c.start(); advanceUntilIdle()
        assertEquals(FinanceReason.NOT_FOUND, (c.state.value.view as FinanceLoad.Unavailable).reason)
    }

    // ── the HTTP client ────────────────────────────────────────────────────────

    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String = "{}") =
        FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, status, json) }))

    @Test fun theCardPathsAreFixedAndTheBodyIsPostedWithTheToken() = runTest {
        val body = kotlinx.serialization.json.buildJsonObject { put("account", kotlinx.serialization.json.JsonPrimitive("a1")) }
        api(HttpStatusCode.Accepted, """{"status":"approval_pending","approval_id":"$id"}""").card("sync", body)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/finance/view/sync", r.url.encodedPath)
        assertEquals("Bearer sbmcp_t", r.headers[HttpHeaders.Authorization])
        assertEquals("""{"account":"a1"}""", (r.body as TextContent).text)
        for (bad in listOf("accounts", "plan/write", "statement", "link/complete", "sync/check", "../sync", "")) assertFailsWith<FinanceException>(bad) { api().card(bad, body) }
        assertEquals(1, seen.size)
    }

    @Test fun anApprovalIdMustBe32HexCharactersAndTheReadIsTheAppsOwn() = runTest {
        api().approval(id)
        assertEquals("/v1/app/approvals/$id", seen.single().url.encodedPath)
        api().linkAddress(id)
        assertEquals("/v1/finance/view/link/$id", seen.last().url.encodedPath)
        for (bad in listOf("", "xyz", "../x", id + "0")) {
            assertFailsWith<FinanceException> { api().approval(bad) }
            assertFailsWith<FinanceException> { api().linkAddress(bad) }
        }
        assertEquals(2, seen.size)
    }

    @Test fun theServersWordsOfA409ReachTheController() = runTest {
        val e = assertFailsWith<FinanceException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"finance.sync_deferred","message":"Not synced, and no bank call was made: used up."}}""")
                .card("sync", JsonObject(emptyMap()))
        }
        assertEquals(409, e.status)
        assertEquals("Not synced, and no bank call was made: used up.", e.detail)
        assertTrue(FinanceApi.allowed("native/connections"))
        assertFalse(FinanceApi.allowed("native/connections/remove"))
    }

    @Test fun theDemoCanDoTheWholeFlowWithoutAServer() = runTest {
        val c = ConnectionsController(FinanceDemoSource.repository { 0L }, this) {}
        c.start(); advanceUntilIdle()
        assertEquals(2, (c.state.value.view as FinanceLoad.Ready).data.connections.size)
        c.syncNow("demo-1", "Example Bank"); advanceUntilIdle()
        assertIs<ConnectionOutcome.Done>((c.state.value.action as ConnectionAction.Finished).outcome)
        c.renew((c.state.value.view as FinanceLoad.Ready).data.connections[1]); advanceUntilIdle()
        assertEquals("https://bank.example/consent?demo=1", (((c.state.value.action as ConnectionAction.Finished).outcome) as ConnectionOutcome.Done).openUrl)
    }
}
