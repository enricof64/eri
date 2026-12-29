// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FinanceControllersTest {
    /** The demo source that remembers every read (path and query). */
    private class Counting : FinanceSource {
        val reads = mutableListOf<String>()
        private val demo = FinanceDemoSource()
        override suspend fun fetch(path: String, query: Map<String, String>): String {
            reads += path + query.entries.filter { it.value.isNotEmpty() }.sortedBy { it.key }.joinToString("&", "?") { it.key + "=" + it.value }
            return demo.fetch(path, query)
        }
        fun count(prefix: String) = reads.count { it.startsWith(prefix) }
    }

    private val source = Counting()
    private val repo = FinanceRepository(source, "alice") { 0L }

    // ── Today ───────────────────────────────────────────────────────────────

    @Test fun todayLoadsTheOverviewOnceAndTheViewSwitchNeedsNoRead() = runTest {
        val c = TodayController(repo, this)
        c.start(); c.start()
        advanceUntilIdle()
        assertIs<FinanceLoad.Ready<Overview>>(c.state.value.overview)
        assertEquals(229000.0, c.state.value.headline!!.value)               // "net" is the default view
        c.setView("financial")
        assertEquals(20000.0, c.state.value.headline!!.value)
        c.setView("total")
        assertEquals(337000.0, c.state.value.headline!!.value)
        c.setView("nonsense")
        assertEquals("total", c.state.value.view)
        advanceUntilIdle()
        assertEquals(1, source.count("overview"))
    }

    @Test fun todayChangesPeriodAndIgnoresAnUnknownOne() = runTest {
        val c = TodayController(repo, this)
        c.start(); advanceUntilIdle()
        c.setPeriod("2W")
        c.setPeriod("1M")                                                    // already the period: no read
        advanceUntilIdle()
        assertEquals(1, source.count("overview"))
        c.setPeriod("3M")
        assertIs<FinanceLoad.Loading>(c.state.value.overview)
        advanceUntilIdle()
        assertEquals("3M", c.state.value.period)
        assertTrue(source.reads.any { it == "overview?period=3M" })
        assertIs<FinanceLoad.Ready<Overview>>(c.state.value.overview)
    }

    @Test fun todayReloadReadsAgain() = runTest {
        val c = TodayController(repo, this)
        c.start(); advanceUntilIdle()
        c.reload(); advanceUntilIdle()
        assertEquals(2, source.count("overview"))
    }

    // ── Portfolio ───────────────────────────────────────────────────────────

    @Test fun portfolioLoadsAccountsAndAllocation() = runTest {
        val c = PortfolioController(repo, this)
        c.start(); advanceUntilIdle()
        val s = c.state.value
        assertIs<FinanceLoad.Ready<Accounts>>(s.accounts)
        assertIs<FinanceLoad.Ready<Allocation>>(s.allocation)
        assertNull(s.detail)
        c.setDimension("sector"); advanceUntilIdle()
        assertTrue(source.reads.contains("allocation?dimension=sector"))
    }

    @Test fun onlyInvestmentAndBankAccountsOpenADetail() = runTest {
        val c = PortfolioController(repo, this)
        c.start(); advanceUntilIdle()
        val accounts = (c.state.value.accounts as FinanceLoad.Ready<Accounts>).data.accounts
        c.open(accounts.first { it.kind == "loan" })
        assertNull(c.state.value.detail)
        c.open(accounts.first { it.kind == "investment" })
        assertEquals("investment", c.state.value.detail!!.kind)
        advanceUntilIdle()
        assertIs<FinanceLoad.Ready<InvestmentAccount>>(c.state.value.detail!!.investment)
        c.setPeriod("1Y"); advanceUntilIdle()
        assertTrue(source.reads.any { it.startsWith("accounts/a-pea/investment?period=1Y") })
        c.close()
        assertNull(c.state.value.detail)
    }

    @Test fun theBankSearchReadsWithTheFilter() = runTest {
        val c = PortfolioController(repo, this)
        c.start(); advanceUntilIdle()
        val bank = (c.state.value.accounts as FinanceLoad.Ready<Accounts>).data.accounts.first { it.kind == "bank" }
        c.open(bank); advanceUntilIdle()
        assertIs<FinanceLoad.Ready<BankAccount>>(c.state.value.detail!!.bank)
        c.setFilter(BankFilter(q = "super", direction = "out")); advanceUntilIdle()
        assertTrue(source.reads.any { it.contains("/bank?") && it.contains("direction=out") && it.contains("q=super") })
        c.setPeriod("1Y")                                                    // not an investment account: ignored
        assertEquals("ALL", c.state.value.detail!!.period)
    }

    // ── Budget ──────────────────────────────────────────────────────────────

    @Test fun budgetReadsOnlyWhatTheOpenTabNeeds() = runTest {
        val c = BudgetController(repo, this)
        c.start(); advanceUntilIdle()
        assertEquals(1, source.count("budget"))
        assertEquals(1, source.count("cashflow"))
        assertEquals(0, source.count("categories") + source.count("sankey") + source.count("recurring"))
        c.setTab(BudgetTab.CATEGORIES); advanceUntilIdle()
        c.setTab(BudgetTab.FLOWS); advanceUntilIdle()
        c.setTab(BudgetTab.RECURRING); advanceUntilIdle()
        c.setTab(BudgetTab.CATEGORIES); advanceUntilIdle()                   // already loaded
        assertEquals(1, source.count("categories"))
        assertEquals(1, source.count("sankey"))
        assertEquals(1, source.count("recurring"))
        assertIs<FinanceLoad.Ready<Sankey>>(c.state.value.sankey)
    }

    @Test fun aMonthReadsTheWholeMonthAndDrillDownIsPureState() = runTest {
        val c = BudgetController(repo, this)
        c.setTab(BudgetTab.CATEGORIES); advanceUntilIdle()
        c.setMonth("2026-02"); advanceUntilIdle()
        assertTrue(source.reads.any { it == "categories?al=2026-02-28&dal=2026-02-01" }, source.reads.toString())
        c.openCategory("Groceries")
        assertEquals("Groceries", c.state.value.category)
        c.setTab(BudgetTab.OVERVIEW)
        assertNull(c.state.value.category)
        advanceUntilIdle()
        assertTrue(source.reads.any { it == "budget?month=2026-02" })
    }

    @Test fun openingACategoryReadsItsExpensesFromTheBankAccountsAndClosingDropsThem() = runTest {
        val c = BudgetController(repo, this)
        c.setTab(BudgetTab.CATEGORIES); advanceUntilIdle()
        c.openCategory("Groceries"); advanceUntilIdle()
        assertTrue(source.reads.any { it.startsWith("accounts/") && it.contains("/bank?") && it.contains("category=Groceries") && it.contains("direction=out") }, source.reads.toString())
        val d = c.state.value.drill
        assertIs<FinanceLoad.Ready<List<FinanceTransaction>>>(d)
        assertTrue(d.data.all { it.category == "Groceries" })
        c.openCategory(null)
        assertNull(c.state.value.category)
        assertIs<FinanceLoad.Loading>(c.state.value.drill)
    }

    @Test fun budgetReloadReadsTheOpenTabAgain() = runTest {
        val c = BudgetController(repo, this)
        c.start(); advanceUntilIdle()
        c.reload(); advanceUntilIdle()
        assertEquals(2, source.count("budget"))
    }

    @Test fun theCashflowChartReadsTheSixMonthsThatEndWithTheChosenOne() = runTest {
        val c = BudgetController(repo, this)
        c.setMonth("2026-02"); advanceUntilIdle()
        assertTrue(source.reads.any { it == "cashflow?al=2026-02-28&dal=2025-09-01" }, source.reads.toString())
    }
}
