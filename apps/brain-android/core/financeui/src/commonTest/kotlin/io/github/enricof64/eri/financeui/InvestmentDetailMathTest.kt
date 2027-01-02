// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.Dividend
import io.github.enricof64.eri.finance.Returns
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class InvestmentDetailMathTest {
    private val en = NumberStyle()

    @Test fun aMissingFigureIsADashNeverZero() {
        assertEquals("—", InvestmentDetailMath.ratio(null, en))
        assertEquals("—", InvestmentDetailMath.money(null, "EUR", en))
        assertEquals("—", InvestmentDetailMath.money(null, "EUR", en, signed = true))
        assertEquals("0%", InvestmentDetailMath.ratio(0.0, en))   // a real zero is still shown as a zero
    }

    @Test fun ratiosAreSignedAndUseTheDecimalMarkOfTheLanguage() {
        assertEquals("+7.1%", InvestmentDetailMath.ratio(0.071, en))
        assertEquals("−5%", InvestmentDetailMath.ratio(-0.05, en))
        assertEquals("+7,1%", InvestmentDetailMath.ratio(0.071, en.copy(decimal = ",")))
        assertEquals("64%", InvestmentDetailMath.weight(0.64, en))
    }

    @Test fun returnsNeedAtLeastOneOfTheTwo() {
        assertFalse(InvestmentDetailMath.hasAnyReturn(Returns(period = "1Y")))
        assertFalse(InvestmentDetailMath.hasAnyReturn(Returns(period = "1Y", unrealisedGain = 10.0, dividends = 3.0)))
        assertTrue(InvestmentDetailMath.hasAnyReturn(Returns(period = "1Y", twr = 0.0)))
        assertTrue(InvestmentDetailMath.hasAnyReturn(Returns(period = "1Y", mwrAnnualised = 0.04)))
    }

    @Test fun whoCalculatedIsReadFromTheSource() {
        fun s(x: String) = InvestmentDetailMath.source(Returns(period = "1Y", source = x))
        assertEquals(ReturnSource.PROVIDER, s("provider"))
        assertEquals(ReturnSource.COMPUTED, s("Computed"))
        assertEquals(ReturnSource.NONE, s("none"))
        assertEquals(ReturnSource.NONE, s(""))
        assertEquals(ReturnSource.OTHER, s("x"))
    }

    @Test fun aStockLabelIsReplacedByTheTranslatedOneButACustomOneIsKept() {
        assertNull(InvestmentDetailMath.customLabel("time-weighted", "time-weighted"))
        assertNull(InvestmentDetailMath.customLabel("  ", "time-weighted"))
        assertEquals("Strategy", InvestmentDetailMath.customLabel("Strategy", "time-weighted"))
    }

    @Test fun movementTypesAreWordsAndAnUnknownOneStaysAsSent() {
        assertEquals(MovementKind.PURCHASE, InvestmentDetailMath.kind("BUY"))
        assertEquals(MovementKind.PURCHASE, InvestmentDetailMath.kind("purchase"))
        assertEquals(MovementKind.SALE, InvestmentDetailMath.kind("SELL"))
        assertEquals(MovementKind.DIVIDEND, InvestmentDetailMath.kind("Dividend"))
        assertEquals(MovementKind.DEPOSIT, InvestmentDetailMath.kind("DEPOSIT"))
        assertEquals(MovementKind.WITHDRAWAL, InvestmentDetailMath.kind("withdrawal"))
        assertEquals(MovementKind.FEE, InvestmentDetailMath.kind("FEE"))
        assertEquals(MovementKind.INTEREST, InvestmentDetailMath.kind("INTEREST"))
        assertEquals(MovementKind.TAX, InvestmentDetailMath.kind("TAX"))
        assertEquals(MovementKind.TRANSFER, InvestmentDetailMath.kind("transfer-in"))
        assertNull(InvestmentDetailMath.kind("WRAPPER_CHANGE"))
        assertEquals("WRAPPER_CHANGE", InvestmentDetailMath.unknownType("WRAPPER_CHANGE"))
        assertEquals("—", InvestmentDetailMath.unknownType(" "))
    }

    @Test fun quantitiesAreTrimmedAndNeverMasked() {
        assertEquals("60", InvestmentDetailMath.quantity(60.0, en))
        assertEquals("1,234.5", InvestmentDetailMath.quantity(1234.5, en))
        assertEquals("0.0125", InvestmentDetailMath.quantity(0.0125, en.copy(hidden = true)))
        assertEquals("2,5", InvestmentDetailMath.quantity(2.5, en.copy(decimal = ",")))
    }

    @Test fun dividendsTotalAndBarsFollowTheOrderOfTime() {
        val d = listOf(Dividend("2026-09-18", "WLD", 38.0), Dividend("2026-03-20", "WLD", 47.0), Dividend("2026-12-01", "EUS", 10.0))
        assertEquals(95.0, InvestmentDetailMath.total(d))
        assertEquals(listOf("2026-03-20", "2026-09-18", "2026-12-01"), InvestmentDetailMath.barPayments(d).map { it.date })
        assertEquals(listOf("2026-12-01", "2026-09-18", "2026-03-20"), InvestmentDetailMath.newestFirst(d).map { it.date })
        val f = InvestmentDetailMath.barFractions(InvestmentDetailMath.barPayments(d), hidden = false)
        assertTrue(f[0] > f[1] && f[1] > f[2])
        assertEquals(List(3) { ChartMath.HIDDEN_BAR }, InvestmentDetailMath.barFractions(InvestmentDetailMath.barPayments(d), hidden = true))
    }

    @Test fun barsAreCappedToTheLatestPayments() {
        val d = (1..30).map { Dividend("2026-01-" + it.toString().padStart(2, '0'), "X", it.toDouble()) }
        val bars = InvestmentDetailMath.barPayments(d, max = 24)
        assertEquals(24, bars.size)
        assertEquals("2026-01-30", bars.last().date)
    }
}
