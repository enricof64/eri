// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.doubleOrNull

// Sezioni «servizi» (2026-10-07): Finanza, Salute, Wiki, Meteo, Calendario.
// Forma letta da brain-assist/assist/app_routes_services.py (e gateway.py per
// il calendario). Tutto in sola lettura.

// ── Finanza (Wealthfolio) ───────────────────────────────────────────────────
@Serializable
data class FinanceAccount(
    val id: String? = null,
    val name: String = "",
    val group: String? = null,
    val currency: String = "EUR",
    val value: Double = 0.0,
    @SerialName("as_of") val asOf: String? = null,
)

@Serializable
data class FinanceGroup(val name: String? = null, val value: Double = 0.0)

@Serializable
data class FinancePoint(val date: String, val value: Double)

@Serializable
data class FinanceChange(val since: String? = null, val delta: Double = 0.0, val pct: Double? = null)

@Serializable
data class Finance(
    @SerialName("user_id") val userId: String? = null,
    val total: Double = 0.0,
    @SerialName("as_of") val asOf: String? = null,
    /** La valutazione più vecchia fra i conti: «il totale è fatto anche di dati di questo giorno». */
    @SerialName("as_of_oldest") val asOfOldest: String? = null,
    val accounts: List<FinanceAccount> = emptyList(),
    val groups: List<FinanceGroup> = emptyList(),
    val history: List<FinancePoint> = emptyList(),
    @SerialName("history_error") val historyError: String? = null,
    @SerialName("change_30d") val change30d: FinanceChange? = null,
    @SerialName("change_period") val changePeriod: FinanceChange? = null,
) {
    /** I conti a zero (chiusi o mai usati) non servono nell'elenco principale. */
    val activeAccounts: List<FinanceAccount> get() = accounts.filter { kotlin.math.abs(it.value) >= 0.005 }

    /** true se le valutazioni non sono tutte dello stesso giorno: va detto, non nascosto. */
    val mixedDates: Boolean get() = !asOf.isNullOrBlank() && !asOfOldest.isNullOrBlank() && asOf != asOfOldest
}

// ── Salute (Open-Wearables) ─────────────────────────────────────────────────
@Serializable
data class HealthScore(
    val value: Double? = null,
    val at: String? = null,
    val provider: String? = null,
    /** Componenti come arrivano (numeri, a volte stringhe): si leggono con [component]. */
    val components: Map<String, JsonElement> = emptyMap(),
) {
    fun component(key: String): Double? = (components[key] as? JsonPrimitive)?.doubleOrNull
}

@Serializable
data class Health(
    @SerialName("user_id") val userId: String? = null,
    val categories: List<String> = emptyList(),
    val latest: Map<String, HealthScore> = emptyMap(),
    val series: Map<String, List<HealthScore>> = emptyMap(),
)

// ── Wiki (SiYuan) ───────────────────────────────────────────────────────────
@Serializable
data class WikiNotebook(val id: String, val name: String = "", val owner: String? = null)

@Serializable
data class WikiNotebooks(val notebooks: List<WikiNotebook> = emptyList())

@Serializable
data class WikiDocEntry(
    val id: String,
    val name: String = "",
    val path: String = "/",
    val children: Int = 0,
    val updated: Long? = null,
)

@Serializable
data class WikiDocs(val notebook: String = "", val path: String = "/", val docs: List<WikiDocEntry> = emptyList())

@Serializable
data class WikiHit(
    val id: String,
    val title: String = "",
    val hpath: String = "",
    val notebook: String? = null,
    @SerialName("notebook_name") val notebookName: String? = null,
    val snippet: String = "",
)

@Serializable
data class WikiSearch(val query: String = "", val results: List<WikiHit> = emptyList())

@Serializable
data class WikiDoc(
    val id: String,
    val notebook: String? = null,
    val title: String = "",
    val hpath: String = "",
    val markdown: String = "",
    val truncated: Boolean = false,
    val link: String? = null,
) {
    /**
     * Il markdown senza le intestazioni YAML che SiYuan mette in testa
     * all'esportazione (alcune pagine importate ne hanno anche una seconda nel
     * testo, verificato su un manuale lungo) e senza titoli ripetuti di fila.
     */
    val body: String get() {
        val noYaml = FRONT_MATTER.replace(markdown, "\n")
        val out = StringBuilder()
        var lastHeading: String? = null
        for (line in noYaml.lines()) {
            val t = line.trim()
            if (t.startsWith("#")) {
                if (t == lastHeading) continue
                lastHeading = t
            } else if (t.isNotEmpty()) lastHeading = null
            out.append(line).append('\n')
        }
        return out.toString().trim()
    }

}

/** Un blocco `---` … `---` che contiene `title:` (intestazione YAML, non una riga di separazione). */
private val FRONT_MATTER = Regex("""(?m)^---[ \t]*\n(?:[ \t]*\n)*(?:[ \t]*(?:title|date|lastmod|tags)[^\n]*\n)+(?:[ \t]*\n)*---[ \t]*$""")

// ── Meteo ───────────────────────────────────────────────────────────────────
@Serializable
data class WeatherNow(
    val temp: Double? = null,
    val feels: Double? = null,
    val code: Int? = null,
    val text: String = "",
    val wind: Double? = null,
    @SerialName("is_day") val isDay: Boolean = true,
)

@Serializable
data class WeatherDay(
    val date: String,
    val code: Int? = null,
    val text: String = "",
    val min: Double? = null,
    val max: Double? = null,
    @SerialName("rain_pct") val rainPct: Int? = null,
)

@Serializable
data class Weather(
    val place: String? = null,
    val current: WeatherNow = WeatherNow(),
    val daily: List<WeatherDay> = emptyList(),
    /** `location` (ultima posizione nota), `home` o `coords`. */
    val source: String? = null,
)

// ── Calendario (`/v1/app/calendar`, già in gateway.py) ──────────────────────
@Serializable
data class CalendarRange(
    val start: String? = null,
    val end: String? = null,
    val count: Int = 0,
    val events: List<CalendarEvent> = emptyList(),
)
