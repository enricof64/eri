// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.brainshell.resources.*
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource
import kotlin.math.abs

/**
 * A number in the phone's locale (SPEC 601): [fractionDigits] decimals, thousands separators when [grouping]. Android keeps
 * the calls it always made (`NumberFormat` for grouped sums, `String.format` for plain ones); iOS uses `NSNumberFormatter`.
 */
expect fun formatDecimal(v: Double, fractionDigits: Int, grouping: Boolean): String

/** Amounts in the device locale («12.345 €» / «12,345 €»), with cents only where they matter. */
object Money {
    fun eur(v: Double, cents: Boolean = false, currency: String = "EUR"): String {
        val sym = if (currency == "EUR") "€" else currency
        return "${formatDecimal(v, if (cents) 2 else 0, grouping = true)} $sym"
    }

    fun signed(v: Double): String = (if (v > 0) "+" else if (v < 0) "−" else "") + eur(abs(v))

    fun pct(p: Double): String = (if (p > 0) "+" else if (p < 0) "−" else "") + formatDecimal(abs(p), 1, grouping = false) + "%"
}

/** A score: «72», «6,5», a dash when there is none. */
fun fmt1(v: Double?): String = v?.let { if (it % 1.0 == 0.0) it.toInt().toString() else formatDecimal(it, 1, grouping = false) } ?: "—"

/** A count with the locale's thousands separator. */
fun formatCount(n: Int): String = formatDecimal(n.toDouble(), 0, grouping = true)

private fun todayDay(): Long = SectionDates.localMoment(kotlin.time.Clock.System.now().epochSeconds).day

/** «today», «tomorrow», «in 3 days», «yesterday», «2 days ago», otherwise the short date; empty when [iso] is not a date. */
@Composable
internal fun relativeDayText(iso: String?, today: Long = todayDay()): String {
    val day = iso?.let { SectionDates.epochDay(it.take(10)) } ?: return ""
    val diff = (day - today).toInt()
    return when {
        diff == 0 -> stringResource(Res.string.life_today)
        diff == 1 -> stringResource(Res.string.life_tomorrow)
        diff == -1 -> stringResource(Res.string.life_yesterday)
        diff in 2..6 -> stringResource(Res.string.life_in_days, diff)
        diff in -6..-2 -> stringResource(Res.string.life_days_ago, -diff)
        else -> SectionDates.parts(iso.take(10))?.let { "${it.day} ${stringArrayResource(Res.array.sec_months_short)[it.month - 1]}" } ?: ""
    }
}

/** «19 Jul 2026» / «19 lug 2026»: chart axes and distant dates; empty when [iso] is not a date. */
internal fun dateShort(iso: String?, months: List<String>): String {
    val p = SectionDates.parts((iso ?: return "").take(10)) ?: return ""
    return "${p.day} ${months[p.month - 1]} ${p.year}"
}

/** `HH:mm` of an ISO date-time in the phone's zone; empty when it has no time. */
internal fun timeText(iso: String): String = AgendaMath.moment(iso)?.let { SectionDates.hm(it.minute) } ?: ""

/** «M» / «L»: the narrow weekday of a `YYYY-MM-DD`, «·» when it is not a date. */
@Composable
internal fun narrowWeekday(iso: String): String {
    val day = SectionDates.epochDay(iso.take(10)) ?: return "·"
    return stringArrayResource(Res.array.ag_weekdays_narrow)[AgendaMath.weekday(day)]
}
