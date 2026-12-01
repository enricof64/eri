// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Facet
import io.github.enricof64.eri.shared.model.MemoryFacets
import io.github.enricof64.eri.shared.model.MemoryItem
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import java.time.LocalDate

/** DEBUG ONLY — sample events and memories for the design gallery (phase 3). */
object GallerySamples3 {
    private val monday = LocalDate.now().with(java.time.temporal.TemporalAdjusters.previousOrSame(java.time.DayOfWeek.MONDAY))
    private fun d(plus: Long) = monday.plusDays(plus).toString()
    private fun ev(id: String, cal: String, title: String, day: Long, from: String?, to: String?) =
        if (from == null) CalendarEvent(uid = id, calendar = cal, summary = title, start = d(day), end = d(day + 1), allDay = true)
        else CalendarEvent(uid = id, calendar = cal, summary = title, start = "${d(day)}T$from:00", end = "${d(day)}T$to:00")

    fun events(): List<CalendarEvent> = listOf(
        ev("1", "Lavoro", "Stand-up", 0, "09:30", "10:00"),
        ev("2", "Lavoro", "Review design", 0, "14:00", "15:30"),
        ev("3", "Family", "Cena dai nonni", 1, "19:30", "22:00"),
        ev("4", "Personale", "Palestra", 2, "07:30", "08:30"),
        ev("5", "Lavoro", "Call commercialista", LocalDate.now().toEpochDay() - monday.toEpochDay(), "15:30", "16:00"),
        ev("6", "Lavoro", "Workshop ERI", LocalDate.now().toEpochDay() - monday.toEpochDay(), "15:00", "17:00"),
        ev("7", "Family", "Pagare la bolletta della luce", 3, null, null),
        ev("8", "Personale", "Dentista", 4, "11:00", "11:45"),
        ev("9", "Family", "Mercato", 5, "09:00", "10:30"),
        ev("10", "Personale", "Corsa", 6, "08:00", "09:00"),
        ev("11", "Lavoro", "Planning Q4", 8, "10:00", "12:00"),
        ev("12", "Family", "Compleanno Anna", 10, null, null),
        ev("13", "Personale", "Concerto", 12, "21:00", "23:00"),
        ev("14", "Lavoro", "Demo", 15, "16:00", "17:00"),
        ev("15", "Lavoro", "1:1", 15, "11:00", "11:30"),
        ev("16", "Lavoro", "Retro", 15, "12:00", "13:00"),
    )

    private fun mem(id: String, text: String, cat: String, date: String) = MemoryItem(
        id = id, memory = text,
        metadata = buildJsonObject { put("category", JsonPrimitive(cat)); put("valid_from", JsonPrimitive(date)) },
    )

    fun memories(): List<MemoryItem> = listOf(
        mem("m1", "Preferisce risposte brevi e dirette, in italiano.", "preferences", d(-1)),
        mem("m2", "Anna è la sorella; compleanno il 24 ottobre.", "people", d(-3)),  // privacy-guard: allow (invented sample persona)
        mem("m3", "Il codice del cancello è nel portachiavi blu.", "homelab", d(-6)),
        mem("m4", "Lavora da remoto il venerdì.", "work", d(-12)),
        mem("m5", "Allergico alle arachidi.", "health", d(-30)),
        mem("m6", "La caldaia ha la revisione a novembre.", "homelab", d(-40)),
    )

    fun facets(): MemoryFacets = MemoryFacets(
        categories = listOf(Facet("preferences", 12), Facet("people", 9), Facet("homelab", 7), Facet("work", 5), Facet("health", 3)),
    )
}
