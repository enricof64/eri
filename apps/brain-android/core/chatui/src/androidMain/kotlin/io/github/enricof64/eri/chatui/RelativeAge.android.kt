// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui

import android.text.format.DateUtils

actual fun relativeAge(epochSeconds: Double): String? {
    if (epochSeconds <= 0) return null
    val ms = (epochSeconds * 1000).toLong()
    return DateUtils.getRelativeTimeSpanString(ms, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
}

actual fun relativeTimeSpan(epochSeconds: Double): String =
    DateUtils.getRelativeTimeSpanString((epochSeconds * 1000).toLong(), System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS).toString()

@androidx.compose.runtime.Composable
actual fun rememberDateTimeLabel(): (epochSeconds: Double) -> String {
    val context = androidx.compose.ui.platform.LocalContext.current
    return androidx.compose.runtime.remember(context) {
        { t: Double ->
            DateUtils.formatDateTime(context, (t * 1000).toLong(),
                DateUtils.FORMAT_SHOW_DATE or DateUtils.FORMAT_SHOW_WEEKDAY or DateUtils.FORMAT_SHOW_TIME or DateUtils.FORMAT_ABBREV_ALL)
        }
    }
}
