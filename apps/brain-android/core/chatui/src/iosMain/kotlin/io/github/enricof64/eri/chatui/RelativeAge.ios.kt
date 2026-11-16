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
