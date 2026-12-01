// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.model.Birthday
import io.github.enricof64.eri.shared.model.BrainTask
import io.github.enricof64.eri.shared.model.CalendarEvent
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceChange
import io.github.enricof64.eri.shared.model.FinancePoint
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.InboxPage
import io.github.enricof64.eri.shared.model.JournalAnalysis
import io.github.enricof64.eri.shared.model.JournalEntry
import io.github.enricof64.eri.shared.model.JournalMetadata
import io.github.enricof64.eri.shared.model.Section
import io.github.enricof64.eri.shared.model.Today
import io.github.enricof64.eri.shared.model.TodayTasks
import io.github.enricof64.eri.shared.model.Weather
import io.github.enricof64.eri.shared.model.WeatherDay
import io.github.enricof64.eri.shared.model.WeatherNow
import io.github.enricof64.eri.today.Extra
import io.github.enricof64.eri.today.full.TodayExtras
import io.github.enricof64.eri.today.full.TodayUi
import java.time.LocalDate

/**
 * DEBUG ONLY — sample data for the design gallery's screenshots (mock, like
 * the prototype's): Oggi and an ERI conversation, without a server.
 */
object GallerySamples {
    private val today = LocalDate.now()
    private fun d(plus: Long) = today.plusDays(plus).toString()

    fun todayUi(): TodayUi = TodayUi.Loaded(
        Today(
            date = d(0), userId = "sample",
            events = Section(listOf(
                CalendarEvent(uid = "1", calendar = "Lavoro", summary = "Call con il commercialista", start = "${d(0)}T15:30:00", end = "${d(0)}T16:00:00"),
                CalendarEvent(uid = "2", calendar = "Famiglia", summary = "Cena da Alice e Bob", start = d(1), end = d(2), allDay = true),
            )),
            tasks = Section(TodayTasks(
                overdue = listOf(BrainTask("t0", "Rinnovare l'assicurazione auto", dueDate = d(-2))),
                dueSoon = emptyList(),
                openCount = 3,
                top = listOf(BrainTask("t1", "Provare foreground service per sync"), BrainTask("t2", "Chiamare commercialista per F24")),
            )),
            birthdays = Section(listOf(Birthday(id = "b1", name = "Anna Rossi", age = 34))),
            reminders = Section(emptyList()),
            journal = Section(JournalEntry("j1", memory = "", metadata = JournalMetadata(date = d(0), analysis = JournalAnalysis(
                summary = "Hai verificato le luci di casa e discusso con ERI di animare la pallina dell'app durante le conversazioni.",
            )))),
        ),
    )

    fun extras(): TodayExtras = TodayExtras(
        weather = Extra(Weather(
            place = "Torino",
            current = WeatherNow(temp = 16.0, feels = 16.0, code = 2, text = "parzialmente nuvoloso", wind = 8.0),
            daily = listOf(
                WeatherDay(d(0), code = 2, min = 10.0, max = 17.0),
                WeatherDay(d(1), code = 61, min = 9.0, max = 15.0, rainPct = 70),
                WeatherDay(d(2), code = 0, min = 11.0, max = 19.0),
                WeatherDay(d(3), code = 3, min = 10.0, max = 16.0),
            ),
        ), loading = false),
        finance = Extra(Finance(
            total = 125000.0, asOf = d(0),
            history = listOf(128, 129, 127, 130, 128, 127, 128, 126, 127, 125, 126, 125).mapIndexed { i, v -> FinancePoint(d(i - 11L), v * 1000.0) },
            change30d = FinanceChange(delta = -3000.0, pct = -2.3),
        ), loading = false),
        health = Extra(Health(latest = mapOf(
            "recovery" to HealthScore(64.0), "sleep" to HealthScore(88.0), "strain" to HealthScore(11.4),
        )), loading = false),
        location = Extra(loading = false, hidden = true),
        notifications = Extra(InboxPage(listOf(
            InboxNotification("n1", category = "briefing", title = "Daily brief", body = "1 task in scadenza, un evento oggi, patrimonio −2,6% su 30 giorni."),
            InboxNotification("n2", category = "reminder", title = "Nuova memoria salvata", body = "Preferisce risposte brevi e dirette.", read = true),
            InboxNotification("n3", category = "job", title = "Sync completata", body = "1.284 elementi aggiornati da Home Assistant.", read = true),
        ), unread = 1), loading = false),
    )

    fun conversation(): AssistUi = AssistUi(
        messages = listOf(
            ChatMessage(1, Author.USER, "Cosa ho domani?"),
            ChatMessage(2, Author.ERI, "Domani hai solo un promemoria tutto il giorno: «Cena da Alice e Bob» sul calendario di famiglia. Nessuna riunione.", clientMs = 1840),
            ChatMessage(3, Author.USER, "E i task aperti?"),
            ChatMessage(4, Author.ERI, "Tre: rinnovare l'assicurazione auto (in ritardo di due giorni), provare il foreground service per la sync e chiamare il commercialista per l'F24.", clientMs = 2210, model = "eri-high"),
        ),
    )
}
