// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceSection
import io.github.enricof64.eri.finance.FinanceTab
import io.github.enricof64.eri.finance.visibleTabs
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

class FinanceNavAndPrivacyTest {
    private val en = NumberStyle(",", ".", "%1\$s%2\$s")
    private val hiddenEn = en.copy(hidden = true)

    @Test fun everyTabMapsToExactlyOneDestination() {
        // nothing that was reachable can be lost: every tab of the old strip has a home in the bar
        FinanceTab.entries.forEach { t -> assertTrue(FinanceNav.destOf(t) in FinanceDest.entries) }
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.destOf(FinanceTab.OVERVIEW))
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.destOf(FinanceTab.TOTALS))
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.destOf(FinanceTab.SPLIT))
        assertEquals(FinanceDest.BUDGET, FinanceNav.destOf(FinanceTab.CASHFLOW))
        assertEquals(FinanceDest.BUDGET, FinanceNav.destOf(FinanceTab.SPENDING))
        assertEquals(FinanceDest.BUDGET, FinanceNav.destOf(FinanceTab.PLAN))                 // the Plan lives in Budget while the cash-flow layer is on
        assertEquals(FinanceDest.INVESTMENTS, FinanceNav.destOf(FinanceTab.INVESTMENTS))
        assertEquals(FinanceDest.ASSETS, FinanceNav.destOf(FinanceTab.BENI))
        FinanceTab.entries.forEach { t -> assertTrue(FinanceNav.destOf(t, budgetOn = false) in FinanceDest.entries) }
    }

    @Test fun withoutTheCashflowLayerThePlanKeepsItsOwnPlaceAndTheBarStaysAtFour() {
        assertEquals(FinanceDest.PLAN, FinanceNav.destOf(FinanceTab.PLAN, budgetOn = false))
        assertEquals(FinanceDest.ASSETS, FinanceNav.destOf(FinanceTab.INVESTMENTS, budgetOn = false))
        val all = FinanceTab.entries.filter { it.scope == FinanceSection.HOME }
        assertEquals(4, FinanceNav.destinations(all, budgetOn = false).size)
        assertEquals(listOf(FinanceDest.OVERVIEW, FinanceDest.BUDGET, FinanceDest.INVESTMENTS, FinanceDest.ASSETS), FinanceNav.destinations(all, budgetOn = true))
        assertEquals(listOf(FinanceTab.CASHFLOW, FinanceTab.SPENDING, FinanceTab.PLAN), FinanceNav.tabsOf(FinanceDest.BUDGET, all, budgetOn = true))
    }

    @Test fun demoPersonalHasFourDestinationsAndKeepsEveryTab() {
        val tabs = visibleTabs(null, FinanceSection.HOME, demo = true)
        assertEquals(listOf(FinanceDest.OVERVIEW, FinanceDest.BUDGET, FinanceDest.INVESTMENTS, FinanceDest.ASSETS), FinanceNav.destinations(tabs))
        val regrouped = FinanceDest.entries.flatMap { FinanceNav.tabsOf(it, tabs) }
        assertEquals(tabs.toSet(), regrouped.toSet())
        assertEquals(listOf(FinanceTab.CASHFLOW, FinanceTab.SPENDING, FinanceTab.PLAN), FinanceNav.tabsOf(FinanceDest.BUDGET, tabs))
    }

    @Test fun familyScopeLivesInsideOverviewWithoutABar() {
        val tabs = visibleTabs(null, FinanceSection.FAMILY, demo = true)
        assertEquals(listOf(FinanceDest.OVERVIEW), FinanceNav.destinations(tabs))
        assertEquals(listOf(FinanceTab.TOTALS, FinanceTab.SPLIT), FinanceNav.tabsOf(FinanceDest.OVERVIEW, tabs))
        assertFalse(FinanceNav.barVisible(tabs))
    }

    @Test fun anUnloadedStatusOffersOnlyOverview() {
        val tabs = visibleTabs(null, FinanceSection.HOME)
        assertEquals(listOf(FinanceDest.OVERVIEW), FinanceNav.destinations(tabs))
        assertFalse(FinanceNav.barVisible(tabs))
    }

    @Test fun resolveFallsBackToTheFirstDestinationOnOffer() {
        val tabs = visibleTabs(null, FinanceSection.FAMILY, demo = true)
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.resolve(FinanceDest.PLAN.name, tabs))
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.resolve(null, tabs))
        val personal = visibleTabs(null, FinanceSection.HOME, demo = true)
        assertEquals(FinanceDest.INVESTMENTS, FinanceNav.resolve(FinanceDest.INVESTMENTS.name, personal))
        // a saved «PLAN» destination from before the reorganisation lands on the first place, never on a blank screen
        assertEquals(FinanceDest.OVERVIEW, FinanceNav.resolve(FinanceDest.PLAN.name, personal))
        assertTrue(FinanceNav.barVisible(personal))
    }

    @Test fun hiddenStyleMasksEveryAmountWriter() {
        assertEquals("€1,235", FinanceFormat.money(1234.56, "EUR", en))
        assertEquals(FinanceFormat.MASK, FinanceFormat.number(1234.56, hiddenEn))
        assertEquals("€" + FinanceFormat.MASK, FinanceFormat.money(1234.56, "EUR", hiddenEn))
        // the direction of a movement is not an amount, but the sign must not leak the figure's size: it keeps only the mask
        val signed = FinanceFormat.signed(-42.0, "EUR", hiddenEn)
        assertEquals("€" + FinanceFormat.MASK, signed)
        assertFalse(signed.any { it.isDigit() })
    }

    @Test fun hiddenNeverLeaksADigit() {
        listOf(0.0, 5.0, -12345.67, 9_999_999.0).forEach { v ->
            assertFalse(FinanceFormat.money(v, "USD", hiddenEn, cents = true).any { it.isDigit() })
            assertFalse(FinanceFormat.signed(v, "GBP", hiddenEn).any { it.isDigit() })
        }
    }

    @Test fun aPercentIsNotAnAmountAndStaysReadable() {
        assertEquals("5.2%", ChartMath.percent(0.052, hiddenEn))
    }

    @Test fun amountsVisibilityTogglesAndPersistsInItsStore() {
        val store = MemoryAmountsStore()
        val a = AmountsVisibility(store)
        assertFalse(a.hidden.value)
        a.toggle()
        assertTrue(a.hidden.value)
        assertTrue(store.hidden)
        // a new controller over the same store (a new process) starts hidden: the choice survives
        assertTrue(AmountsVisibility(store).hidden.value)
        a.setHidden(false)
        assertFalse(store.hidden)
        assertNotEquals(a.hidden.value, AmountsVisibility(MemoryAmountsStore(true)).hidden.value)
    }

    @Test fun hiddenChartsDrawTheSameNeutralShapeForAnyData() {
        val a = listOf(10.0, 500.0, 20.0, 9_000.0)
        val b = listOf(1.0, 2.0, 3.0, 4.0)
        // visible: the shape follows the data
        assertNotEquals(ChartMath.lineRatios(a, hidden = false), ChartMath.lineRatios(b, hidden = false).let { listOf(0f, 0.2f, 0.1f, 1f) })
        // hidden: one flat line whatever the figures are (no peak, no dip, no trend)
        assertEquals(ChartMath.lineRatios(a, hidden = true), ChartMath.lineRatios(b, hidden = true))
        assertTrue(ChartMath.lineRatios(a, hidden = true).all { it == 0.5f })
        assertEquals(a.size, ChartMath.lineRatios(a, hidden = true).size)
    }

    @Test fun hiddenBarsHaveOneNeutralHeight() {
        val ceil = ChartMath.niceCeil(9_000.0)
        val real = ChartMath.barFractions(listOf(9_000.0, 100.0), ceil, hidden = false)
        assertNotEquals(real[0], real[1])
        val masked = ChartMath.barFractions(listOf(9_000.0, 100.0), ceil, hidden = true)
        assertEquals(listOf(ChartMath.HIDDEN_BAR, ChartMath.HIDDEN_BAR), masked)
        assertEquals(masked, ChartMath.barFractions(listOf(1.0, 2.0), 2.0, hidden = true))
    }

    @Test fun switcherOptionIsOffByDefaultAndBlanksOnlyWithHiddenAmounts() {
        val store = MemorySwitcherSettings()
        val p = SwitcherPrivacy(store)
        assertFalse(p.enabled.value)
        assertFalse(SwitcherPrivacy.shouldBlank(p.enabled.value, amountsHidden = true))
        p.setEnabled(true)
        assertTrue(store.enabled)
        assertTrue(SwitcherPrivacy(store).enabled.value, "the choice survives a new process")
        assertFalse(SwitcherPrivacy.shouldBlank(true, amountsHidden = false))
        assertTrue(SwitcherPrivacy.shouldBlank(true, amountsHidden = true))
    }
}
