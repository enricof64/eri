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

    /** Unix seconds -> `2026-12-21` (UTC), the same everywhere. For logs and tests: a screen shows [label] instead. */
    fun date(sec: Long): String {
        val (y, m, d) = civil(sec) ?: return ""
        return "$y-${m.toString().padStart(2, '0')}-${d.toString().padStart(2, '0')}"
    }

    /** `26 Dec 2026` in the person's words: [months] are the 12 short names of the current language, day first. Empty for an unknown time. */
    fun label(sec: Long, months: List<String>): String {
        val (y, m, d) = civil(sec) ?: return ""
        return "$d ${months.getOrNull(m - 1) ?: m.toString()} $y"
    }

    /** Size and date of a file row in one compact line: `1.5 MB · 26 Dec 2026` (just the size when the date is unknown). */
    fun rowSummary(bytes: Long, sec: Long, months: List<String>): String {
        val d = label(sec, months)
        return if (d.isEmpty()) size(bytes) else size(bytes) + " \u00b7 " + d
    }

    /** (year, month 1-12, day) in UTC, or null when [sec] is not a real time. */
    fun civil(sec: Long): Triple<Int, Int, Int>? {
        if (sec <= 0) return null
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
        return Triple(year.toInt(), m.toInt(), d.toInt())
    }

    enum class Unit { NOW, MINUTES, HOURS, DAYS }
    data class Age(val unit: Unit, val n: Int)

    fun age(ms: Long): Age = when {
        ms < 60_000 -> Age(Unit.NOW, 0)
        ms < 3_600_000 -> Age(Unit.MINUTES, (ms / 60_000).toInt())
        ms < 86_400_000 -> Age(Unit.HOURS, (ms / 3_600_000).toInt())
        else -> Age(Unit.DAYS, (ms / 86_400_000).toInt())
    }

    /**
     * A long name shortened in the MIDDLE, keeping the start and the end (the extension and what distinguishes two numbered files):
     * `AVIS_PEA_3000_2026_12_contratto_definitivo_firmato.pdf` -> `AVIS_PEA_3000_2026_1…o_firmato.pdf`. Names up to [max] are unchanged.
     */
    fun shortName(name: String, max: Int = 56): String {
        if (name.length <= max || max < 8) return name
        val dot = name.lastIndexOf('.')
        val ext = if (dot > 0 && name.length - dot <= 8) name.substring(dot) else ""
        val stem = name.substring(0, name.length - ext.length)
        val room = max - ext.length - 1
        val tail = (room * 2 / 5).coerceAtLeast(3)
        val head = (room - tail).coerceAtLeast(3)
        return stem.take(head) + "\u2026" + stem.takeLast(tail) + ext
    }
}
