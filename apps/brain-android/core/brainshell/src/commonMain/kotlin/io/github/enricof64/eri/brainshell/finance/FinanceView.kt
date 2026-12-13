// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.finance

import io.github.enricof64.eri.finance.AccountSummary
import io.github.enricof64.eri.finance.AttentionCard
import io.github.enricof64.eri.finance.HistoryPoint
import io.github.enricof64.eri.finance.StaleItem
import kotlin.math.abs

/**
 * What the finance screens show, as pure functions (no Compose, no platform): the series of the chosen total, its change, the order of
 * the attention cards. They are tested in commonTest; the screens only draw their results (SPEC §906).
 */
internal object FinanceView {
    data class Point(val date: String, val value: Double)

    /** [abs] is in the currency of the response; [ratio] is a fraction (0.052 = 5.2 %), null when the start is zero. */
    data class Change(val abs: Double, val ratio: Double?)

    /**
     * The series of one total over the period: `total` is the assets, `net` the net worth, `financial` the portfolio. Null when the
     * provider has no such series (a missing `portfolio` is "no history", never a line at zero) or fewer than two points.
     */
    fun series(history: List<HistoryPoint>, view: String): List<Point>? {
        val points = when (view) {
            "total" -> history.map { Point(it.date, it.assets) }
            "financial" -> {
                val rows = history.mapNotNull { h -> h.portfolio?.let { Point(h.date, it) } }
                if (rows.size != history.size) return null
                rows
            }
            else -> history.map { Point(it.date, it.net) }
        }
        return points.takeIf { it.size >= 2 }
    }

    /** First to last point. Null without a series; the ratio is null when the first value is zero. */
    fun change(points: List<Point>?): Change? {
        if (points == null || points.size < 2) return null
        val first = points.first().value
        val last = points.last().value
        return Change(last - first, if (abs(first) > 1e-9) (last - first) / abs(first) else null)
    }

    /** At most [max] points, evenly spread, always keeping the first and the last (for the accessible data table). */
    fun sample(points: List<Point>, max: Int): List<Point> {
        if (max < 2 || points.size <= max) return points
        val step = (points.size - 1).toDouble() / (max - 1)
        return (0 until max).map { points[(it * step).toInt().coerceIn(0, points.size - 1)] }.let { it.dropLast(1) + points.last() }
    }

    private fun rank(severity: String) = when (severity) { "alert" -> 0; "warn" -> 1; else -> 2 }

    /** The urgent ones first; the server's order inside a severity. */
    fun attention(cards: List<AttentionCard>): List<AttentionCard> = cards.sortedBy { rank(it.severity) }

    /** The oldest price or account, and how many more are stale. Null when nothing is stale. */
    fun stalest(stale: List<StaleItem>): Pair<StaleItem, Int>? {
        val worst = stale.maxByOrNull { it.days } ?: return null
        return worst to (stale.size - 1)
    }

    /** Two letters for the circle of an account or a holding with no logo (logos come from the provider at run time, never from the app). */
    fun initials(name: String): String {
        val letters = name.trim().split(' ', '-', '_', '.').filter { it.isNotEmpty() }.take(2).mapNotNull { it.firstOrNull { c -> c.isLetterOrDigit() } }
        return letters.joinToString("").uppercase().ifEmpty { "?" }
    }

    // ── Portfolio ──────────────────────────────────────────────────────────

    /** The accounts of one group and what they add up to (an empty [group] is shown as «Other»). */
    data class AccountGroup(val group: String, val total: Double, val accounts: List<AccountSummary>)

    /** Only investment and bank accounts have a detail screen; the other kinds (savings, other) stay on the list. */
    fun openable(kind: String): Boolean = kind == "investment" || kind == "bank"

    /** Assets by group, the biggest group first (loans are not assets: see [liabilities]); inactive accounts and accounts at zero are left out. */
    fun groupAccounts(accounts: List<AccountSummary>): List<AccountGroup> =
        accounts.filter { it.kind != "loan" && it.active && abs(it.value) > 1e-9 }
            .groupBy { it.group }
            .map { (g, list) -> AccountGroup(g, list.sumOf { it.value }, list.sortedByDescending { abs(it.value) }) }
            .sortedByDescending { it.total }

    /** What is owed: the loan accounts. */
    fun liabilities(accounts: List<AccountSummary>): List<AccountSummary> = accounts.filter { it.kind == "loan" && it.active }

    /** The key of a movement's type for its label, or null for a type the app does not know (it then shows the type as sent). */
    fun movementKey(type: String): String? = type.lowercase().takeIf { it in MOVEMENT_TYPES }

    private val MOVEMENT_TYPES = setOf("buy", "sell", "dividend", "deposit", "withdrawal", "fee", "interest", "tax", "transfer")

    /** The three groupings of the allocation the screen offers, in order. */
    val ALLOCATION_DIMENSIONS: List<String> = listOf("asset", "type", "class")

    // ── Budget ─────────────────────────────────────────────────────────────

    /** `2026-12` → («2026», 12); null when it is not a month. */
    fun monthParts(month: String): Pair<Int, Int>? {
        if (month.length != 7 || month[4] != '-') return null
        val y = month.substring(0, 4).toIntOrNull() ?: return null
        val m = month.substring(5, 7).toIntOrNull() ?: return null
        return if (m in 1..12) y to m else null
    }

    /** The month before is always allowed; the month after only when the data reach it (`asOf` is a day, `YYYY-MM-DD`). */
    fun canGoNext(month: String, asOf: String): Boolean {
        val next = io.github.enricof64.eri.finance.FinanceDates.shiftMonth(month, 1) ?: return false
        return asOf.length >= 7 && next <= asOf.substring(0, 7)
    }

    /** The category rows biggest first, only those that spent something. */
    fun spendOrder(categories: List<io.github.enricof64.eri.finance.CategorySpend>): List<io.github.enricof64.eri.finance.CategorySpend> =
        categories.filter { it.amount > 0.0 }.sortedByDescending { it.amount }

    /** Spending going UP is the bad direction: the colour is inverted (the sign and the arrow still say what happened). */
    fun spendTrend(changeRatio: Double?): String = when {
        changeRatio == null || abs(changeRatio) < 1e-9 -> "flat"
        changeRatio > 0 -> "worse"
        else -> "better"
    }

    /** The structural nodes of the flow diagram have ids the client localises; any other node's name is the person's own data. */
    fun structuralKey(nodeId: String): String? = when (nodeId) {
        "hub" -> "hub"
        "savings" -> "savings"
        "invested" -> "invested"
        "deficit" -> "deficit"
        "out:other_expenses" -> "other"
        else -> null
    }
}
