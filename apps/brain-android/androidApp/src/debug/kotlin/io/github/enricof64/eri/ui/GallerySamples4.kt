// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.ui

import io.github.enricof64.eri.shared.model.ContactSummary
import io.github.enricof64.eri.shared.model.Finance
import io.github.enricof64.eri.shared.model.FinanceAccount
import io.github.enricof64.eri.shared.model.FinanceChange
import io.github.enricof64.eri.shared.model.FinanceGroup
import io.github.enricof64.eri.shared.model.FinancePoint
import io.github.enricof64.eri.shared.model.Health
import io.github.enricof64.eri.shared.model.HealthScore
import io.github.enricof64.eri.shared.model.InboxNotification
import io.github.enricof64.eri.shared.model.IngestSource
import io.github.enricof64.eri.shared.model.ServiceHealth
import io.github.enricof64.eri.shared.model.SystemStatus
import java.time.LocalDate

/** DEBUG ONLY — sample data for the «Altro» sub-sections (phase 4 screenshots). */
object GallerySamples4 {
    private val today = LocalDate.now()
    private fun d(minus: Long) = today.minusDays(minus).toString()
    private val nowS = System.currentTimeMillis() / 1000.0

    fun notifications() = listOf(
        InboxNotification("n1", "briefing", "Daily brief", "1 task in scadenza, un evento oggi, patrimonio −2,6% su 30 giorni.", createdAt = nowS - 3600),
        InboxNotification("n2", "reminder", "Chiamare il commercialista", "Per l'F24 di novembre.", createdAt = nowS - 7200),
        InboxNotification("n3", "message", "Nuova memoria salvata", "Preferisce risposte brevi e dirette.", createdAt = nowS - 26000, read = true),
        InboxNotification("n4", "job", "Sync completata", "1.284 elementi aggiornati da Home Assistant.", createdAt = nowS - 90000, read = true),
        InboxNotification("n5", "alert", "Disco quasi pieno", "Server: disco dati al 91%.", createdAt = nowS - 100000),
    )

    fun health() = Health(
        latest = mapOf("recovery" to HealthScore(64.0, d(0)), "sleep" to HealthScore(88.0, d(0)), "strain" to HealthScore(11.4, d(0))),
        series = mapOf(
            "recovery" to listOf(52, 61, 70, 45, 58, 73, 64).mapIndexed { i, v -> HealthScore(v.toDouble(), d(6L - i)) },
            "sleep" to listOf(80, 75, 91, 66, 84, 79, 88).mapIndexed { i, v -> HealthScore(v.toDouble(), d(6L - i)) },
            "strain" to listOf(9.1, 12.0, 14.2, 8.0, 10.5, 13.3, 11.4).mapIndexed { i, v -> HealthScore(v, d(6L - i)) },
        ),
    )

    fun finance() = Finance(
        total = 125000.0, asOf = d(0),
        accounts = listOf(
            FinanceAccount("a1", "Conto corrente", "Liquidità", value = 10000.0),
            FinanceAccount("a2", "ETF mondo", "Investimenti", value = 45000.0),
            FinanceAccount("a3", "Casa", "Immobili", value = 100000.0),
            FinanceAccount("a4", "Mutuo", "Debiti", value = -30000.0),
        ),
        groups = listOf(FinanceGroup("Liquidità", 10000.0), FinanceGroup("Investimenti", 45000.0), FinanceGroup("Immobili", 100000.0), FinanceGroup("Debiti", -30000.0)),
        history = listOf(128, 129, 127, 130, 128, 127, 128, 126, 127, 125, 126, 125).mapIndexed { i, v -> FinancePoint(d(33L - 3 * i), v * 1000.0) },
        change30d = FinanceChange(delta = -3000.0, pct = -2.3),
    )

    fun system() = SystemStatus(
        serverVersion = "0.42.1",
        services = listOf(ServiceHealth("postgres", true, 4.0), ServiceHealth("qdrant", true, 11.0), ServiceHealth("ollama", true, 38.0), ServiceHealth("home-assistant", false, null)),
        servicesError = null, lastIngestAt = "${d(0)}T07:12:00",
        sources = listOf(
            IngestSource("nextcloud", "Nextcloud", "idle", true, 1284, 9310, "${d(0)}T07:12:00", null),
            IngestSource("paperless", "Paperless", "idle", true, 412, 2280, "${d(1)}T22:00:00", null),
            IngestSource("siyuan", "SiYuan", "error", true, 88, 640, "${d(3)}T10:00:00", "timeout dopo 30 s"),
            IngestSource("immich", "Immich", "off", false, 0, 0, null, null),
        ),
        ingestError = null, memoriesByUser = mapOf("alice" to 1284, "giulia" to 312),
    )

    fun contacts() = listOf(
        ContactSummary("c1", "Anna Rossi", job = "Sorella"),
        ContactSummary("c2", "Marco Bianchi", job = "Commercialista", company = "Studio Bianchi"),
        ContactSummary("c3", "Giulia Rossi"),
        ContactSummary("c4", "Luca Verdi", job = "Idraulico"),
        ContactSummary("c5", "Sofia Neri", company = "Home Lab"),
    )
}
