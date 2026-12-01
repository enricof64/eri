// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.agenda.AgendaWidgetBirthday
import io.github.enricof64.eri.shared.agenda.AgendaWidgetDay
import io.github.enricof64.eri.shared.agenda.AgendaWidgetEvent
import io.github.enricof64.eri.shared.agenda.AgendaWidgetTask
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull

class TodayRulesTest {
    private fun ev(start: Long, end: Long, allDay: Boolean = false, time: String? = "10:00", title: String = "t") =
        AgendaWidgetEvent(uid = title, title = title, allDay = allDay, time = if (allDay) null else time, startTs = start, endTs = end)

    @Test fun weekdaysOfKnownDates() {
        assertEquals(0, TodayRules.dateParts("2026-11-16")!!.weekday)   // Monday
        assertEquals(6, TodayRules.dateParts("2026-11-15")!!.weekday)   // Sunday
        assertEquals(1, TodayRules.dateParts("2024-02-27")!!.weekday)   // Tuesday
        assertEquals(3, TodayRules.dateParts("2024-02-29")!!.weekday)   // leap day, Thursday
        assertEquals(5, TodayRules.dateParts("2000-01-01")!!.weekday)   // Saturday
        assertEquals(2, TodayRules.dateParts("2100-03-03")!!.weekday)   // 2100 is not a leap year; Wednesday
    }

    @Test fun datePartsAcceptsIsoDateTimesAndRejectsNonsense() {
        val p = TodayRules.dateParts("2026-11-16T08:30:00+01:00")!!
        assertEquals(Triple(2026, 11, 16), Triple(p.year, p.month, p.day))
        assertNull(TodayRules.dateParts(null))
        assertNull(TodayRules.dateParts(""))
        assertNull(TodayRules.dateParts("2026-13-01"))
        assertNull(TodayRules.dateParts("2026-02-30"))
        assertNull(TodayRules.dateParts("2023-02-29"))
        assertNull(TodayRules.dateParts("16/11/2026"))
        assertNull(TodayRules.dateParts("2026-1-16x"))
    }

    @Test fun eventStates() {
        val now = 1_000L
        assertEquals(EventState.ALL_DAY, TodayRules.state(ev(0, 86_400, allDay = true), now))
        assertEquals(EventState.ENDED, TodayRules.state(ev(100, 900), now))
        assertEquals(EventState.ENDED, TodayRules.state(ev(100, 1_000), now))   // ends exactly now = over
        assertEquals(EventState.NOW, TodayRules.state(ev(900, 1_100), now))
        assertEquals(EventState.NOW, TodayRules.state(ev(1_000, 1_100), now))   // starts exactly now = running
        assertEquals(EventState.UPCOMING, TodayRules.state(ev(1_001, 1_100), now))
        // an event without an end (end_ts = 0) never counts as ended
        assertEquals(EventState.NOW, TodayRules.state(ev(900, 0), now))
    }

    @Test fun theWholeDayIsListedLikeOnAndroidEndedEventsStayInServerOrder() {
        val day = AgendaWidgetDay(events = listOf(
            ev(0, 86_400, allDay = true, title = "holiday"),
            ev(100, 500, title = "done"),
            ev(900, 1_500, title = "running"),
            ev(2_000, 2_600, title = "later"),
        ))
        assertEquals(listOf("holiday", "done", "running", "later"), TodayRules.visibleEvents(day, 1_000).map { it.title })
    }

    @Test fun countsEveryEventOfTheDayAndAddTheTasksThatDidNotFit() {
        val day = AgendaWidgetDay(
            events = listOf(ev(100, 500), ev(900, 1_500), ev(2_000, 2_600)),
            tasks = listOf(AgendaWidgetTask("1", "a", overdue = true), AgendaWidgetTask("2", "b"), AgendaWidgetTask("3", "c", overdue = true)),
            tasksMore = 2,
            birthdays = listOf(AgendaWidgetBirthday("9", "Ada", 30)),
        )
        assertEquals(DayCounts(events = 3, tasks = 5, overdue = 2, birthdays = 1), TodayRules.counts(day, 1_000))
    }

    @Test fun startedBeforeTodayIsAMultiDayEventNotAMidnightOne() {
        assertEquals(true, TodayRules.startedBeforeToday(ev(100, 900_000, time = "00:00")))
        assertEquals(false, TodayRules.startedBeforeToday(ev(100, 900, time = "10:00")))
        assertEquals(false, TodayRules.startedBeforeToday(ev(0, 86_400, allDay = true)))
    }

    @Test fun briefNeedsATextAndKeepsTheConversationOnlyWhenThereIsOne() {
        assertNull(TodayRules.brief(AgendaWidgetDay()))
        assertNull(TodayRules.brief(AgendaWidgetDay(summary = "   ")))
        assertEquals(BriefLine("Buongiorno", "c1"), TodayRules.brief(AgendaWidgetDay(summary = " Buongiorno ", conversationId = "c1")))
        assertEquals(BriefLine("x", null), TodayRules.brief(AgendaWidgetDay(summary = "x", conversationId = " ")))
    }

    @Test fun emptyDay() {
        assertEquals(false, TodayRules.isEmptyDay(AgendaWidgetDay(events = listOf(ev(100, 500))), 1_000))   // an ended event is still on the day
        assertEquals(true, TodayRules.isEmptyDay(AgendaWidgetDay(), 1_000))
        assertEquals(false, TodayRules.isEmptyDay(AgendaWidgetDay(tasks = listOf(AgendaWidgetTask("1", "a"))), 1_000))
        assertEquals(false, TodayRules.isEmptyDay(AgendaWidgetDay(summary = "hi"), 1_000))
    }

    @Test fun failedSectionsAreOnlyTheKnownOnes() {
        assertEquals(listOf("events", "tasks"), TodayRules.failedSections(AgendaWidgetDay(errors = listOf("events", "x", "tasks", "events"))))
    }
}
