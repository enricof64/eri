// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.HistoryPoint

/**
 * What the Investments tab may add up itself: a plain sum of the values the server already lists, and nothing more. A return (time- or
 * money-weighted) is NEVER computed here: the contract gives it per investment account only (`accounts/{id}/investment`), so the tab leaves
 * it to the account detail instead of averaging across accounts.
 */
internal object InvestmentsMath {
    /** The active investment accounts of [accounts]. */
    fun investmentAccounts(accounts: List<AccountSummary>): List<AccountSummary> = accounts.filter { it.kind == "investment" && it.active }

    /** The sum of the investment accounts and its currency; null when there is none or when the accounts are in more than one currency (never add across currencies). */
    fun invested(accounts: List<AccountSummary>): Pair<Double, String>? {
        val rows = investmentAccounts(accounts)
        val cur = rows.map { it.currency }.distinct().singleOrNull() ?: return null
        return rows.sumOf { it.value } to cur
    }

    /** The portfolio line of the history: the points that carry a portfolio value, in order. */
    fun portfolioLine(history: List<HistoryPoint>): List<HistoryPoint> = history.filter { it.portfolio != null }
}
