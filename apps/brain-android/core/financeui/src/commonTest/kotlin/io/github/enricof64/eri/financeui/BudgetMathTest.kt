// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.CashflowEdit
import io.github.enricof64.eri.finance.FinanceDemoCashflow
import io.github.enricof64.eri.finance.ForecastLowest
import io.github.enricof64.eri.finance.ForecastPoint
import io.github.enricof64.eri.finance.ForecastPool
import io.github.enricof64.eri.finance.Occurrence
import io.github.enricof64.eri.finance.RecurringQueue
import io.github.enricof64.eri.finance.RegularityProfile
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class BudgetMathTest {
    private val months = listOf("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    private val forecast = FinanceDemoCashflow.forecast()
    private val pool = forecast.personal!!

    @Test fun theChartScaleCoversTheWholeBandWithAMargin() {
        val s = BudgetMath.scale(pool.series)
        assertTrue(s.lo < pool.series.minOf { it.lowCents } && s.hi > pool.series.maxOf { it.highCents })
        assertEquals(0f, s.ratio(s.lo))
        assertEquals(1f, s.ratio(s.hi))
        // a flat series has a range too (never a division by zero)
        val flat = BudgetMath.scale(List(5) { ForecastPoint("d$it", 100, 100, 100) })
        assertTrue(flat.hi > flat.lo)
        assertEquals(0.5f, BudgetMath.Scale(5, 5).ratio(5))
        assertEquals(BudgetMath.Scale(0, 1), BudgetMath.scale(emptyList()))
    }

    @Test fun xRatioRunsFromTheLeftEdgeToTheRight() {
        assertEquals(0f, BudgetMath.xRatio(0, 61))
        assertEquals(1f, BudgetMath.xRatio(60, 61))
        assertEquals(0.5f, BudgetMath.xRatio(0, 1))
    }

    @Test fun theTableAlternativeKeepsTheFirstTheLowestAndTheLastDayOnce() {
        val rows = BudgetMath.sampleRows(pool.series, pool.lowestDay!!.date, 12)
        assertTrue(rows.size in 10..14)
        assertEquals(pool.series.first(), rows.first())
        assertEquals(pool.series.last(), rows.last())
        assertTrue(rows.any { it.date == pool.lowestDay!!.date })
        assertEquals(rows.map { it.date }, rows.map { it.date }.sorted())
        assertEquals(rows.size, rows.map { it.date }.toSet().size)
        // a short series is shown whole
        assertEquals(pool.series.take(5), BudgetMath.sampleRows(pool.series.take(5), null, 12))
    }

    @Test fun theChartFactsAreWhatTheScreenReaderHears() {
        val f = BudgetMath.facts(pool)!!
        assertEquals(pool.series.first().date, f.from)
        assertEquals(pool.series.last().date, f.to)
        assertEquals(164_000, f.startCents)
        assertEquals(pool.lowestDay!!.date, f.lowestDate)
        assertTrue(f.worstCents!! < f.lowestCents)
        assertNull(BudgetMath.facts(ForecastPool("p", "personal")))
        // a lowest day with no spread says no worst case
        val calm = pool.copy(lowestDay = ForecastLowest(pool.lowestDay!!.date, 500, 500))
        assertNull(BudgetMath.facts(calm)!!.worstCents)
    }

    @Test fun aBandIsOnlyDrawnWhenTheServerSentOneAndTheSeriesDiffer() {
        assertTrue(BudgetMath.hasBand(pool, bands = true))
        assertTrue(!BudgetMath.hasBand(pool, bands = false))
        val line = pool.copy(series = pool.series.map { it.copy(lowCents = it.expectedCents, highCents = it.expectedCents) })
        assertTrue(!BudgetMath.hasBand(line, bands = true))
    }

    @Test fun datesAreShortAndUnparsableOnesComeBackAsTheyWere() {
        assertEquals("24 Dec", BudgetMath.shortDate("2026-12-24", months))
        assertEquals("3 Jan", BudgetMath.shortDate("2027-01-03", months))
        assertEquals("soon", BudgetMath.shortDate("soon", months))
        assertEquals("2026-13-01", BudgetMath.shortDate("2026-13-01", months))
    }

    @Test fun basisPointsBecomeAFractionAndAPercentage() {
        assertEquals(0.5757f, BudgetMath.periodFraction(5757))
        assertEquals(1f, BudgetMath.periodFraction(12_000))
        assertEquals(0f, BudgetMath.periodFraction(-5))
        assertEquals("57.6%", ChartMath.percent(BudgetMath.bpRatio(5757), NumberStyle()))
    }

    @Test fun regularityFoldsTheClassesIntoThreeAndLeavesNewAndStoppedUnjudged() {
        fun q(vararg k: String) = RecurringQueue(regularity = k.mapIndexed { i, c -> RegularityProfile("s$i", c) })
        val c = BudgetMath.regularity(q("regular", "regular", "variable_amount", "drifting", "irregular_timing", "at_risk", "new", "stopped"))
        assertEquals(BudgetMath.RegularityCounts(regular = 3, drifting = 2, atRisk = 1), c)
        assertEquals(6, c.judged)
        assertEquals(0, BudgetMath.regularity(RecurringQueue()).judged)
        assertEquals(BudgetMath.RegularityCounts(14, 3, 1), BudgetMath.regularity(demoQueue()))
    }

    private fun demoQueue(): RecurringQueue {
        val body = FinanceDemoCashflow().body("recurring")!!
        return io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(RecurringQueue.serializer(), body)
    }

    private fun occ(state: String, direction: String = "out", tx: String? = null, due: String = "2026-12-24") =
        Occurrence(occ = "o", sid = "s", label = "L", due = due, direction = direction, state = state, tx = tx)

    @Test fun eachStateOffersOnlyWhatMakesSense() {
        val a = BudgetMath.OccAction.values().toList()
        assertEquals(listOf(a[0], a[1]), BudgetMath.actions(occ("expected")))
        assertEquals(listOf(a[0], a[1]), BudgetMath.actions(occ("late")))
        assertEquals(listOf(a[1]), BudgetMath.actions(occ("expected", direction = "in")))
        assertEquals(listOf(a[2], a[3]), BudgetMath.actions(occ("suggested", tx = "tx1")))
        assertEquals(listOf(a[1]), BudgetMath.actions(occ("review", tx = null)))
        assertEquals(listOf(a[4]), BudgetMath.actions(occ("manual_paid")))
        assertEquals(listOf(a[4]), BudgetMath.actions(occ("skipped")))
        assertTrue(BudgetMath.actions(occ("paid")).isEmpty() && BudgetMath.actions(occ("duplicate")).isEmpty() && BudgetMath.actions(occ("early")).isEmpty())
    }

    @Test fun anActionBecomesTheEditTheServerExpects() {
        val s = occ("suggested", tx = "tx1")
        assertEquals(CashflowEdit.OccurrenceSet("s", "2026-12-24", "confirm", tx = "tx1"), BudgetMath.edit(s, BudgetMath.OccAction.CONFIRM))
        assertEquals(CashflowEdit.OccurrenceSet("s", "2026-12-24", "reject", tx = "tx1"), BudgetMath.edit(s, BudgetMath.OccAction.REJECT))
        // a bill marked paid carries no movement and no amount: the server uses the expected one
        assertEquals(CashflowEdit.OccurrenceSet("s", "2026-12-24", "mark_paid"), BudgetMath.edit(s, BudgetMath.OccAction.MARK_PAID))
        assertEquals("undo", (BudgetMath.edit(s, BudgetMath.OccAction.UNDO) as CashflowEdit.OccurrenceSet).action)
    }

    @Test fun upcomingPutsWhatIsLateFirstAndLeavesHistoryOut() {
        val rows = listOf(occ("paid", due = "2026-12-01"), occ("expected", due = "2026-12-30"), occ("late", due = "2026-12-15"), occ("skipped"), occ("expected", due = "2026-12-24"), occ("early"))
        val u = BudgetMath.upcoming(rows)
        assertEquals(listOf("late", "expected", "expected"), u.map { it.state })
        assertEquals(listOf("2026-12-15", "2026-12-24", "2026-12-30"), u.map { it.due })
        assertEquals(2, BudgetMath.upcoming(rows, limit = 2).size)
    }

    @Test fun rolesToggleKeepsTheServersOrderAndNeverEmpties() {
        val order = io.github.enricof64.eri.finance.CASHFLOW_ROLES
        assertEquals(listOf("income", "spending"), BudgetMath.toggleRole(listOf("spending"), "income", order))
        assertEquals(listOf("spending"), BudgetMath.toggleRole(listOf("income", "spending"), "income", order))
        assertEquals(listOf("savings"), BudgetMath.toggleRole(listOf("savings"), "savings", order))   // the last one stays
    }

    @Test fun aTypedAmountBecomesWholeCentsOrNothing() {
        assertEquals(16_500L, BudgetMath.parseCents("165"))
        assertEquals(16_550L, BudgetMath.parseCents("165,5"))
        assertEquals(16_505L, BudgetMath.parseCents("165.05"))
        assertEquals(0L, BudgetMath.parseCents("0"))
        assertEquals(1_000_000L, BudgetMath.parseCents("1 0000"))
        assertEquals(50L, BudgetMath.parseCents(".5"))
        for (bad in listOf("", " ", "-5", "1.234", "1.2.3", "abc", "12e3", "1,5,5", ".", "9999999999")) assertNull(BudgetMath.parseCents(bad), bad)
    }
}
