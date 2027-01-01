// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.finance

/**
 * The tabs of the app inside a scope ([FinanceSection] stays the scope: personal or family). Gating is by what the server says in
 * `status.capabilities`; an unsupported tab is not shown, never an empty screen. The family scope has NO Cashflow or Spending tab: one
 * person's categories are never visible to the other (decision D4), and the household models have no field for them.
 */
enum class FinanceTab(val scope: FinanceSection) {
    OVERVIEW(FinanceSection.HOME),
    CASHFLOW(FinanceSection.HOME),
    SPENDING(FinanceSection.HOME),
    PLAN(FinanceSection.HOME),
    INVESTMENTS(FinanceSection.HOME),
    BENI(FinanceSection.HOME),
    TOTALS(FinanceSection.FAMILY),
    SPLIT(FinanceSection.FAMILY),
}

/**
 * The Investments tab exists only when the server says it can supply what it shows: returns or an allocation (the same `supports()` scheme as every
 * other tab). Home only: the family scope never shows one person's portfolio (decision D4).
 */
fun FinanceStatus.investmentsVisible(): Boolean = supports(FinanceCapability.RETURNS) || supports(FinanceCapability.ALLOCATION)

/** The tabs of [scope] for [status]. [demo] shows every tab the demo data has. A status not loaded yet (null) offers only the base tab. */
fun visibleTabs(status: FinanceStatus?, scope: FinanceSection, demo: Boolean = false): List<FinanceTab> = when (scope) {
    FinanceSection.HOME -> buildList {
        add(FinanceTab.OVERVIEW)
        if (demo || status?.cashflowVisible() == true) { add(FinanceTab.CASHFLOW); add(FinanceTab.SPENDING) }
        if (demo || status?.planVisible() == true) add(FinanceTab.PLAN)
        if (demo || status?.investmentsVisible() == true) add(FinanceTab.INVESTMENTS)
        if (demo || status?.assetsVisible() == true) add(FinanceTab.BENI)
    }
    FinanceSection.FAMILY -> buildList {
        add(FinanceTab.TOTALS)
        if (demo || status?.householdVisible() == true) add(FinanceTab.SPLIT)
    }
}

/** What the Cashflow tab is: the Budget zone (cash-flow layer on, or the demo) or the Flows screen exactly as it was. Only the personal scope has it. */
enum class CashTabMode { BUDGET, FLOWS }

fun cashTabMode(status: FinanceStatus?, scope: FinanceSection, demo: Boolean = false): CashTabMode =
    if (scope == FinanceSection.HOME && (demo || status?.cashflowLayerVisible() == true)) CashTabMode.BUDGET else CashTabMode.FLOWS
