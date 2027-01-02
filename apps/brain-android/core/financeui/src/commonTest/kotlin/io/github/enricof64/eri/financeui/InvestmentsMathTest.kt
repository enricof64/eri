// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.HistoryPoint
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class InvestmentsMathTest {
    private fun acc(id: String, kind: String, value: Double, cur: String = "EUR", active: Boolean = true) =
        AccountSummary(id = id, name = id, kind = kind, currency = cur, value = value, active = active)

    @Test fun investedSumsOnlyActiveInvestmentAccounts() {
        val rows = listOf(acc("a", "investment", 1000.0), acc("b", "investment", 250.5), acc("c", "bank", 9999.0), acc("d", "investment", 77.0, active = false))
        assertEquals(1250.5 to "EUR", InvestmentsMath.invested(rows))
    }

    @Test fun investedIsNullWhenThereIsNoneOrTheCurrenciesDiffer() {
        assertNull(InvestmentsMath.invested(listOf(acc("c", "bank", 5.0))))
        assertNull(InvestmentsMath.invested(listOf(acc("a", "investment", 1.0), acc("b", "investment", 2.0, cur = "USD"))))
    }

    @Test fun portfolioLineKeepsOnlyPointsWithAPortfolioValue() {
        val h = listOf(HistoryPoint("2026-01-01", 10.0, 10.0, 0.0), HistoryPoint("2026-01-02", 11.0, 11.0, 0.0, portfolio = 5.0), HistoryPoint("2026-01-03", 12.0, 12.0, 0.0, portfolio = 6.0))
        assertEquals(listOf("2026-01-02", "2026-01-03"), InvestmentsMath.portfolioLine(h).map { it.date })
    }
}
