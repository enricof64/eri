// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat.history

import io.github.enricof64.eri.shared.history.HistoryProject
import kotlinx.datetime.Instant
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toLocalDateTime

/**
 * What the «Add to project» sheet shows (pure, no UI): the rows a search leaves and the date under each name.
 * Every project of every space the person belongs to is a destination: see `ChatSpaceRules.groups`.
 */
object ProjectPickerRules {
    /** Projects whose name, or description, contains [query] (case-insensitive); a blank query keeps all. Order kept. */
    fun filter(projects: List<HistoryProject>, query: String): List<HistoryProject> {
        val q = query.trim().lowercase()
        if (q.isEmpty()) return projects
        return projects.filter { it.name.lowercase().contains(q) || it.description.lowercase().contains(q) }
    }

    /** «2 nov 2026» from the project's `updated_at` (epoch seconds); [months] are the 12 short names of the locale; null = unknown date. */
    fun dateLabel(updatedAtSeconds: Double?, months: List<String>, zone: TimeZone = TimeZone.currentSystemDefault()): String? {
        val s = updatedAtSeconds?.takeIf { it > 0 } ?: return null
        if (months.size != 12) return null
        val d = Instant.fromEpochMilliseconds((s * 1000).toLong()).toLocalDateTime(zone).date
        return "${d.dayOfMonth} ${months[d.monthNumber - 1]} ${d.year}"
    }
}
