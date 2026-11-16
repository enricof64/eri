package io.github.enricof64.eri.chatui

import android.text.format.DateUtils

actual fun relativeAge(epochSeconds: Double): String? {
    if (epochSeconds <= 0) return null
    val ms = (epochSeconds * 1000).toLong()
    return DateUtils.getRelativeTimeSpanString(ms, System.currentTimeMillis(), DateUtils.MINUTE_IN_MILLIS, DateUtils.FORMAT_ABBREV_RELATIVE).toString()
}
