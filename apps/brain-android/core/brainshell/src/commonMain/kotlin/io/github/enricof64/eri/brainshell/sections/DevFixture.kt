package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
import io.github.enricof64.eri.shared.model.MemoryItem

/**
 * DEBUG SEAM — a scripted [SectionsBackend] with invented data, for screenshots of the iOS shell without a server
 * (`-eriDevFixture YES`, see `:app-ios-brain`). Never wired in a release build.
 */
class FixtureSectionsBackend(private val today: () -> String) : SectionsBackend {
    private val read = mutableSetOf("n4")

    private fun notes() = listOf(
        InboxNotification("n1", "briefing", "Morning brief", "A quiet day: one meeting, two tasks.", createdAt = epoch(0) + 7 * 3600.0, read = "n1" in read),
        InboxNotification("n2", "reminder", "Water the plants", "You asked to be reminded this evening.", createdAt = epoch(0) + 6 * 3600.0, read = "n2" in read),
        InboxNotification("n3", "alert", "Backup finished with a warning", "One folder was skipped.", createdAt = epoch(-1) + 22 * 3600.0, read = "n3" in read),
        InboxNotification("n4", "message", "New message from Sam", "Are we still on for Friday?", createdAt = epoch(-2) + 9 * 3600.0, read = "n4" in read),
    )

    private fun epoch(offsetDays: Int): Double {
        val iso = SectionDates.plusDays(today(), offsetDays) ?: today()
        val p = SectionDates.parts(iso)!!
        // days since 1970 through the same date maths, in seconds
        var d = 0L
        var y = 1970
        while (y < p.year) { d += if ((y % 4 == 0 && y % 100 != 0) || y % 400 == 0) 366 else 365; y++ }
        val dim = intArrayOf(31, if ((p.year % 4 == 0 && p.year % 100 != 0) || p.year % 400 == 0) 29 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
        for (m in 1 until p.month) d += dim[m - 1]
        return (d + p.day - 1) * 86_400.0
    }

    override suspend fun notifications(before: Double?) = InboxPage(notes(), unread = notes().count { !it.read })
    override suspend fun unread() = notes().count { !it.read }
    override suspend fun markRead(id: String) { read += id }
    override suspend fun markAllRead() { read += listOf("n1", "n2", "n3", "n4") }

    override suspend fun memories(query: String): List<MemoryItem> = listOf(
        MemoryItem("m1", memory = "Prefers tea over coffee in the afternoon", createdAt = today()),
        MemoryItem("m2", memory = "The cottage key is under the blue flowerpot", createdAt = SectionDates.plusDays(today(), -5)),
        MemoryItem("m3", memory = "Sam's birthday is in March; likes board games", createdAt = SectionDates.plusDays(today(), -30)),
        MemoryItem("m4", memory = "Library books are due every second Thursday", createdAt = SectionDates.plusDays(today(), -9)),
    ).filter { query.isBlank() || query.lowercase() in it.memory.lowercase() }

    override suspend fun calendar(from: String, to: String): List<CalendarEvent> = listOf(
        CalendarEvent("e1", summary = "Team sync", start = "${from}T10:00:00", end = "${from}T11:00:00"),
        CalendarEvent("e2", summary = "Dentist", start = "${from}T16:30:00", end = "${from}T17:15:00", location = "Main Street"),
        CalendarEvent("e3", summary = "Library day", start = "${SectionDates.plusDays(from, 1)}", end = "${SectionDates.plusDays(from, 1)}", allDay = true),
        CalendarEvent("e4", summary = "Dinner with friends", start = "${SectionDates.plusDays(from, 3)}T19:30:00", end = "${SectionDates.plusDays(from, 3)}T22:00:00", location = "Corner restaurant"),
    )

    override suspend fun journal(): List<JournalEntry> = listOf(
        JournalEntry("j1", "A slow, good day. Finished the garden bench.", JournalMetadata(date = today(), analysis = JournalAnalysis(summary = "A slow, good day: the garden bench is finished.", mood = "calm"))),
        JournalEntry("j2", "Rain all day, read a book.", JournalMetadata(date = SectionDates.plusDays(today(), -1), analysis = JournalAnalysis(summary = "Rainy day, spent reading.", mood = "relaxed"))),
    )
}
