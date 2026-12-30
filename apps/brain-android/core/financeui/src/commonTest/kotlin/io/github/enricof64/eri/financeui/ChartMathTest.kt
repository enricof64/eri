// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

class ChartMathTest {
    private val en = NumberStyle()
    private val months = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

    @Test fun niceCeilRoundsUpToARoundNumber() {
        assertEquals(1.0, ChartMath.niceCeil(0.0))
        assertEquals(1.0, ChartMath.niceCeil(-5.0))
        assertEquals(2500.0, ChartMath.niceCeil(2300.0))
        assertEquals(5000.0, ChartMath.niceCeil(2600.0))
        assertEquals(10000.0, ChartMath.niceCeil(5001.0))
        assertEquals(2000.0, ChartMath.niceCeil(2000.0))
    }

    @Test fun fractionIsClampedAndAZeroCeilingIsZero() {
        assertEquals(0.5f, ChartMath.fraction(50.0, 100.0))
        assertEquals(1f, ChartMath.fraction(500.0, 100.0))
        assertEquals(0f, ChartMath.fraction(-5.0, 100.0))
        assertEquals(0f, ChartMath.fraction(5.0, 0.0))
    }

    @Test fun aFlatLineSitsInTheMiddle() {
        assertEquals(listOf(0.5f, 0.5f), ChartMath.lineRatios(listOf(7.0, 7.0)))
        assertEquals(listOf(0f, 0.5f, 1f), ChartMath.lineRatios(listOf(10.0, 15.0, 20.0)))
        assertTrue(ChartMath.lineRatios(emptyList()).isEmpty())
    }

    @Test fun monthLabelsAndPercents() {
        assertEquals("Dec 2026", ChartMath.monthLabel("2026-12", months))
        assertEquals("garbage", ChartMath.monthLabel("garbage", months))
        assertEquals("32%", ChartMath.percent(0.32, en))
        assertEquals("5.2%", ChartMath.percent(0.052, en))
        assertEquals("${FinanceFormat.MINUS}1.5%", ChartMath.percent(-0.015, en))
        assertEquals("0%", ChartMath.percent(-0.0001, en))
        assertEquals("5,2%", ChartMath.percent(0.052, NumberStyle(".", ",")))
    }

    @Test fun relativeWidthsScaleToTheLargest() {
        assertEquals(listOf(1f, 0.5f), ChartMath.relativeWidths(listOf(200.0, 100.0)))
    }
}
