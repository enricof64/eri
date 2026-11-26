package io.github.enricof64.eri.news

import io.github.enricof64.eri.brainshell.news.NewsKv

import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.news.NewsLastEdition
import io.github.enricof64.eri.shared.news.NewsPrefs
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZonedDateTime
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlinx.coroutines.test.runTest

/** SPEC §177: the «ERI Brain» widget's Briefing (invented data). */
class BriefingTest {
    private class MapKv : NewsKv {
        val store = mutableMapOf<String, String>()
        override fun get(key: String): String? = store[key]
        override fun put(key: String, value: String?) {
            if (value == null) store.remove(key) else store[key] = value
        }
    }

    private class FakeRemote(var pid: String? = "p1", var day: AgendaWidgetDay = DAY) : BriefingRemote {
        var calls = 0
        var fail = false
        override fun profileId() = pid
        override suspend fun day(): AgendaWidgetDay {
            calls++
            if (fail) error("offline")
            return day
        }
    }

    companion object {
        val ZONE: ZoneId = ZoneId.of("Europe/Paris")
        fun at(h: Int, m: Int = 0, day: Int = 13): Long = ZonedDateTime.of(2026, 10, day, h, m, 0, 0, ZONE).toInstant().toEpochMilli()
        private fun ts(h: Int, m: Int = 0) = at(h, m) / 1000

        val DAY = AgendaWidgetDay(
            date = "2026-10-13", fp = "f1",
            events = listOf(
                AgendaWidgetEvent("e0", "Ferie Sam", allDay = true, startTs = ts(0), endTs = ts(0) + 86400),
                AgendaWidgetEvent("e1", "Dentista", place = "Via Esempio 1", time = "09:30", endTime = "10:30", startTs = ts(9, 30), endTs = ts(10, 30)),
                AgendaWidgetEvent("e2", "Corsa", time = "18:00", startTs = ts(18), endTs = ts(18)),
            ),
            tasks = listOf(AgendaWidgetTask("7", "Pagare bollo", overdue = true), AgendaWidgetTask("t2", "Chiamare idraulico", time = "14:00")),
            birthdays = listOf(AgendaWidgetBirthday("3", "Marie", 40)),
            weather = "Sereno, 14°",
        )
    }

    // ── the wire ────────────────────────────────────────────────────────────

    @Test
    fun parsesTheServerAnswer() {
        val json = """{"date":"2026-10-13","generated_at":1,"fp":"ab","events":[{"uid":"e1","title":"Dentista",
            "place":"Via Esempio 1","all_day":false,"time":"09:30","end_time":"10:30","start_ts":10,"end_ts":20}],
            "tasks":[{"id":"7","title":"Pagare bollo","overdue":true,"time":null}],"tasks_more":2,
            "birthdays":[{"id":"3","name":"Marie","age":40}],"reminders":[{"id":"1","title":"Rinnovo"}],
            "weather":"Sereno","summary":"Giornata leggera","conversation_id":"c1","errors":[],"future":1}"""
        val d = BrainJson.decodeFromString(AgendaWidgetDay.serializer(), json)
        assertEquals("09:30", d.events.single().time)
        assertEquals(2, d.tasksMore)
        assertEquals("c1", d.conversationId)
        val p = BrainJson.decodeFromString(NewsPrefs.serializer(),
            """{"last_edition":{"date":"2026-10-13","edition":"morning","title":"T","points":["a","b"],"conversation_id":"n1"}}""")
        assertEquals(listOf("a", "b"), p.lastEdition?.points)
    }

    // ── assembly for display ────────────────────────────────────────────────

    @Test
    fun endedEventsDisappearWithoutAFetch() {
        assertEquals(listOf("e0", "e1", "e2"), BriefingView.upcoming(DAY, at(8)).map { it.uid })
        assertEquals(listOf("e0", "e2"), BriefingView.upcoming(DAY, at(11)).map { it.uid })
        // no end: 30 minutes
        assertEquals(listOf("e0", "e2"), BriefingView.upcoming(DAY, at(18, 20)).map { it.uid })
        assertEquals(listOf("e0"), BriefingView.upcoming(DAY, at(18, 31)).map { it.uid })
        assertEquals("e1", BriefingView.next(DAY, at(8))?.uid)
        assertEquals("e0", BriefingView.next(DAY, at(19))?.uid)
        assertTrue(BriefingView.running(DAY.events[1], at(10)))
        assertFalse(BriefingView.running(DAY.events[0], at(10)))
    }

    @Test
    fun labels() {
        assertEquals("09:30–10:30", BriefingView.whenLabel(DAY.events[1]))
        assertEquals("18:00", BriefingView.whenLabel(DAY.events[2]))
        assertEquals("Tutto il giorno", BriefingView.whenLabel(DAY.events[0]))
        assertEquals("2 task · 1 compleanno", BriefingView.counts(DAY))
        assertNull(BriefingView.counts(AgendaWidgetDay()))
        assertEquals("Martedì 13 ottobre", BriefingView.dateTitle("2026-10-13"))
        assertEquals("Buongiorno", BriefingView.greeting(LocalTime.of(8, 0)))
        assertEquals("Buonasera", BriefingView.greeting(LocalTime.of(20, 0)))
        assertTrue(BriefingView.quietHours(LocalTime.of(23, 30)))
        assertFalse(BriefingView.quietHours(LocalTime.of(7, 0)))
    }

    @Test
    fun newsletterTitle() {
        val ed = NewsLastEdition(date = "2026-10-13", edition = "morning")
        assertEquals("Edizione del mattino", NewsDesign.newsletterTitle(ed, "2026-10-13"))
        assertEquals("Edizione della sera · ieri", NewsDesign.newsletterTitle(ed.copy(edition = "evening", date = "2026-10-12"), "2026-10-13"))
    }

    // ── fetch and redraw decisions ──────────────────────────────────────────

    @Test
    fun cacheWhileFreshThenServer() = runTest {
        var now = at(8)
        val remote = FakeRemote()
        val repo = BriefingRepository(remote, MapKv(), { now }, ZONE)
        repo.load()
        repo.load()
        assertEquals(1, remote.calls)                         // fresh: cache
        now = at(8, 11)
        repo.load()
        assertEquals(2, remote.calls)                         // stale: server
        repo.load(force = true)
        assertEquals(3, remote.calls)
        now = at(8, day = 14)
        repo.load()
        assertEquals(4, remote.calls)                         // another day: server even if young
    }

    @Test
    fun failureKeepsTheDayMarkedOffline() = runTest {
        val remote = FakeRemote()
        val repo = BriefingRepository(remote, MapKv(), { at(8) }, ZONE)
        repo.load()
        remote.fail = true
        val s = repo.load(force = true)
        assertTrue(s.failed)
        assertEquals("f1", s.day?.fp)
    }

    @Test
    fun otherProfileNeverShown() = runTest {
        val remote = FakeRemote()
        val kv = MapKv()
        val repo = BriefingRepository(remote, kv, { at(8) }, ZONE)
        repo.load()
        remote.pid = "p2"
        assertNull(repo.cached())
        remote.pid = null
        assertTrue(repo.load().noProfile)
        assertNull(kv.store[BriefingRepository.KEY])
    }

    @Test
    fun redrawOnlyWhenWhatIsShownChanges() = runTest {
        var now = at(8)
        val remote = FakeRemote()
        val repo = BriefingRepository(remote, MapKv(), { now }, ZONE)
        assertTrue(repo.needsRedraw(repo.load()))             // first draw
        assertFalse(repo.needsRedraw(repo.load(force = true))) // same day, same fp: nothing to do
        remote.day = DAY.copy(fp = "f2", events = DAY.events.drop(1)) // an event cancelled
        assertTrue(repo.needsRedraw(repo.load(force = true)))
        assertFalse(repo.needsRedraw(repo.load(force = true)))
        now = at(10, 45)                                      // the dentist is over
        assertTrue(repo.needsRedraw(repo.load(force = true)))
        remote.day = remote.day.copy(tasks = emptyList())     // a task done
        assertTrue(repo.needsRedraw(repo.load(force = true)))
        remote.fail = true                                    // offline: the label appears
        assertTrue(repo.needsRedraw(repo.load(force = true)))
    }

    // ── the compact widget's view (chip selection persistence) ──────────────

    @Test
    fun briefingFirstInTheMorningUntilAnotherChoice() {
        var now = at(7)
        val kv = MapKv()
        val views = WidgetViewStore(kv) { now }
        assertEquals(WidgetView.BRIEFING, views.effective(ZONE))        // morning, never chosen
        now = at(15)
        assertEquals(WidgetView.NEWS, views.effective(ZONE))            // afternoon default: the news
        views.choose(WidgetView.BRIEFING)
        assertEquals(WidgetView.BRIEFING, views.effective(ZONE))        // remembered
        now = at(7, day = 14)
        views.choose(WidgetView.NEWS)                                   // picked news this morning
        assertEquals(WidgetView.NEWS, views.effective(ZONE))
        now = at(7, day = 15)                                           // next morning: Briefing again
        assertEquals(WidgetView.BRIEFING, views.effective(ZONE))
        now = at(12, day = 15)
        assertEquals(WidgetView.NEWS, views.effective(ZONE))            // after the morning: the last choice
        // persisted: a new store over the same prefs reads the same
        assertEquals(WidgetView.NEWS, WidgetViewStore(kv) { now }.effective(ZONE))
    }

    @Test
    fun morningAutoCanBeTurnedOff() {
        val kv = MapKv()
        val views = WidgetViewStore(kv) { at(7) }
        views.setMorningAuto(false)
        assertFalse(views.state().morningAuto)
        assertEquals(WidgetView.NEWS, views.effective(ZONE))
        views.choose(WidgetView.BRIEFING)
        assertEquals(WidgetView.BRIEFING, views.effective(ZONE))
    }
}
