// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.FinanceTab

/**
 * The four destinations of the bottom bar. Every [FinanceTab] the server offers maps to exactly one of them, so nothing that used to be
 * reachable is lost: the old tab strip is now a bar (destinations) plus at most one segmented control inside a destination (its tabs).
 *
 * - Overview: Overview (personal) and, in the family scope, Totals and Split
 * - Budget: Cashflow (Budget when the cash-flow layer is on) and Spending
 * - Plan: Plan
 * - Assets: Assets
 */
internal enum class FinanceDest { OVERVIEW, BUDGET, PLAN, ASSETS }

internal object FinanceNav {
    fun destOf(tab: FinanceTab): FinanceDest = when (tab) {
        FinanceTab.OVERVIEW, FinanceTab.TOTALS, FinanceTab.SPLIT -> FinanceDest.OVERVIEW
        FinanceTab.CASHFLOW, FinanceTab.SPENDING -> FinanceDest.BUDGET
        FinanceTab.PLAN -> FinanceDest.PLAN
        FinanceTab.BENI -> FinanceDest.ASSETS
    }

    /** The destinations that have at least one of [tabs], in bar order. */
    fun destinations(tabs: List<FinanceTab>): List<FinanceDest> = FinanceDest.entries.filter { d -> tabs.any { destOf(it) == d } }

    /** The tabs inside [dest], in their own order. */
    fun tabsOf(dest: FinanceDest, tabs: List<FinanceTab>): List<FinanceTab> = tabs.filter { destOf(it) == dest }

    /** [wanted] when it is on offer, else the first destination (a scope switch or a server change can drop the one that was open). */
    fun resolve(wanted: String?, tabs: List<FinanceTab>): FinanceDest {
        val on = destinations(tabs)
        return on.firstOrNull { it.name == wanted } ?: on.firstOrNull() ?: FinanceDest.OVERVIEW
    }

    /** A bar of one slot is noise: the bar is drawn only when there is somewhere else to go. */
    fun barVisible(tabs: List<FinanceTab>): Boolean = destinations(tabs).size > 1
}
