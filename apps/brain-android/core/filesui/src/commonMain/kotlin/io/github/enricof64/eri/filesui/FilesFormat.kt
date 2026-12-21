// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.filesui

/** Pure formatting, tested without a screen. No locale-dependent calls: commonMain has none. */
object FilesFormat {
    /** 1536 -> "1.5 KB". Decimal point always, so a test does not depend on the locale. */
    fun size(bytes: Long): String {
        if (bytes < 1024) return "$bytes B"
        val units = listOf("KB", "MB", "GB", "TB")
        var v = bytes.toDouble() / 1024
        var i = 0
        while (v >= 1024 && i < units.lastIndex) { v /= 1024; i++ }
        val tenth = (v * 10).toLong()
        val text = if (tenth % 10 == 0L || v >= 100) "${v.toLong()}" else "${tenth / 10}.${tenth % 10}"
        return "$text ${units[i]}"
    }

    /** Unix seconds -> `2026-12-21` (UTC), the same everywhere. */
    fun date(sec: Long): String {
        if (sec <= 0) return ""
        var days = sec / 86400
        // civil-from-days (Howard Hinnant), proleptic Gregorian
        days += 719468
        val era = (if (days >= 0) days else days - 146096) / 146097
        val doe = days - era * 146097
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val y = yoe + era * 400
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val year = if (m <= 2) y + 1 else y
        return "$year-${m.toString().padStart(2, '0')}-${d.toString().padStart(2, '0')}"
    }

    enum class Unit { NOW, MINUTES, HOURS, DAYS }
    data class Age(val unit: Unit, val n: Int)

    fun age(ms: Long): Age = when {
        ms < 60_000 -> Age(Unit.NOW, 0)
        ms < 3_600_000 -> Age(Unit.MINUTES, (ms / 60_000).toInt())
        ms < 86_400_000 -> Age(Unit.HOURS, (ms / 3_600_000).toInt())
        else -> Age(Unit.DAYS, (ms / 86_400_000).toInt())
    }
}
