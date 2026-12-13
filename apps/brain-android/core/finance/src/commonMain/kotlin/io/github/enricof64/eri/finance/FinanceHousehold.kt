// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.finance

// The rules of the Household screen (SPEC §923), as pure functions: what a member row says, when a figure is old, when there is a total
// to show. The screens only draw their results; the tests pin them. Privacy (SPEC §917, owner decision D4): only totals cross between
// adults, so nothing here can name an account, a movement, a category or a merchant of another person.

/** What one row of the people list shows. */
enum class MemberKind {
    /** That person did not turn sharing on: «Not shared», no figure. */
    NOT_SHARED,

    /** Sharing is on but nothing was published yet (or the figure is missing): «Waiting for figures», never a zero. */
    WAITING,

    /** Their net total with its date. */
    FIGURES,
}

/** A figure that is this old (days) or older gets the «N days old» chip. */
const val HOUSEHOLD_STALE_DAYS: Int = 7

/** The order the totals are drawn in, as everywhere else in Finance. */
val HOUSEHOLD_VIEWS: List<String> = listOf("total", "net", "financial")

fun HouseholdMember.kind(): MemberKind = when {
    !shared -> MemberKind.NOT_SHARED
    // keyed on the figure the row shows (net): a waiting flag or a missing figure is "waiting", never 0
    waiting || net == null -> MemberKind.WAITING
    else -> MemberKind.FIGURES
}

fun HouseholdMember.isStale(): Boolean = (staleDays ?: 0) >= HOUSEHOLD_STALE_DAYS

/** True when at least one person's figures are in the totals. With nobody sharing the screen writes a sentence, not totals. */
fun Household.anyShared(): Boolean = members.any { it.shared && !it.waiting }

/** The totals to draw, in the usual order; empty when nobody shares (so there is never a row of zeros). */
fun Household.headlineTotals(): List<TotalLine> =
    if (!anyShared()) emptyList() else HOUSEHOLD_VIEWS.mapNotNull { total(it) }

/** The caller's own row (the one with the waiting hint under the switch). */
fun Household.me(): HouseholdMember? = members.firstOrNull { it.isMe }

/** Sharing is on for me but my figures have not been read yet. */
fun Household.myFiguresWaiting(): Boolean = me()?.let { it.waiting } == true
