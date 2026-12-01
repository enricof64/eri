// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.agenda.AgendaPlan
import io.github.enricof64.eri.shared.agenda.AgendaPrefs
import io.github.enricof64.eri.shared.agenda.PhoneEvent
import io.github.enricof64.eri.shared.model.BrainJson
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

class AgendaPlanTest {
    private val weekdays = listOf(0, 1, 2, 3, 4)

    @Test fun minuteOfDay() {
        assertEquals(435, AgendaPlan.minuteOfDay("07:15"))
        assertNull(AgendaPlan.minuteOfDay("7:15"))
        assertNull(AgendaPlan.minuteOfDay("24:00"))
        assertNull(AgendaPlan.minuteOfDay(null))
    }

    @Test fun uploadIsHalfAnHourBeforeTheBriefOnAChosenDay() {
        // Monday 06:00, brief 07:30 -> upload at 07:00, in 60 min
        assertEquals(60L, AgendaPlan.minutesUntilUpload(0, 360, "07:30", weekdays))
        // Monday 07:10 (upload time passed) -> Tuesday 07:00
        assertEquals(1440L - 10, AgendaPlan.minutesUntilUpload(0, 430, "07:30", weekdays))
        // Friday 08:00, weekdays only -> Monday 07:00
        assertEquals(2 * 1440L + 1440 - 60, AgendaPlan.minutesUntilUpload(4, 480, "07:30", weekdays))
        assertNull(AgendaPlan.minutesUntilUpload(0, 0, "07:30", emptyList()))
        assertNull(AgendaPlan.minutesUntilUpload(0, 0, "nope", weekdays))
    }

    @Test fun aLateRunSendsNothingAndTheTtlEndsAnHourAfterTheBrief() {
        assertEquals(90L * 60, AgendaPlan.ttlForNow(0, 420, "07:30", weekdays))     // 07:00 -> until 08:30
        assertEquals(AgendaPlan.MIN_TTL_S, AgendaPlan.ttlForNow(0, 505, "07:30", weekdays))
        assertNull(AgendaPlan.ttlForNow(0, 520, "07:30", weekdays))                  // after brief + 1 h
        assertNull(AgendaPlan.ttlForNow(5, 420, "07:30", weekdays))                  // Saturday not chosen
    }

    @Test fun onlyTickedCalendarsLeaveThePhone() {
        val ev = listOf(
            "1" to PhoneEvent("Riunione", "2026-10-13T10:00+02:00", calendar = "Lavoro"),
            "2" to PhoneEvent("Dentista", "2026-10-13T09:00+02:00", calendar = "Personale"),
            "1" to PhoneEvent("Call", "2026-10-13T08:00+02:00", calendar = "Lavoro"),
        )
        assertEquals(listOf("Call", "Riunione"), AgendaPlan.select(ev, setOf("1")).map { it.title })
        assertTrue(AgendaPlan.select(ev, emptySet()).isEmpty())
    }

    @Test fun prefsDecodeWithDefaults() {
        val p = BrainJson.decodeFromString(AgendaPrefs.serializer(),
            """{"enabled":true,"time":"07:15","days":[0,1],"sections":["events"],"phone_calendar":true,
               "window":{"from":"06:00","to":"11:00"},"phone":{"present":true,"count":3,"expires_at":1.7E9},"extra":1}""")
        assertEquals(true, p.enabled)
        assertTrue(p.phoneCalendar && p.phone.present && p.phone.count == 3)
        assertEquals(AgendaPlan.SECTIONS, p.allSections)
    }
}
