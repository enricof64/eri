// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The «Taxes» screen: the model, the states without a figure, the year controller and the HTTP client. Invented data only. */
class FinanceTaxTest {
    private class Script(var read: String? = null, var fail: FinanceException? = null) : FinanceSource {
        val years = mutableListOf<String?>()
        private val demo = FinanceDemoSource()
        override suspend fun fetch(path: String, query: Map<String, String>): String {
            if (path == "cashflow/tax") {
                years += query["year"]
                fail?.let { throw it }
                read?.let { return it }
            }
            return demo.fetch(path, query)
        }
    }

    private fun repo(s: FinanceSource) = FinanceRepository(s, "alice") { 0L }

    @Test fun theDemoEstimateReadsWithItsRangeItsReserveAndItsCredits() = runTest {
        val t = (repo(Script()).taxEstimate() as FinanceLoad.Ready).data
        assertTrue(t.hasFigure)
        assertEquals(FinanceDemoTax.YEAR, t.taxYear)
        assertEquals("IT", t.profile?.country)
        assertEquals("estimate, not tax advice", t.disclaimer)
        val l = t.liability!!; val b = t.balance!!
        assertTrue(l.low <= l.expected && l.expected <= l.high)
        assertTrue(b.low <= b.expected && b.expected <= b.high)
        assertEquals("refund", t.advance?.direction)
        assertEquals(t.advance!!.dueCents - t.advance!!.advancedCents, t.advance!!.differenceCents)
        assertEquals(1, t.credits.size)
        assertEquals(2, t.items.size)
        assertEquals(listOf("confirmed", "proposed"), t.items.map { it.state })
        assertEquals("shipped", t.pack?.origin)
    }

    @Test fun aStateWithoutAFigureCarriesNoFigure() = runTest {
        for (state in listOf("needs_profile", "needs_partner_consent", "no_pack", "refused", "unavailable")) {
            val s = Script(read = """{"state":"$state","tax_year":2026,"estimate":true,"disclaimer":"estimate, not tax advice","message":"words"}""")
            val t = (repo(s).taxEstimate() as FinanceLoad.Ready).data
            assertFalse(t.hasFigure, state)
            assertNull(t.liability, state)
        }
    }

    @Test fun anOkBodyWithoutTheRangeIsNotAFigure() = runTest {
        val t = (repo(Script(read = """{"state":"ok","tax_year":2026}""")).taxEstimate() as FinanceLoad.Ready).data
        assertFalse(t.hasFigure)
    }

    @Test fun aBodyOfAnUnknownStateReadsAsNothingToShowButStillReads() = runTest {
        val t = (repo(Script(read = """{"state":"from_the_future","extra":{"a":1}}""")).taxEstimate() as FinanceLoad.Ready).data
        assertFalse(t.hasFigure)
    }

    @Test fun theModuleOffIsHidden() = runTest {
        val s = Script(fail = FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "x", status = 404))
        val c = TaxController(repo(s), this)
        c.start(); advanceUntilIdle()
        assertTrue(c.state.value.view.isHidden())
    }

    @Test fun theControllerAsksForTheServersYearFirstThenMovesByOne() = runTest {
        val s = Script()
        val c = TaxController(repo(s), this)
        c.start(); advanceUntilIdle()
        assertEquals(FinanceDemoTax.YEAR, c.state.value.year)
        c.shiftYear(-1); advanceUntilIdle()
        assertEquals(FinanceDemoTax.YEAR - 1, c.state.value.year)
        assertEquals((FinanceDemoTax.YEAR - 1), (c.state.value.view as FinanceLoad.Ready).data.taxYear)
        assertEquals(listOf(null, (FinanceDemoTax.YEAR - 1).toString()), s.years)
    }

    @Test fun theYearCannotLeaveTheServersRange() = runTest {
        val s = Script(read = """{"state":"needs_profile","tax_year":2000}""")
        val c = TaxController(repo(s), this)
        c.start(); advanceUntilIdle()
        c.shiftYear(-1); advanceUntilIdle()
        assertEquals(2000, c.state.value.year)
        assertEquals(1, s.years.size)
    }

    // ── the HTTP client ──

    private val seen = mutableListOf<HttpRequestData>()
    private fun api() =
        FinanceApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(FinanceDemoTax.body(0), HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")) }))

    @Test fun theEstimateIsOneGetWithTheYear() = runTest {
        val r = FinanceRepository(api(), "alice") { 0L }
        assertTrue(r.taxEstimate(2025) is FinanceLoad.Ready)
        val q = seen.single()
        assertEquals(HttpMethod.Get, q.method)
        assertEquals("/v1/finance/view/cashflow/tax", q.url.encodedPath)
        assertEquals("2025", q.url.parameters["year"])
    }

    @Test fun onlyTheEstimateIsReadable() = runTest {
        assertTrue(FinanceApi.allowed("cashflow/tax"))
        for (bad in listOf("cashflow/tax/candidates", "cashflow/tax/prepare", "cashflow/tax/write", "cashflow/tax/", "cashflow/taxes", "tax")) assertFalse(FinanceApi.allowed(bad), bad)
        assertFailsWith<FinanceException> { api().planCall(true, "tax_item_set", JsonObject(emptyMap())) }
        assertTrue(seen.isEmpty())
    }
}
