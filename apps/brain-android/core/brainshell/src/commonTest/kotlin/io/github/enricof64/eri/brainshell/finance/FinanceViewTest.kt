// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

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
}
