// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.work

import androidx.compose.ui.window.DialogProperties
import kotlinx.datetime.LocalDate
import kotlinx.datetime.TimeZone
import kotlinx.datetime.atStartOfDayIn
import platform.Foundation.NSDate
import platform.Foundation.NSDateFormatter
import platform.Foundation.dateWithTimeIntervalSince1970

// SPEC 620: written on Linux (the klib compiles here); the strings are read on a Mac.
private fun formatted(date: LocalDate, template: String): String {
    // noon of that day on the phone's calendar: no time zone moves it to another day
    val noon = date.atStartOfDayIn(TimeZone.currentSystemDefault()).epochSeconds + 12 * 3600
    val f = NSDateFormatter().apply { setLocalizedDateFormatFromTemplate(template) }
    return f.stringFromDate(NSDate.dateWithTimeIntervalSince1970(noon.toDouble()))
}

actual fun workShortDate(date: LocalDate): String = formatted(date, "d MMM")

actual fun workWeekdayDay(date: LocalDate): String = formatted(date, "EEEE d")

actual fun workFullScreenDialog(): DialogProperties = DialogProperties(usePlatformDefaultWidth = false)
