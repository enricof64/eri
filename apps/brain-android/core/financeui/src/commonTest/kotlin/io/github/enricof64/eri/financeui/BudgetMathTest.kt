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
        // what the person skipped stays, last, so the skip can be undone
        assertEquals(listOf("late", "expected", "expected", "skipped"), u.map { it.state })
        assertEquals(listOf("2026-12-15", "2026-12-24", "2026-12-30", "2026-12-24"), u.map { it.due })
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

    // ── the headline of an edit, in words ──

    private fun loaded(): io.github.enricof64.eri.finance.CashflowUi {
        val d = FinanceDemoCashflow()
        fun <T> dec(r: String, s: kotlinx.serialization.KSerializer<T>) = io.github.enricof64.eri.finance.FinanceLoad.Ready(io.github.enricof64.eri.shared.model.BrainJson.decodeFromString(s, d.body(r)!!))
        return io.github.enricof64.eri.finance.CashflowUi(
            spendable = io.github.enricof64.eri.finance.FinanceLoad.Ready(FinanceDemoCashflow.spendable()),
            roles = dec("roles", io.github.enricof64.eri.finance.CashflowRoles.serializer()),
            occurrences = dec("occurrences", io.github.enricof64.eri.finance.Occurrences.serializer()),
            recurring = dec("recurring", RecurringQueue.serializer()),
            reserves = io.github.enricof64.eri.finance.FinanceLoad.Ready(FinanceDemoCashflow.reserves()),
        )
    }

    @Test fun anEditIsNamedByItsSubjectFromWhatIsOnScreen() {
        val ui = loaded()
        assertEquals(BudgetMath.EditSummary("role_set", "Home account", roles = listOf("shared_household")), BudgetMath.describe(CashflowEdit.RoleSet("a-home", listOf("shared_household")), ui))
        assertEquals("Salary account", BudgetMath.describe(CashflowEdit.RoleClear("a-salary"), ui).subject)
        assertEquals(BudgetMath.EditSummary("occ_mark_paid", "Streaming", 4_800), BudgetMath.describe(CashflowEdit.OccurrenceSet("s-stream", "2026-12-24", "mark_paid"), ui))
        assertEquals("occ_reject", BudgetMath.describe(CashflowEdit.OccurrenceSet("s-home", "2026-12-26", "reject", tx = "tx-8841"), ui).kind)
        assertEquals(BudgetMath.EditSummary("rec_accept", "Car insurance"), BudgetMath.describe(CashflowEdit.RecurringSet("c-ins", "accept"), ui))
        assertEquals("Car tax", BudgetMath.describe(CashflowEdit.ReserveSet("c-tax", "clear"), ui).subject)
        assertEquals(BudgetMath.EditSummary("earmark_set", "Car insurance", 16_500), BudgetMath.describe(CashflowEdit.EarmarkSet("c-ins", "a-save", 16_500), ui))
        assertEquals("earmark_clear", BudgetMath.describe(CashflowEdit.EarmarkSet("c-ins", "a-save", 0), ui).kind)
        assertEquals(BudgetMath.EditSummary("goal_set", "Summer holiday", 14_000), BudgetMath.describe(CashflowEdit.GoalContributionSet("g-holiday", 14_000), ui))
        assertEquals("goal_clear", BudgetMath.describe(CashflowEdit.GoalContributionSet("g-holiday", 0), ui).kind)
        assertEquals(BudgetMath.EditSummary("debt_close", "Car loan"), BudgetMath.describe(CashflowEdit.DebtTermsSet(action = "close", id = "d-car"), ui))
        assertEquals(BudgetMath.EditSummary("debt_set", "Phone", 3_000), BudgetMath.describe(CashflowEdit.DebtTermsSet(label = "Phone", kind = "consumer", minPaymentCents = 3_000), ui))
        assertEquals("pair_confirm", BudgetMath.describe(CashflowEdit.PairConfirm("o", "i"), ui).kind)
        // nothing loaded yet: a blank subject, never a crash
        assertEquals("", BudgetMath.describe(CashflowEdit.RecurringSet("zzz", "ignore"), io.github.enricof64.eri.finance.CashflowUi()).subject)
    }

    @Test fun theTypedAllocationBecomesOnlyTheTargetsThatChanged() {
        val a = FinanceDemoCashflow().allocation()
        // a blank field is unchanged, an equal one is not sent, a changed one goes out in cents
        assertEquals(listOf("food" to 17_050L), BudgetMath.allocationTargets(a.flexible, mapOf("food" to "170,50", "eat" to "225", "move" to "")))
        for (bad in listOf("-5", "1.234", "abc", "1e3")) assertNull(BudgetMath.allocationTargets(a.flexible, mapOf("food" to bad)), bad)
        assertTrue(BudgetMath.allocationTargets(a.flexible, emptyMap())!!.isEmpty())
        val live = BudgetMath.allocationLive(a, mapOf("food" to "100"))!!
        assertEquals(a.allocatedCents - 18_000 + 10_000, live.allocatedCents)
        assertEquals(a.poolCents!! - live.allocatedCents, live.remainderCents)
        assertEquals(0L, live.overCents)
        assertEquals(500L, BudgetMath.allocationLive(a, emptyMap())!!.overCents)
        assertNull(BudgetMath.allocationLive(a.copy(poolCents = null), emptyMap()))
        assertEquals("120.50", BudgetMath.centsText(12_050)); assertEquals("120", BudgetMath.centsText(12_000)); assertEquals("0.05", BudgetMath.centsText(5))
    }

    @Test fun theSuggestionOnlyFillsTheFieldsAndFitsThePool() {
        val a = FinanceDemoCashflow().allocation()
        val fill = BudgetMath.suggestedFill(a)
        assertEquals(a.flexible.size, fill.size)
        assertTrue(fill.values.all { BudgetMath.parseCents(it) != null })
        assertTrue(fill.values.sumOf { BudgetMath.parseCents(it)!! } <= a.poolCents!!)
        assertTrue(BudgetMath.suggestedFill(a.copy(poolCents = null)).isEmpty())
    }

    @Test fun theAllocationEditsAreDescribedForTheConfirmation() {
        val demo = FinanceDemoCashflow()
        val ui = io.github.enricof64.eri.finance.CashflowUi(allocation = io.github.enricof64.eri.finance.FinanceLoad.Ready(demo.allocation()))
        val set = BudgetMath.describe(CashflowEdit.AllocationSet(listOf("food" to 10_000L)), ui)
        assertEquals("alloc_set", set.kind); assertEquals("1", set.subject); assertEquals(60_500L - 8_000L, set.amountCents)
        val reduce = BudgetMath.describe(CashflowEdit.AllocationReduce, ui)
        assertEquals("alloc_reduce", reduce.kind); assertEquals(500L, reduce.amountCents)
        assertEquals("May 26", BudgetMath.reportMonthLabel("2026-05", months)); assertEquals("x", BudgetMath.reportMonthLabel("x", months))
        assertNull(BudgetMath.outShare(0, 5)); assertEquals(1f, BudgetMath.outShare(100, 500)); assertEquals(0.5f, BudgetMath.outShare(200, 100))
    }
}
