// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.sync.offline

import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.MemoryItem
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive

/**
 * The pack seen through the models the online screens read (Memorie, Contatti, Agenda): the same screens show the copy on the
 * phone with no code of their own. Search is a plain case-insensitive "contains" (the server's semantic search needs the server).
 */
object PackViews {
    /** Pinned memories first, then the recent ones; [query] blank = all. */
    fun memories(pack: OfflinePack, query: String): List<MemoryItem> {
        val q = query.trim().lowercase()
        return (pack.memories.pinned + pack.memories.recent)
            .filter { q.isEmpty() || it.text.lowercase().contains(q) || it.tags.any { t -> t.lowercase().contains(q) } }
            .map { m ->
                MemoryItem(
                    id = m.id,
                    memory = m.text,
                    metadata = JsonObject(buildMap {
                        m.category?.let { put("category", JsonPrimitive(it)) }
                        if (m.tags.isNotEmpty()) put("tags", JsonArray(m.tags.map(::JsonPrimitive)))
                    }),
                    updatedAt = m.updatedAt,
                )
            }
    }

    /** The contacts whose name or note contains [query], by name. */
    fun contacts(pack: OfflinePack, query: String, limit: Int): List<ContactSummary> {
        val q = query.trim().lowercase()
        return pack.contacts
            .filter { c -> q.isEmpty() || listOfNotNull(c.completeName, c.name, c.firstName, c.nickname, c.description).any { it.lowercase().contains(q) } }
            .map { ContactSummary(id = it.id, completeName = it.completeName, name = it.name, firstName = it.firstName, description = it.description) }
            .sortedBy { it.label.lowercase() }
            .take(limit)
    }

    /** The events that touch [from, to) (ISO dates, `to` excluded), in start order. Only today and the next 30 days are in the pack. */
    fun calendar(pack: OfflinePack, from: String, to: String): List<CalendarEvent> =
        pack.calendar.filter { e ->
            val start = e.start.take(10)
            val end = e.end.take(10).ifEmpty { start }
            start.isNotEmpty() && start < to && end >= from
        }.sortedBy { it.start }
}
