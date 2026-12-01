// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import androidx.compose.runtime.Composable
import io.github.enricof64.eri.today.resources.*
import org.jetbrains.compose.resources.stringArrayResource
import org.jetbrains.compose.resources.stringResource
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * The words and numbers of the cards of Oggi that follow the platform's locale rules (SPEC 551). Android implements it on
 * `java.time` / `NumberFormat` (`AndroidTodayFormats`, next to `ItFormat` and `Money`, which ~12 other screens still use);
 * [CommonTodayFormats] is the platform-free version iOS has always had. One card each, two ways of spelling a date or a sum.
 */
interface TodayFormats {
    /** «Mon» for a forecast day, from its `YYYY-MM-DD`. */
    @Composable fun shortWeekday(dateIso: String): String

    /** «today», «tomorrow», «in 3 days», or a short date. */
    @Composable fun relativeDay(iso: String?): String

    /** «1.235 €». */
    @Composable fun money(v: Double): String

    /** «+1.235 €» / «−1.235 €» (a real minus sign). */
    @Composable fun signedMoney(v: Double): String

    /** «+1,3%» / «−1,3%». */
    @Composable fun signedPercent(p: Double): String

    /** A score of the health rings: «72», «6,5», a dash when there is none. */
    fun score(v: Double?): String

    /** The date at the right of the journal card's title, already upper case; null = no date. */
    @Composable fun journalDate(iso: String?): String?
}

/** The pure, resource-based formats: what the iOS app uses. */
object CommonTodayFormats : TodayFormats {
    @Composable override fun shortWeekday(dateIso: String): String =
        TodayRules.dateParts(dateIso)?.let { stringArrayResource(Res.array.today_weekdays_short)[it.weekday] } ?: ""

    @Composable override fun relativeDay(iso: String?): String {
        val p = TodayRules.dateParts(iso) ?: return ""
        return "${p.day} ${stringArrayResource(Res.array.today_months_short)[p.month - 1]}"
    }

    @Composable override fun money(v: Double): String {
        val n = groupDigits(v.roundToInt().toLong(), stringResource(Res.string.today_thousands))
        return stringResource(Res.string.today_money, n)
    }

    @Composable override fun signedMoney(v: Double): String =
        (if (v > 0) "+" else if (v < 0) "−" else "") + money(abs(v))

    @Composable override fun signedPercent(p: Double): String =
        (if (p > 0) "+" else if (p < 0) "−" else "") + oneDecimal(p, stringResource(Res.string.today_decimal)) + "%"

    override fun score(v: Double?): String =
        v?.let { (it * 10).roundToInt().let { r -> if (r % 10 == 0) "${r / 10}" else "${r / 10}.${r % 10}" } } ?: "—"

    @Composable override fun journalDate(iso: String?): String? = TodayRules.dateParts(iso)?.let {
        "${it.day} ${stringArrayResource(Res.array.today_months_short)[it.month - 1]}".uppercase()
    }
}

/** What an event row of the full Oggi needs on top: the clock and the calendar of the device. */
interface TodayDayFormats : TodayFormats {
    /** «Mercoledì 25 novembre» for the header; the current day when [iso] is null. */
    fun longDate(iso: String?): String

    /** «HH:mm» of an ISO date-time, in the device's zone; empty when it has no time. */
    fun time(iso: String): String

    fun isToday(iso: String): Boolean
}

/** Number text with a thousands separator: pure, the separator comes from the language. */
internal fun groupDigits(whole: Long, sep: String): String {
    val s = abs(whole).toString()
    val out = StringBuilder()
    s.forEachIndexed { i, ch -> if (i > 0 && (s.length - i) % 3 == 0) out.append(sep); out.append(ch) }
    return (if (whole < 0) "-" else "") + out
}

/** One decimal of a percentage without `String.format`: 1.26 → "1.3" (or "1,3"). */
internal fun oneDecimal(v: Double, decimal: String): String {
    val r = (abs(v) * 10).roundToInt()
    return "${r / 10}$decimal${r % 10}"
}
