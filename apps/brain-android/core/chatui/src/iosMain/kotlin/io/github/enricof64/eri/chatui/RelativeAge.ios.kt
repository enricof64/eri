// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import platform.Foundation.NSDate
import platform.Foundation.NSLocale
import platform.Foundation.preferredLanguages
import platform.Foundation.NSRelativeDateTimeFormatter
import platform.Foundation.NSRelativeDateTimeFormatterUnitsStyleAbbreviated
import platform.Foundation.dateWithTimeIntervalSince1970

actual fun relativeAge(epochSeconds: Double): String? {
    if (epochSeconds <= 0) return null
    // the interface language (what the app's strings follow), not the region format
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()
    val f = NSRelativeDateTimeFormatter().apply {
        unitsStyle = NSRelativeDateTimeFormatterUnitsStyleAbbreviated
        if (lang != null) locale = NSLocale(localeIdentifier = lang)
    }
    return f.localizedStringForDate(NSDate.dateWithTimeIntervalSince1970(epochSeconds), relativeToDate = NSDate())
}

// SPEC 515: to compile on a Mac. Same formatter as relativeAge, spelled out (Android's text is not abbreviated here).
actual fun relativeTimeSpan(epochSeconds: Double): String {
    val lang = NSLocale.preferredLanguages.firstOrNull()?.toString()
    val f = NSRelativeDateTimeFormatter().apply {
        unitsStyle = platform.Foundation.NSRelativeDateTimeFormatterUnitsStyleFull
        if (lang != null) locale = NSLocale(localeIdentifier = lang)
    }
    return f.localizedStringForDate(NSDate.dateWithTimeIntervalSince1970(epochSeconds), relativeToDate = NSDate())
}

// SPEC 515: to compile on a Mac.
@androidx.compose.runtime.Composable
actual fun rememberDateTimeLabel(): (epochSeconds: Double) -> String = androidx.compose.runtime.remember {
    { t: Double ->
        val f = platform.Foundation.NSDateFormatter().apply { setLocalizedDateFormatFromTemplate("EEE d MMM HH:mm") }
        f.stringFromDate(NSDate.dateWithTimeIntervalSince1970(t))
    }
}
