// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.AttentionCard
import io.github.enricof64.eri.finance.FinanceDemoSource
import io.github.enricof64.eri.finance.FinanceLoad
import io.github.enricof64.eri.finance.HistoryPoint
import io.github.enricof64.eri.finance.StaleItem
import io.github.enricof64.eri.finance.TodayController
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class FinanceViewTest {
    private fun h(date: String, net: Double, assets: Double, portfolio: Double?) =
        HistoryPoint(date = date, net = net, assets = assets, liabilities = assets - net, portfolio = portfolio)

    private val history = listOf(h("2026-01-01", 100.0, 300.0, 40.0), h("2026-02-01", 110.0, 310.0, 44.0), h("2026-03-01", 90.0, 290.0, 36.0))

    @Test fun eachViewReadsItsOwnSeries() {
        assertEquals(listOf(100.0, 110.0, 90.0), FinanceView.series(history, "net")!!.map { it.value })
        assertEquals(listOf(300.0, 310.0, 290.0), FinanceView.series(history, "total")!!.map { it.value })
        assertEquals(listOf(40.0, 44.0, 36.0), FinanceView.series(history, "financial")!!.map { it.value })
    }

    @Test fun aMissingPortfolioIsNoHistoryNotAZeroLine() {
        val partial = history.dropLast(1) + h("2026-03-01", 90.0, 290.0, null)
        assertNull(FinanceView.series(partial, "financial"))
        assertNotNull(FinanceView.series(partial, "net"))
    }

    @Test fun fewerThanTwoPointsHaveNoSeries() {
        assertNull(FinanceView.series(history.take(1), "net"))
        assertNull(FinanceView.series(emptyList(), "net"))
    }

    @Test fun changeIsFirstToLastAndSafeAtZero() {
        val c = FinanceView.change(FinanceView.series(history, "net"))!!
        assertEquals(-10.0, c.abs, 1e-9)
        assertEquals(-0.10, c.ratio!!, 1e-9)
        val zero = FinanceView.change(listOf(FinanceView.Point("a", 0.0), FinanceView.Point("b", 5.0)))!!
        assertEquals(5.0, zero.abs, 1e-9)
        assertNull(zero.ratio)
        assertNull(FinanceView.change(null))
    }

    @Test fun sampleKeepsTheEnds() {
        val pts = (0 until 100).map { FinanceView.Point("d$it", it.toDouble()) }
        val s = FinanceView.sample(pts, 24)
        assertEquals(24, s.size)
        assertEquals("d0", s.first().date)
        assertEquals("d99", s.last().date)
        assertEquals(pts, FinanceView.sample(pts, 200))
    }

    @Test fun attentionIsUrgentFirstAndKeepsTheServersOrderInsideASeverity() {
        val cards = listOf(
            AttentionCard("anomaly", "info", "a"), AttentionCard("stale_prices", "warn", "b"),
            AttentionCard("frozen_account", "alert", "c"), AttentionCard("missing_price", "warn", "d"),
        )
        assertEquals(listOf("c", "b", "d", "a"), FinanceView.attention(cards).map { it.title })
    }

    @Test fun theStalestItemAndHowManyMore() {
        assertNull(FinanceView.stalest(emptyList()))
        val (worst, more) = FinanceView.stalest(listOf(StaleItem("x", 3), StaleItem("y", 94), StaleItem("z", 10)))!!
        assertEquals("y", worst.label)
        assertEquals(2, more)
    }

    @Test fun initialsForTheCircleWithoutALogo() {
        assertEquals("WE", FinanceView.initials("World ETF"))
        assertEquals("A", FinanceView.initials("amundi"))
        assertEquals("?", FinanceView.initials("  "))
        assertEquals("LM", FinanceView.initials("LVMH Moët"))
    }

    @Test fun theDemoOverviewHasEveryViewAndASeries() = runTest {
        val repo = FinanceDemoSource.repository { 0L }
        val ov = (repo.overview("1M") as FinanceLoad.Ready).data
        for (v in TodayController.VIEWS) assertNotNull(ov.netWorth.total(v), "total $v")
        assertTrue(FinanceView.series(ov.netWorth.history, "net")!!.size >= 2)
        assertTrue(FinanceView.attention(ov.attention).first().severity in listOf("alert", "warn", "info"))
    }

    private fun acc(id: String, kind: String, group: String, value: Double, active: Boolean = true) =
        AccountSummary(id = id, name = id, kind = kind, group = group, value = value, active = active)

    @Test fun accountsAreGroupedBiggestGroupFirstAndLoansAreNotAssets() {
        val accounts = listOf(
            acc("a", "investment", "Investments", 14000.0), acc("b", "investment", "Investments", 6000.0),
            acc("c", "bank", "Cash", 2400.0), acc("d", "bank", "Cash", 1800.0), acc("e", "loan", "Loans", -108000.0),
            acc("f", "bank", "Cash", 0.0), acc("g", "bank", "Old", 500.0, active = false),
        )
        val groups = FinanceView.groupAccounts(accounts)
        assertEquals(listOf("Investments", "Cash"), groups.map { it.group })
        assertEquals(20000.0, groups[0].total, 1e-9)
        assertEquals(listOf("a", "b"), groups[0].accounts.map { it.name })
        assertEquals(listOf("c", "d"), groups[1].accounts.map { it.name })
        assertEquals(listOf("e"), FinanceView.liabilities(accounts).map { it.name })
    }

    @Test fun onlyInvestmentAndBankAccountsOpen() {
        assertTrue(FinanceView.openable("investment"))
        assertTrue(FinanceView.openable("bank"))
        assertTrue(!FinanceView.openable("savings") && !FinanceView.openable("loan") && !FinanceView.openable("other"))
    }

    @Test fun movementTypesKnownAndUnknown() {
        assertEquals("buy", FinanceView.movementKey("BUY"))
        assertEquals("withdrawal", FinanceView.movementKey("Withdrawal"))
        assertNull(FinanceView.movementKey("spin_off"))
    }

    @Test fun theDemoAccountsGroupLikeTheExample() = runTest {
        val repo = FinanceDemoSource.repository { 0L }
        val accounts = (repo.accounts() as FinanceLoad.Ready).data
        val groups = FinanceView.groupAccounts(accounts.accounts)
        assertTrue(groups.isNotEmpty())
        assertTrue(FinanceView.liabilities(accounts.accounts).isNotEmpty())
        assertEquals(FinanceView.ALLOCATION_DIMENSIONS, listOf("asset", "type", "class"))
    }

    @Test fun monthPartsAndTheNextMonthIsOnlyAllowedWhenTheDataReachIt() {
        assertEquals(2026 to 12, FinanceView.monthParts("2026-12"))
        assertNull(FinanceView.monthParts("2026-13"))
        assertNull(FinanceView.monthParts(""))
        assertTrue(FinanceView.canGoNext("2026-11", "2026-12-10"))
        assertTrue(!FinanceView.canGoNext("2026-12", "2026-12-10"))
        assertTrue(!FinanceView.canGoNext("2026-12", ""))
    }

    @Test fun spendingGoingUpIsTheBadDirection() {
        assertEquals("worse", FinanceView.spendTrend(0.2))
        assertEquals("better", FinanceView.spendTrend(-0.2))
        assertEquals("flat", FinanceView.spendTrend(0.0))
        assertEquals("flat", FinanceView.spendTrend(null))
    }

    @Test fun structuralNodesAreLocalisedAndOthersAreTheUsersOwnNames() {
        assertEquals("hub", FinanceView.structuralKey("hub"))
        assertEquals("other", FinanceView.structuralKey("out:other_expenses"))
        assertNull(FinanceView.structuralKey("out:groceries"))
    }

    @Test fun theDemoBudgetHasCategoriesInSpendOrder() = runTest {
        val repo = FinanceDemoSource.repository { 0L }
        val b = (repo.budget() as FinanceLoad.Ready).data
        val order = FinanceView.spendOrder(b.categories).map { it.amount }
        assertEquals(order.sortedDescending(), order)
        assertTrue(order.isNotEmpty())
    }
}
