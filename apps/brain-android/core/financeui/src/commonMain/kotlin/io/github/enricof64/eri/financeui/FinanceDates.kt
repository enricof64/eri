// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.financeui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import io.github.enricof64.eri.financeui.resources.*
import org.jetbrains.compose.resources.stringArrayResource

/** Dates as people read them (`24 Dec 2026`), never as the ISO form of the contract (`2026-12-24`). Pure, so the tests pin it. */
internal object FinanceDates {
    /** `2026-12-24` (or an ISO timestamp) → `24 Dec 2026` with the 12 short month names; anything that is not a date is returned as it came. */
    fun friendly(iso: String?, months: List<String>): String {
        if (iso.isNullOrBlank()) return ""
        if (iso.length < 10 || iso[4] != '-' || iso[7] != '-' || months.size != 12) return iso
        val y = iso.substring(0, 4)
        val m = iso.substring(5, 7).toIntOrNull() ?: return iso
        val d = iso.substring(8, 10).toIntOrNull() ?: return iso
        if (m !in 1..12 || d !in 1..31 || y.toIntOrNull() == null) return iso
        return "$d ${months[m - 1]} $y"
    }

    /** `2026-12-01`..`2026-12-31` → `1 Dec 2026 - 31 Dec 2026`; one day when both ends are the same or one is missing. */
    fun range(from: String?, to: String?, months: List<String>): String {
        val a = friendly(from, months)
        val b = friendly(to, months)
        return if (a.isEmpty() || a == b) b.ifEmpty { a } else if (b.isEmpty()) a else "$a - $b"
    }
}

/** The date writer of the current language, remembered: `val date = rememberFriendlyDate()` then `date(iso)`. */
@Composable
internal fun rememberFriendlyDate(): (String?) -> String {
    val months = stringArrayResource(Res.array.months_short)
    return remember(months) { { iso: String? -> FinanceDates.friendly(iso, months) } }
}
