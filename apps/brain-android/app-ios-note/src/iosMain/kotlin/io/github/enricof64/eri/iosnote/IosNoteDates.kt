// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.iosnote

import io.github.enricof64.eri.notes.ui.NoteDates
import platform.Foundation.NSCalendar
import platform.Foundation.NSCalendarUnitDay
import platform.Foundation.NSCalendarUnitMonth
import platform.Foundation.NSCalendarUnitWeekday
import platform.Foundation.NSCalendarUnitYear
import platform.Foundation.NSDate
import platform.Foundation.NSDateFormatter
import platform.Foundation.NSLocale
import platform.Foundation.NSRelativeDateTimeFormatter
import platform.Foundation.currentLocale
import platform.Foundation.dateWithTimeIntervalSince1970
import platform.Foundation.timeIntervalSince1970

/** The list's dates from the phone's calendar and language (the iOS twin of Android's java.time / DateUtils). */
internal object IosNoteDates : NoteDates {
    private val cal get() = NSCalendar.currentCalendar
    private fun date(epoch: Long) = NSDate.dateWithTimeIntervalSince1970(epoch.toDouble())

    override fun weekStart(now: Long): Long {
        val d = date(now)
        val weekday = cal.component(NSCalendarUnitWeekday, fromDate = d).toInt() // 1 = Sunday
        val back = ((weekday - cal.firstWeekday.toInt()) + 7) % 7
        val start = cal.startOfDayForDate(d)
        val first = cal.dateByAddingUnit(NSCalendarUnitDay, value = -back.toLong(), toDate = start, options = 0u) ?: start
        return first.timeIntervalSince1970.toLong()
    }

    override fun year(epoch: Long) = cal.component(NSCalendarUnitYear, fromDate = date(epoch)).toInt()
    override fun month(epoch: Long) = cal.component(NSCalendarUnitMonth, fromDate = date(epoch)).toInt()

    override fun daysAgo(modified: Long, now: Long): Long {
        val a = cal.startOfDayForDate(date(modified))
        val b = cal.startOfDayForDate(date(now))
        return cal.components(NSCalendarUnitDay, fromDate = a, toDate = b, options = 0u).day
    }

    override fun monthName(month: Int): String {
        val f = NSDateFormatter()
        f.locale = NSLocale.currentLocale
        val names = f.standaloneMonthSymbols
        return (names.getOrNull((month - 1).coerceIn(0, 11)) as? String).orEmpty()
    }

    override fun shortDate(epoch: Long, withYear: Boolean): String {
        val f = NSDateFormatter()
        f.locale = NSLocale.currentLocale
        f.dateFormat = NSDateFormatter.dateFormatFromTemplate(if (withYear) "dMMMy" else "dMMM", 0u, NSLocale.currentLocale) ?: "d MMM"
        return f.stringFromDate(date(epoch)).replace(".", "")
    }

    override fun relative(modified: Long, now: Long): String {
        val f = NSRelativeDateTimeFormatter()
        f.locale = NSLocale.currentLocale
        return f.localizedStringForDate(date(modified), relativeToDate = date(now))
    }
}
