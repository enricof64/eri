// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceTab

/**
 * The four destinations of the bottom bar. Every [FinanceTab] the server offers maps to exactly one of them, so nothing that used to be
 * reachable is lost: the old tab strip is now a bar (destinations) plus at most one segmented control inside a destination (its tabs).
 *
 * - Overview: Overview (personal) and, in the family scope, Totals and Split
 * - Budget: Cashflow (Budget when the cash-flow layer is on), Spending and, when that layer is on, the Plan
 * - Plan: Plan, only while the cash-flow layer is OFF (wrapper users keep it as a tab of its own)
 * - Investments: Investments, when the cash-flow layer is on; otherwise it sits next to Assets so the bar never grows past four places
 * - Assets: Assets
 *
 * [budgetOn] is `cashTabMode(...) == BUDGET`. The `PLAN` tab value is kept either way: an old deep link or notification lands in Budget → Plan.
 */
internal enum class FinanceDest { OVERVIEW, BUDGET, PLAN, INVESTMENTS, ASSETS }

internal object FinanceNav {
    fun destOf(tab: FinanceTab, budgetOn: Boolean = true): FinanceDest = when (tab) {
        FinanceTab.OVERVIEW, FinanceTab.TOTALS, FinanceTab.SPLIT -> FinanceDest.OVERVIEW
        FinanceTab.CASHFLOW, FinanceTab.SPENDING -> FinanceDest.BUDGET
        FinanceTab.PLAN -> if (budgetOn) FinanceDest.BUDGET else FinanceDest.PLAN
        FinanceTab.INVESTMENTS -> if (budgetOn) FinanceDest.INVESTMENTS else FinanceDest.ASSETS
        FinanceTab.BENI -> FinanceDest.ASSETS
    }

    /** The destinations that have at least one of [tabs], in bar order. */
    fun destinations(tabs: List<FinanceTab>, budgetOn: Boolean = true): List<FinanceDest> = FinanceDest.entries.filter { d -> tabs.any { destOf(it, budgetOn) == d } }

    /** The tabs inside [dest], in their own order. */
    fun tabsOf(dest: FinanceDest, tabs: List<FinanceTab>, budgetOn: Boolean = true): List<FinanceTab> = tabs.filter { destOf(it, budgetOn) == dest }

    /** [wanted] when it is on offer, else the first destination (a scope switch or a server change can drop the one that was open). */
    fun resolve(wanted: String?, tabs: List<FinanceTab>, budgetOn: Boolean = true): FinanceDest {
        val on = destinations(tabs, budgetOn)
        return on.firstOrNull { it.name == wanted } ?: on.firstOrNull() ?: FinanceDest.OVERVIEW
    }

    /** A bar of one slot is noise: the bar is drawn only when there is somewhere else to go. */
    fun barVisible(tabs: List<FinanceTab>, budgetOn: Boolean = true): Boolean = destinations(tabs, budgetOn).size > 1
}
