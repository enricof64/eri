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
        assertEquals(FinanceDest.PLAN, FinanceNav.destOf(FinanceTab.PLAN))
        assertEquals(FinanceDest.ASSETS, FinanceNav.destOf(FinanceTab.BENI))
    }

    @Test fun demoPersonalHasFourDestinationsAndKeepsEveryTab() {
        val tabs = visibleTabs(null, FinanceSection.HOME, demo = true)
        assertEquals(FinanceDest.entries, FinanceNav.destinations(tabs))
        val regrouped = FinanceDest.entries.flatMap { FinanceNav.tabsOf(it, tabs) }
        assertEquals(tabs.toSet(), regrouped.toSet())
        assertEquals(listOf(FinanceTab.CASHFLOW, FinanceTab.SPENDING), FinanceNav.tabsOf(FinanceDest.BUDGET, tabs))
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
        assertEquals(FinanceDest.PLAN, FinanceNav.resolve(FinanceDest.PLAN.name, personal))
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
}
