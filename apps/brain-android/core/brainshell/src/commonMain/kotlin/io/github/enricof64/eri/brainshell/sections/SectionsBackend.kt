package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryQuery

/** What the iOS sections read from the server: a seam so the controllers are tested without a network. */
interface SectionsBackend {
    suspend fun notifications(before: Double? = null): InboxPage
    suspend fun unread(): Int
    suspend fun markRead(id: String)
    suspend fun markAllRead()
    suspend fun memories(query: String): List<MemoryItem>
    suspend fun calendar(from: String, to: String): List<CalendarEvent>
    suspend fun journal(): List<JournalEntry>
}

/** The real thing: the active profile's `SectionsApi` (the same calls as Android's sections). */
class RepositorySectionsBackend(private val repository: BrainRepository) : SectionsBackend {
    override suspend fun notifications(before: Double?): InboxPage = repository.sections().notifications(before = before)
    override suspend fun unread(): Int = repository.sections().notificationsUnread()
    override suspend fun markRead(id: String) { repository.sections().markNotificationRead(id) }
    override suspend fun markAllRead() { repository.sections().markAllNotificationsRead() }
    override suspend fun memories(query: String): List<MemoryItem> = repository.sections().memories(MemoryQuery(text = query))
    override suspend fun calendar(from: String, to: String): List<CalendarEvent> = repository.sections().calendar(from, to).events
    override suspend fun journal(): List<JournalEntry> = repository.sections().journal()
}
