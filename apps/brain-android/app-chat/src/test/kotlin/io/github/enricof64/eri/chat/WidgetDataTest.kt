// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.widget.TodayGlance
import io.github.enricof64.eri.chat.widget.TodaySource
import io.github.enricof64.eri.chat.widget.TodayWidgetRepository
import io.github.enricof64.eri.chat.widget.WidgetAgents
import io.github.enricof64.eri.chat.widget.WidgetStore
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.TodayTasks
import kotlinx.coroutines.test.runTest
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional calendar and tasks only.
class WidgetDataTest {
    private val zone = TimeZone.of("Europe/Paris")
    private val noon = LocalDateTime(2026, 10, 13, 12, 0).toInstant(zone).toEpochMilliseconds()

    private fun today(events: List<CalendarEvent> = emptyList(), tasks: TodayTasks = TodayTasks()) = Today(
        date = "2026-10-13", userId = "alice",
        events = Section(events), tasks = Section(tasks),
        birthdays = Section(emptyList()), reminders = Section(emptyList()), journal = Section(null),
    )

    private val events = listOf(
        CalendarEvent(summary = "Colazione", start = "2026-10-13T07:30:00Z", end = "2026-10-13T08:00:00Z"),
        CalendarEvent(summary = "Dentista", start = "2026-10-13T15:30:00+02:00", end = "2026-10-13T16:00:00+02:00"),
        CalendarEvent(summary = "Ferie", start = "2026-10-12", end = "2026-10-15", allDay = true),
        CalendarEvent(summary = "Domani", start = "2026-10-14T09:00:00+02:00"),
        CalendarEvent(summary = "Cena con Bob", start = "2026-10-13T20:00:00", end = "2026-10-13T22:00:00"),
        CalendarEvent(summary = "Palestra", start = "2026-10-13T18:00:00+02:00", end = "2026-10-13T19:00:00+02:00"),
    )

    @Test fun summaryKeepsTodayNotOverAllDayFirstAndTasksDue() {
        val g = TodayWidgetRepository.summarize(
            today(events, TodayTasks(
                overdue = listOf(BrainTask("1", "Pagare il bollo", dueDate = "2026-10-01")),
                dueSoon = listOf(
                    BrainTask("2", "Chiamare Alice", dueDate = "2026-10-13"),
                    BrainTask("3", "Più avanti", dueDate = "2026-10-18"),
                    BrainTask("4", "Oggi anche", dueDate = "2026-10-13T18:00:00"),
                    BrainTask("5", "E questo", dueDate = "2026-10-13"),
                ),
            )),
            "Risotto", noon, zone,
        )
        assertEquals(listOf("Ferie", "Dentista", "Palestra"), g.events.map { it.title })
        assertEquals(listOf(null, "15:30", "18:00"), g.events.map { it.time })
        assertEquals(listOf("Pagare il bollo", "Chiamare Alice", "Oggi anche"), g.tasks.map { it.title })
        assertTrue(g.tasks.first().overdue)
        assertEquals(1, g.tasksMore)
        assertEquals("Risotto", g.dinner)
        assertEquals("2026-10-13", g.date)
    }

    private class MapStore : WidgetStore {
        val m = HashMap<String, String>()
        override fun get(key: String) = m[key]
        override fun put(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    private class FakeSource(var profile: String? = "p1") : TodaySource {
        var calls = 0
        var fail = false
        var dinnerFails = false
        var today: Today? = null
        override fun profileId() = profile
        override suspend fun today(): Today { calls++; if (fail) error("offline"); return today!! }
        override suspend fun dinner(): String? { if (dinnerFails) error("no chef"); return "" }
    }

    @Test fun repositoryCachesRefreshesAndKeepsOldDataOnFailure() = runTest {
        var now = noon
        val src = FakeSource().apply { today = today(events) }
        val store = MapStore()
        val repo = TodayWidgetRepository(src, store, { now }, zone)

        val first = repo.load()
        assertEquals(1, src.calls)
        assertEquals("p1", first.profileId)
        assertEquals("", first.dinner, "nothing planned is not unknown")
        // fresh: no second call
        now += 5 * 60_000
        repo.load()
        assertEquals(1, src.calls)
        // forced, but the server is gone: the old data, marked failed
        src.fail = true
        val failed = repo.load(force = true)
        assertTrue(failed.failed)
        assertEquals(first.events, failed.events)
        // stale after 15 minutes: asks again
        src.fail = false
        src.dinnerFails = true
        now += 20 * 60_000
        val again = repo.load()
        assertEquals(3, src.calls)
        assertFalse(again.failed)
        assertNull(again.dinner, "a chef failure only hides the dinner")
    }

    @Test fun anotherProfileNeverSeesTheCacheAndNoProfileClearsIt() = runTest {
        val src = FakeSource().apply { today = today(events) }
        val store = MapStore()
        val repo = TodayWidgetRepository(src, store, { noon }, zone)
        repo.load()
        src.profile = "p2"
        assertNull(repo.cached())
        src.profile = null
        assertTrue(repo.load().noProfile)
        assertNull(store.get(TodayWidgetRepository.KEY))
    }

    @Test fun glanceAndAgentsSurviveTheStore() {
        val g = TodayGlance(date = "2026-10-13", dinner = "Zuppa", updatedAt = 5)
        assertEquals(g, TodayGlance.decode(TodayGlance.encode(g)))
        assertNull(TodayGlance.decode("not json"))
        val w = WidgetAgents.of("p1", listOf(
            ChatAgent(id = "a", name = "Uno", emoji = "🍝"), ChatAgent(id = "b", name = "", emoji = " "),
            ChatAgent(id = "c", name = "Tre"), ChatAgent(id = "d", name = "Quattro"),
        ))
        assertEquals(listOf("a", "b", "c"), w.agents.map { it.id })
        assertNull(w.agents[1].emoji)
        assertEquals(w, WidgetAgents.decode(WidgetAgents.encode(w)))
        assertEquals(WidgetAgents(), WidgetAgents.decode(null))
    }
}
