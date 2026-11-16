package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceChange
import io.github.enricof64.eri.shared.model.FinancePoint
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.model.WeatherDay
import io.github.enricof64.eri.shared.model.WeatherNow
import io.github.enricof64.eri.today.TodayBackend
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

/** DEBUG SEAM — invented data for «Oggi» (the day and the extra cards), for screenshots without a server (`-eriDevFixture YES`). */
class FixtureTodayBackend(private val today: () -> String) : TodayBackend {
    private fun ts(h: Int, m: Int = 0): Long = (SectionDates.epochDay(today()) ?: 0L) * 86_400L + h * 3_600L + m * 60L
    private val sections = FixtureSectionsBackend(today)

    override suspend fun day() = AgendaWidgetDay(
        date = today(), generatedAt = 1, fp = "fixture",
        events = listOf(
            AgendaWidgetEvent("e1", "Team sync", null, false, "10:00", "11:00", ts(10), ts(11)),
            AgendaWidgetEvent("e2", "Dentist", "Main Street", false, "16:30", "17:15", ts(16, 30), ts(17, 15)),
        ),
        tasks = listOf(AgendaWidgetTask("t1", "Water the plants"), AgendaWidgetTask("t2", "Send the invoice", overdue = true)),
        birthdays = listOf(AgendaWidgetBirthday("b1", "Sam", 34)),
        weather = "Sunny, 18°", summary = "A quiet day: one meeting, two tasks.",
    )
    override suspend fun setTaskDone(id: String, done: Boolean) {}
    override suspend fun weather() = Weather(
        place = "Home", current = WeatherNow(temp = 18.0, feels = 17.0, code = 1, text = "Mostly sunny", wind = 12.0),
        daily = (0 until 4).map { WeatherDay(SectionDates.plusDays(today(), it) ?: today(), if (it == 2) 61 else 1, "", 9.0 + it, 19.0 - it, if (it == 2) 60 else 0) },
    )
    override suspend fun notifications() = sections.notifications(null)
    override suspend fun journal() = sections.journal().firstOrNull()
    override suspend fun finance() = Finance(
        total = 128_400.0, change30d = FinanceChange(delta = 2_150.0, pct = 1.7),
        history = listOf(124_000.0, 125_200.0, 124_800.0, 126_100.0, 127_000.0, 126_500.0, 128_400.0).mapIndexed { i, v -> FinancePoint("2026-10-0${i + 1}", v) },
    )
    override suspend fun health() = Health(latest = mapOf("recovery" to HealthScore(76.0), "sleep" to HealthScore(82.0), "strain" to HealthScore(11.4)))
}
