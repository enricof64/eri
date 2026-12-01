// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell.sections

import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.CallRecord
import io.github.enricof64.eri.shared.model.CallSummary
import io.github.enricof64.eri.shared.model.ContactDetail
import io.github.enricof64.eri.shared.model.ContactField
import io.github.enricof64.eri.shared.model.ContactNote
import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.FileDoc
import io.github.enricof64.eri.shared.model.FileHit
import io.github.enricof64.eri.shared.model.FileSearch
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceAccount
import io.github.enricof64.eri.shared.model.FinanceChange
import io.github.enricof64.eri.shared.model.FinanceGroup
import io.github.enricof64.eri.shared.model.FinancePoint
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.shared.model.IngestSource
import io.github.enricof64.eri.shared.model.ServiceHealth
import io.github.enricof64.eri.shared.model.SystemStatus
import io.github.enricof64.eri.shared.model.WikiDoc
import io.github.enricof64.eri.shared.model.WikiDocEntry
import io.github.enricof64.eri.shared.model.WikiDocs
import io.github.enricof64.eri.shared.model.WikiHit
import io.github.enricof64.eri.shared.model.WikiNotebook
import io.github.enricof64.eri.shared.model.WikiSearch
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.model.WeatherDay
import io.github.enricof64.eri.shared.model.WeatherNow
import io.github.enricof64.eri.today.TodayBackend
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
import io.github.enricof64.eri.shared.model.MemoryConflict
import io.github.enricof64.eri.shared.model.MemoryItem
import io.github.enricof64.eri.shared.model.MemoryProvenance
import io.github.enricof64.eri.shared.model.MemoryProvenanceUi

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

    // Memorie: a small mutable set, so the screens can be seen editing, confirming and deleting without a server
    private val mem = mutableListOf(
        MemoryItem("m1", memory = "Prefers tea over coffee in the afternoon", createdAt = today(),
            provenance = MemoryProvenance(kind = "stated", confirmedAt = today(), inferred = false)),
        MemoryItem("m2", memory = "The cottage key is under the blue flowerpot", createdAt = SectionDates.plusDays(today(), -5),
            provenance = MemoryProvenance(kind = "conversation", saidBy = "assistant", needsReview = true)),
        MemoryItem("m3", memory = "Sam's birthday is in March; likes board games", createdAt = SectionDates.plusDays(today(), -30),
            provenance = MemoryProvenance(kind = "document", title = "Family%20notes", page = 2, confidence = 0.82)),
        MemoryItem("m4", memory = "The internet bill is 29 euros a month", createdAt = SectionDates.plusDays(today(), -9),
            provenance = MemoryProvenance(
                kind = "document", title = "Contract", needsReview = true,
                conflicts = listOf(MemoryConflict(docId = "doc1", title = "Contract", page = 1, memoryValue = "29 euros", documentValue = "34 euros")),
            )),
    )
    private fun change(id: String, f: (MemoryItem) -> MemoryItem) { val i = mem.indexOfFirst { it.id == id }; if (i >= 0) mem[i] = f(mem[i]) }
    override suspend fun memories(query: String): List<MemoryItem> =
        mem.filter { query.isBlank() || query.lowercase() in it.memory.lowercase() }
    override suspend fun memoryReview(): List<MemoryItem> =
        MemoryProvenanceUi.sortReview(mem.filter { it.provenance?.needsReview == true })
    override suspend fun memory(id: String): MemoryItem = mem.first { it.id == id }
    override suspend fun addMemory(text: String) { mem.add(0, MemoryItem("m${mem.size + 10}", memory = text.trim(), createdAt = today(), provenance = MemoryProvenance(kind = "stated", confirmedAt = today(), inferred = false))) }
    override suspend fun updateMemory(id: String, text: String) {
        change(id) { it.copy(memory = text.trim(), provenance = MemoryProvenance(kind = "stated", confirmedAt = today(), inferred = false)) }
    }
    override suspend fun confirmMemory(id: String) { change(id) { MemoryProvenanceUi.confirmed(it, today()) } }
    override suspend fun useDocument(id: String, docId: String?) {
        change(id) { it.copy(memory = "The internet bill is 34 euros a month", provenance = MemoryProvenance(kind = "document", title = "Contract", confirmedAt = today())) }
    }
    override suspend fun deleteMemory(id: String) { mem.removeAll { it.id == id } }

    /** Invented events around today in three calendars, those of the asked range only (day, week and month all read this). */
    override suspend fun calendar(from: String, to: String): List<CalendarEvent> {
        fun d(n: Int) = SectionDates.plusDays(today(), n) ?: today()
        val all = listOf(
            CalendarEvent("e1", "Family", "Team sync", "${d(0)}T10:00:00", "${d(0)}T11:00:00"),
            CalendarEvent("e2", "Personal", "Dentist", "${d(0)}T16:30:00", "${d(0)}T17:15:00", location = "Main Street"),
            CalendarEvent("e2b", "Work", "Planning", "${d(0)}T10:30:00", "${d(0)}T12:00:00"),
            CalendarEvent("e3", "Family", "Library day", d(1), d(2), allDay = true),
            CalendarEvent("e4", "Personal", "Dinner with friends", "${d(3)}T19:30:00", "${d(3)}T22:00:00", location = "Corner restaurant"),
            CalendarEvent("e5", "Work", "Review", "${d(2)}T09:00:00", "${d(2)}T10:00:00"),
            CalendarEvent("e6", "Family", "Picnic", "${d(-2)}T12:30:00", "${d(-2)}T15:00:00"),
            CalendarEvent("e7", "Personal", "Piano lesson", "${d(6)}T17:00:00", "${d(6)}T18:00:00"),
            CalendarEvent("e8", "Work", "Workshop", "${d(9)}T09:30:00", "${d(9)}T13:00:00"),
            CalendarEvent("e9", "Personal", "Concert", "${d(14)}T20:00:00", "${d(14)}T22:30:00"),
        )
        return all.filter { it.start.take(10) < to && it.end.take(10).ifBlank { it.start.take(10) } >= from }
    }

    override suspend fun webBase(): String? = "https://eri.example"
    private val writtenJournal = mutableListOf<JournalEntry>()
    override suspend fun addJournal(text: String) { writtenJournal.add(0, JournalEntry("jw${writtenJournal.size}", text.trim(), JournalMetadata(date = today(), analysis = JournalAnalysis(summary = text.trim())))) }
    override suspend fun journal(): List<JournalEntry> = writtenJournal + listOf(
        JournalEntry("j1", "A slow, good day. Finished the garden bench.", JournalMetadata(date = today(), analysis = JournalAnalysis(summary = "A slow, good day: the garden bench is finished.", mood = "calm"))),
        JournalEntry("j2", "Rain all day, read a book.", JournalMetadata(date = SectionDates.plusDays(today(), -1), analysis = JournalAnalysis(summary = "Rainy day, spent reading.", mood = "relaxed"))),
    )
    override suspend fun contacts(query: String): List<ContactSummary> = listOf(
        ContactSummary("c1", completeName = "Alex Rivera", job = "Architect", company = "Studio North"),
        ContactSummary("c2", completeName = "Sam Taylor", description = "Neighbour, board games"),
        ContactSummary("c3", completeName = "Dr. Jordan Lee", job = "Dentist"),
    ).filter { query.isBlank() || query.lowercase() in it.label.lowercase() }

    override suspend fun contact(id: String) = ContactDetail(
        fields = listOf(ContactField("phone", "Mobile", "+00 000 000 000"), ContactField("email", "Email", "alex@example.org")),
        notes = listOf(ContactNote("n1", "Met at the library. Likes tea.")),
    )

    override suspend fun files(query: String) = FileSearch(
        query = query,
        results = listOf(
            FileHit("d1", "Heating invoice", "paperless", snippet = "Invoice for the heating season, paid in October."),
            FileHit("d2", "Garden plan", "nextcloud", snippet = "Beds, bench and the new apple tree."),
        ).filter { query.isBlank() || query.lowercase() in (it.title + it.snippet).lowercase() },
    )

    override suspend fun file(docId: String, source: String?) = FileDoc(docId, "Document", source, text = "Invented text of a document. It has a few lines.\n\nSecond paragraph.")

    override suspend fun wikiNotebooks() = listOf(WikiNotebook("nb1", "Home"), WikiNotebook("nb2", "Projects"))
    override suspend fun wikiDocs(notebook: String, path: String) = WikiDocs(notebook, path, listOf(WikiDocEntry("w1", "Garden", "/Garden", 1), WikiDocEntry("w2", "Recipes", "/Recipes", 0)))
    override suspend fun wikiSearch(query: String) = WikiSearch(query, listOf(WikiHit("w2", "Recipes", "/Recipes", "nb1", "Home", "Tomato soup and bread.")))
    override suspend fun wikiDoc(id: String) = WikiDoc(id, title = "Recipes", markdown = "# Recipes\n\nTomato soup, bread, and the tea blend.")

    override suspend fun system() = SystemStatus(
        "1.0", listOf(ServiceHealth("LiteLLM", true, 38.0), ServiceHealth("Documents", true, 55.0), ServiceHealth("Voice", false, null)),
        null, today(), listOf(IngestSource("paperless", "Paperless", "ok", true, 412, 3920, null, null), IngestSource("calendar", "Calendar", "ok", true, 96, 210, null, null)), null, emptyMap(),
    )

    override suspend fun finance() = Finance(
        total = 128_400.0, change30d = FinanceChange(delta = 2_150.0, pct = 1.7),
        accounts = listOf(FinanceAccount("a1", "Current account", "Cash", value = 8_400.0), FinanceAccount("a2", "Savings", "Cash", value = 40_000.0), FinanceAccount("a3", "Index fund", "Investments", value = 80_000.0)),
        groups = listOf(FinanceGroup("Cash", 48_400.0), FinanceGroup("Investments", 80_000.0)),
        history = listOf(124_000.0, 125_200.0, 124_800.0, 126_100.0, 127_000.0, 126_500.0, 128_400.0).mapIndexed { i, v -> FinancePoint("2026-10-0${i + 1}", v) },
    )

    override suspend fun health() = Health(
        latest = mapOf("recovery" to HealthScore(76.0), "sleep" to HealthScore(82.0), "strain" to HealthScore(11.4)),
        series = mapOf("recovery" to listOf(64.0, 71.0, 69.0, 74.0, 80.0, 72.0, 76.0).map { HealthScore(it) }),
    )

    override suspend fun calls() = listOf(
        CallRecord("k1", direction = "in", contactName = "Alex Rivera", startedAt = "${today()}T09:12:00", status = "done", summary = CallSummary(summary = "Agreed to meet on Thursday; will send the plan.", topics = listOf("meeting", "plan"))),
        CallRecord("k2", direction = "out", number = "+00 000 000 000", startedAt = "${SectionDates.plusDays(today(), -1)}T18:40:00", status = "done", summary = CallSummary(summary = "Booked the dentist.")),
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
