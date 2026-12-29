// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import io.github.enricof64.eri.finance.BankFilter
import io.github.enricof64.eri.finance.FinanceMath

/** The periods the movements of a bank account can be narrowed to, and what narrows them (pure, pinned by tests). */
internal enum class MovementPeriod { ANY, MONTH, QUARTER, YEAR }

internal object MovementMath {
    /** `YYYY-MM-DD` of the answer's own date (the server may send a timestamp); empty when it is not a date. */
    fun today(asOf: String): String = asOf.take(10).takeIf { it.length == 10 && it[4] == '-' && it[7] == '-' }.orEmpty()

    /** From and to (inclusive) of [period] counted back from [asOf]; empty strings (no limit) for «any» or when the date is unknown. */
    fun range(period: MovementPeriod, asOf: String): Pair<String, String> {
        val to = today(asOf)
        if (to.isEmpty()) return "" to ""
        return when (period) {
            MovementPeriod.ANY -> "" to ""
            MovementPeriod.MONTH -> (to.take(7) + "-01") to to
            MovementPeriod.QUARTER -> (FinanceMath.periodStart("3M", to) ?: "") to to
            MovementPeriod.YEAR -> (FinanceMath.periodStart("YTD", to) ?: "") to to
        }.let { (f, t) -> if (f.isEmpty()) "" to "" else f to t }
    }

    /** The period a filter stands for (the one whose range it carries); «any» for a filter with no dates. */
    fun periodOf(filter: BankFilter, asOf: String): MovementPeriod =
        MovementPeriod.entries.firstOrNull { range(it, asOf) == (filter.from to filter.to) } ?: MovementPeriod.ANY

    fun withPeriod(filter: BankFilter, period: MovementPeriod, asOf: String): BankFilter {
        val (from, to) = range(period, asOf)
        return filter.copy(from = from, to = to)
    }

    /** True when something narrows the list (a search, a category, a direction or a period). */
    fun isFiltered(filter: BankFilter): Boolean =
        filter.q.isNotBlank() || filter.category.isNotBlank() || filter.direction != "all" || filter.from.isNotBlank() || filter.to.isNotBlank()
}
