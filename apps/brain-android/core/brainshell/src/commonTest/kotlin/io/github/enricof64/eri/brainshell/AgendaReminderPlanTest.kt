// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.AgendaReminderPlan
import io.github.enricof64.eri.shared.model.CalendarEvent
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals

class AgendaReminderPlanTest {
    private val zone = TimeZone.of("Europe/Rome")
    private fun at(y: Int, m: Int, d: Int, h: Int, min: Int) = LocalDateTime(y, m, d, h, min).toInstant(zone).epochSeconds
    private val now = at(2026, 11, 24, 10, 0)

    private fun e(uid: String, start: String, allDay: Boolean = false, location: String? = null) =
        CalendarEvent(uid = uid, summary = "Event $uid", start = start, allDay = allDay, location = location)

    @Test fun aTimedEventNotifiesFifteenMinutesBefore() {
        val r = AgendaReminderPlan.plan(listOf(e("a", "2026-11-24T14:30:00", location = "Office")), now, zone).single()
        assertEquals(at(2026, 11, 24, 14, 15), r.atEpochSec)
        assertEquals("14:30", r.hhmm)
        assertEquals("Office", r.location)
        assertEquals("Event a", r.title)
    }

    @Test fun anAllDayEventNotifiesAtEightThatMorning() {
        val r = AgendaReminderPlan.plan(listOf(e("b", "2026-11-26", allDay = true)), now, zone).single()
        assertEquals(at(2026, 11, 26, 8, 0), r.atEpochSec)
        assertEquals(null, r.hhmm)
    }

    @Test fun theLeadCanCrossMidnight() {
        val r = AgendaReminderPlan.plan(listOf(e("c", "2026-11-25T00:05:00")), now, zone).single()
        assertEquals(at(2026, 11, 24, 23, 50), r.atEpochSec)
    }

    @Test fun pastEventsAndOnesWhoseReminderIsPastAreDropped() {
        val events = listOf(e("old", "2026-11-24T08:00:00"), e("soon", "2026-11-24T10:10:00"), e("ok", "2026-11-24T10:20:00"))
        assertEquals(listOf("ok"), AgendaReminderPlan.plan(events, now, zone).map { it.title.removePrefix("Event ") })
    }

    @Test fun sortedCappedAndWithoutDuplicates() {
        val events = (1..40).map { e("e$it", "2026-11-25T${(it % 24).toString().padStart(2, '0')}:${(it % 60).toString().padStart(2, '0')}:00") } + e("e1", "2026-11-25T01:01:00")
        val plan = AgendaReminderPlan.plan(events, now, zone)
        assertEquals(AgendaReminderPlan.MAX, plan.size)
        assertEquals(plan.sortedBy { it.atEpochSec }, plan)
        assertEquals(plan.size, plan.map { it.id }.distinct().size)
    }

    @Test fun anUnreadableStartIsSkipped() {
        assertEquals(0, AgendaReminderPlan.plan(listOf(e("x", "soon")), now, zone).size)
    }
}
