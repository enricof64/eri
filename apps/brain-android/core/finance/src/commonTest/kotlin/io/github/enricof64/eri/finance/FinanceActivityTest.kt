// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FinanceActivityTest {
    private val repo = FinanceDemoSource.repository { 0L }

    private fun <T> ready(r: FinanceLoad<T>): T {
        assertIs<FinanceLoad.Ready<T>>(r)
        return r.data
    }

    @Test fun onlyTheActivityReadsAreInTheContractPaths() {
        for (ok in listOf("cashflow/activities", "cashflow/role-report", "cashflow/activities/12/ledger", "cashflow/activities/12/plan")) assertTrue(FinanceApi.allowed(ok), ok)
        for (bad in listOf("cashflow/activities/x/ledger", "cashflow/activities/12", "cashflow/activities/12/write", "cashflow/activities/12/ledger/x", "cashflow/role-reports", "cashflow/activities/../x", "cashflow/activities/1234567890/plan")) {
            assertFalse(FinanceApi.allowed(bad), bad)
        }
    }

    @Test fun theDemoActivityHasBooksAPlanAndAReport() = runTest {
        val list = ready(repo.activities()).activities
        assertEquals(1, list.size)
        assertEquals("rental", list[0].kind)
        val ledger = ready(repo.activityLedger(1))
        assertEquals(6, ledger.months.size)
        assertEquals(86000L, ledger.months[0].net)
        assertEquals(460000L, ledger.years.last().net)
        val plan = ready(repo.activityPlan(1))
        assertEquals(37500L, plan.forecast.avgNet)
        assertEquals(531875L, plan.forecast.months.last().free)
        assertEquals(10000L, plan.reserves.categories.single { it.lumpy }.perMonth)
        val report = ready(repo.roleReport())
        assertEquals("2026-12", report.month)
        assertTrue(report.roles.any { it.role == "side_activity" })
    }

    @Test fun aFigureTheServerDidNotGiveStaysNull() {
        val m = io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(LedgerMonth.serializer(), """{"month":"2026-12","income_cents":5}""")
        assertEquals(5L, m.income)
        assertNull(m.cost)
        assertNull(m.net)
    }

    @Test fun theControllerReadsTheFirstActivityAndOnlyItsOwnPartsOnSwitching() = runTest {
        val reads = mutableListOf<String>()
        val demo = FinanceDemoSource()
        val counting = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String { reads += path; return demo.fetch(path, query) }
        }
        val c = ActivityController(FinanceRepository(counting, "alice") { 0L }, this)
        c.start(); c.start()
        advanceUntilIdle()
        assertEquals(1, c.state.value.selected)
        assertEquals("Flat by the park", c.state.value.current?.label)
        assertIs<FinanceLoad.Ready<ActivityLedger>>(c.state.value.ledger)
        assertIs<FinanceLoad.Ready<ActivityPlan>>(c.state.value.plan)
        assertIs<FinanceLoad.Ready<RoleReport>>(c.state.value.report)
        assertEquals(1, reads.count { it == "cashflow/activities" })
        c.select(1)                                                  // already chosen: no read
        advanceUntilIdle()
        assertEquals(1, reads.count { it == "cashflow/activities/1/ledger" })
    }

    @Test fun aServerWithoutTheRoutesHidesThePartsInsteadOfFailing() = runTest {
        val gone = object : FinanceSource {
            override suspend fun fetch(path: String, query: Map<String, String>): String = throw FinanceException(FinanceFailure.NOT_FOUND, "finance.not_found", "gone")
        }
        val c = ActivityController(FinanceRepository(gone, "alice") { 0L }, this)
        c.start(); advanceUntilIdle()
        assertTrue(c.state.value.list.isHidden())
        assertTrue(c.state.value.report.isHidden())
        assertNull(c.state.value.selected)
    }
}
