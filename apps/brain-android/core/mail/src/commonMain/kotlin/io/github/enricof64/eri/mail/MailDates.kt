// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

/** ISO 8601 to epoch milliseconds without a date library (the API sends `2026-12-01T10:36:00+00:00`, UTC). Howard Hinnant's days-from-civil. */
object MailDates {
    /** Epoch ms of `YYYY-MM-DD[THH:MM[:SS[.fff]]][Z|+HH:MM|-HH:MM]`; null when it is not a date. A date without a time is midnight UTC. */
    fun epochMs(iso: String?): Long? {
        if (iso == null || iso.length < 10 || iso[4] != '-' || iso[7] != '-') return null
        val y = iso.substring(0, 4).toIntOrNull() ?: return null
        val m = iso.substring(5, 7).toIntOrNull() ?: return null
        val d = iso.substring(8, 10).toIntOrNull() ?: return null
        if (m !in 1..12 || d !in 1..31) return null
        var h = 0; var mi = 0; var s = 0; var offMin = 0
        if (iso.length >= 16 && (iso[10] == 'T' || iso[10] == ' ')) {
            h = iso.substring(11, 13).toIntOrNull() ?: return null
            mi = iso.substring(14, 16).toIntOrNull() ?: return null
            var i = 16
            if (iso.length >= 19 && iso[16] == ':') { s = iso.substring(17, 19).toIntOrNull() ?: return null; i = 19 }
            if (i < iso.length && iso[i] == '.') { i++; while (i < iso.length && iso[i].isDigit()) i++ }
            if (i < iso.length) {
                val z = iso[i]
                if (z == '+' || z == '-') {
                    val oh = iso.substring(i + 1, minOf(i + 3, iso.length)).toIntOrNull() ?: return null
                    val om = if (iso.length >= i + 6) iso.substring(i + 4, i + 6).toIntOrNull() ?: 0 else 0
                    offMin = (if (z == '-') -1 else 1) * (oh * 60 + om)
                } else if (z != 'Z') return null
            }
        }
        val yy = if (m <= 2) y - 1 else y
        val era = (if (yy >= 0) yy else yy - 399) / 400
        val yoe = yy - era * 400
        val doy = (153 * (m + (if (m > 2) -3 else 9)) + 2) / 5 + d - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        val day = era * 146097L + doe - 719468L
        return ((day * 24 + h) * 60 + mi - offMin) * 60_000L + s * 1000L
    }

    /** `YYYY-MM-DDTHH:MM:SS+00:00` of an epoch ms (the form the server sends). */
    fun iso(ms: Long): String {
        val secs = Math2.floorDiv(ms, 1000L)
        val day = Math2.floorDiv(secs, 86_400L)
        val rem = (secs - day * 86_400L).toInt()
        val z = day + 719468L
        val era = (if (z >= 0) z else z - 146096) / 146097
        val doe = (z - era * 146097).toInt()
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val y = (yoe + era * 400).toInt() + if (m <= 2) 1 else 0
        fun p(n: Int, w: Int = 2) = n.toString().padStart(w, '0')
        return "${p(y, 4)}-${p(m)}-${p(d)}T${p(rem / 3600)}:${p(rem % 3600 / 60)}:${p(rem % 60)}+00:00"
    }

    private object Math2 { fun floorDiv(a: Long, b: Long): Long { val q = a / b; return if ((a % b != 0L) && ((a < 0) != (b < 0))) q - 1 else q } }

    const val DAY_MS = 86_400_000L
}
