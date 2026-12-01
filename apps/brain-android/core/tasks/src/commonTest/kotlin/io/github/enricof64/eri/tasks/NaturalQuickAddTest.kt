// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.tasks

import io.github.enricof64.eri.tasks.domain.DueValue
import io.github.enricof64.eri.tasks.domain.NaturalQuickAdd
import kotlinx.datetime.LocalDate
import kotlinx.datetime.LocalDateTime
import kotlinx.datetime.LocalTime
import kotlinx.datetime.TimeZone
import kotlinx.datetime.toInstant
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue
import kotlin.time.Instant

/**
 * Quick add in Italian (and English), on the common parser (also run on the iOS simulator: the regexes use lookbehind and
 * `\p{L}`). Same cases as the Android `QuickAddParserTest`. «Now» = Tuesday 13 October 2026, 10:00, Rome.
 */
class NaturalQuickAddTest {
    private val zone = TimeZone.of("Europe/Rome")
    private val now: Instant = LocalDateTime(2026, 10, 13, 10, 0).toInstant(zone)
    private val lists = listOf("Casa", "Lavoro", "Lista spesa")

    private fun p(s: String, at: Instant = now) = NaturalQuickAdd.parse(s, at, zone, lists)
    private fun at(y: Int, m: Int, d: Int, h: Int, min: Int = 0) = DueValue(LocalDate(y, m, d), LocalTime(h, min), zone)
    private fun day(y: Int, m: Int, d: Int) = DueValue(LocalDate(y, m, d), null, zone)

    @Test fun theExampleFromTheBrief() {
        val q = p("pagare bolletta venerdì alle 18 #casa !alta ogni mese")
        assertEquals("Pagare bolletta", q.title)
        assertEquals(at(2026, 10, 16, 18), q.due)
        assertEquals("Casa", q.listName)
        assertEquals(3, q.priority)
        assertEquals("FREQ=MONTHLY", q.rrule)
        assertEquals(0, q.reminderMin, "a time means a reminder at that time")
        assertFalse(q.uncertain)
    }

    @Test fun relativeDays() {
        assertEquals(day(2026, 10, 14), p("chiamare Marco domani").due)
        assertEquals("Chiamare Marco", p("chiamare Marco domani").title)
        assertEquals(day(2026, 10, 15), p("dopodomani lavatrice").due)
        assertEquals(day(2026, 10, 13), p("oggi spesa").due)
        assertEquals(at(2026, 10, 13, 20), p("cena stasera").due)
        assertEquals(day(2026, 10, 16), p("consegna entro venerdì").due)
        assertEquals("Consegna", p("consegna entro venerdì").title)
        assertEquals(day(2026, 10, 27), p("report tra 2 settimane !media").due)
        assertEquals(2, p("report tra 2 settimane !media").priority)
        assertEquals(day(2026, 10, 20), p("fra una settimana dentista").due)
        assertEquals(day(2026, 10, 31), p("affitto a fine mese").due)
        assertEquals(day(2026, 10, 19), p("riunione settimana prossima").due)
        assertEquals(day(2026, 10, 17), p("sabato prossimo pulizie").due)
        assertEquals(day(2026, 10, 17), p("giardino nel weekend").due)
        assertEquals("Giardino", p("giardino nel weekend").title)
    }

    @Test fun sameWeekdayMeansNextWeek() {
        val friday = LocalDateTime(2026, 10, 16, 9, 0).toInstant(zone)
        assertEquals(day(2026, 10, 23), p("palestra venerdì", friday).due)
    }

    @Test fun explicitDates() {
        assertEquals(at(2026, 10, 15, 9, 30), p("dentista il 15 alle 9:30").due)
        assertEquals(day(2026, 11, 15), p("rinnovare passaporto 15/11").due)
        assertEquals(day(2027, 3, 1), p("tagliando 1/3").due, "already passed this year → next year")
        assertEquals(day(2026, 12, 3), p("regalo per Bob 3 dicembre @regali").due)
        assertEquals(listOf("regali"), p("regalo per Bob 3 dicembre @regali").labels)
        assertEquals("Regalo per Bob", p("regalo per Bob 3 dicembre @regali").title)
        assertEquals(day(2027, 3, 15), p("bollo 15 mar").due, "«mar» with a day is March, not Tuesday")
        assertEquals(day(2027, 1, 20), p("visita 20/01/2027").due)
        assertEquals(day(2026, 11, 2), p("il 2 assicurazione").due)
    }

    @Test fun timesAlone() {
        assertEquals(at(2026, 10, 13, 21), p("chiamare mamma alle 21").due)
        assertEquals(at(2026, 10, 14, 8), p("colazione alle 8").due, "8:00 has passed: tomorrow")
        assertEquals(at(2026, 10, 14, 15), p("domani pomeriggio parrucchiere").due)
        assertEquals(at(2026, 10, 14, 21), p("domani alle 9 di sera film").due)
        assertEquals(at(2026, 10, 13, 12), p("pranzo a mezzogiorno").due)
    }

    @Test fun repeats() {
        val g = p("palestra ogni lunedì e giovedì alle 19")
        assertEquals("FREQ=WEEKLY;BYDAY=MO,TH", g.rrule)
        assertEquals(at(2026, 10, 15, 19), g.due, "the first of those days")
        assertEquals("Palestra", g.title)
        val w = p("annaffiare piante ogni 3 giorni")
        assertEquals("FREQ=DAILY;INTERVAL=3", w.rrule)
        assertEquals(day(2026, 10, 13), w.due, "a series starts today")
        assertEquals("FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR", p("stand-up nei giorni feriali alle 9:30").rrule)
        assertEquals("FREQ=YEARLY", p("compleanno nonna 3 dicembre ogni anno").rrule)
        assertEquals("FREQ=WEEKLY;INTERVAL=2", p("pulire filtro ogni 2 settimane").rrule)
    }

    @Test fun listsLabelsPriority() {
        val q = p("#spesa latte !bassa")
        assertEquals("Latte", q.title)
        assertNull(q.listName)
        assertEquals(listOf("spesa"), q.labels)
        assertEquals(1, q.priority)
        assertEquals("Lista spesa", p("uova #lista_spesa").listName)
        assertEquals("Ciao!", p("Ciao!").title)
        assertEquals(0, p("Ciao!").priority)
    }

    @Test fun reminders() {
        val q = p("riunione domani alle 15 avvisami 30 min prima")
        assertEquals(30, q.reminderMin)
        assertEquals("Riunione", q.title)
        assertEquals(60, p("treno domani alle 7 ricordamelo 1 ora prima").reminderMin)
        assertNull(p("bolletta domani").reminderMin, "a day without a time has no automatic reminder")
    }

    @Test fun english() {
        val q = p("buy milk tomorrow at 6pm #lavoro !high")
        assertEquals("Buy milk", q.title)
        assertEquals(at(2026, 10, 14, 18), q.due)
        assertEquals("Lavoro", q.listName)
        assertEquals("FREQ=WEEKLY;BYDAY=MO", p("standup every monday").rrule)
        assertEquals(day(2026, 10, 16), p("report next friday").due)
        assertEquals(day(2026, 11, 5), p("dentist nov 5").due)
    }

    @Test fun leftoversAskTheServer() {
        assertTrue(p("riunione il secondo martedì del mese prossimo").uncertain)
        assertFalse(p("comprare il pane").uncertain)
    }

    @Test fun bareBangAndUrgenteMeanHighPriority() {
        val q = NaturalQuickAdd.parse("pagare affitto domani alle 9 #famiglia !", now, zone, listOf("Famiglia"))
        assertEquals("Pagare affitto", q.title)
        assertEquals(3, q.priority)
        assertEquals("Famiglia", q.listName)
        assertEquals(3, p("chiamare il medico urgente").priority)
        assertEquals("Chiamare il medico", p("chiamare il medico urgente").title)
        // the levels with words keep their meaning; «!!» is still medium
        assertEquals(1, p("x !bassa").priority)
        assertEquals(2, p("x !!").priority)
        assertEquals("X", p("x !!").title)
        assertEquals(3, p("x !!!").priority)
        assertEquals(0, p("Ciao!").priority)
    }
}
