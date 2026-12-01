// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.IsoDateTime
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonElement
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.doubleOrNull
import kotlinx.serialization.json.intOrNull
import kotlin.math.roundToInt

/**
 * La frase detta dal telefono dopo uno strumento che LEGGE (meteo, agenda,
 * batteria…), composta senza modello: il modello locale piccolo, a cui prima
 * si passava solo «Fatto», buttava via il risultato. Italiano prima di tutto;
 * le altre lingue ricevono le stesse frasi solo dove servono di più.
 *
 * Contratti dei risultati (gli strumenti Android li rispettano, i test li fissano):
 * - `weather`: `{place, source: live|cache, fetched_at?, day_offset, current?:{temp,code,wind}, days:[{date,code,min,max,rain_pct,rain_mm}]}`
 * - `device_status`: `{what, battery:{level,charging,power_save}, network:{type: wifi|cellular|none, internet, server, airplane}}`
 * - `next_alarm`: `{set, hour, minute, day_offset, weekday}`
 * - `now`: `{what: time|date, hour, minute, weekday, day, month}`
 * - `calendar_events` / `read_notifications` / `contacts_search`: quelli del Device Agent.
 */
object LocalAnswers {

    /** null = non so leggere questo risultato: si usa la frase del modello o «Fatto». */
    fun format(tool: String, args: JsonObject, result: JsonElement?, lang: String = "it"): String? {
        if (result is JsonPrimitive) return result.contentOrNull?.takeIf { it.isNotBlank() && tool in readTools }
        val r = result as? JsonObject ?: return null
        return when (tool) {
            LocalInfoRules.WEATHER -> weather(r)
            LocalInfoRules.DEVICE_STATUS -> deviceStatus(r, (args["what"] as? JsonPrimitive)?.contentOrNull ?: r.str("what"))
            LocalInfoRules.NEXT_ALARM -> nextAlarm(r)
            LocalInfoRules.NOW -> now(r, lang)
            LocalInfoRules.CALENDAR_EVENTS -> calendar(r, args)
            LocalInfoRules.READ_NOTIFICATIONS -> notifications(r)
            LocalInfoRules.CONTACTS_SEARCH -> contacts(r)
            else -> null
        }
    }

    /** «Non ci sono riuscito: <motivo leggibile>» da un errore strutturato (`codice[…]: frase`). */
    fun failure(lang: String, error: String?): String {
        val e = error.orEmpty()
        val detail = when {
            "]: " in e -> e.substringAfter("]: ")
            Regex("^[a-z_]+: ").containsMatchIn(e) -> e.substringAfter(": ")
            else -> e
        }.trim()
        return Phrases.failed(lang) + if (detail.isNotEmpty()) ": $detail" else ""
    }

    /** Gli strumenti il cui risultato È la risposta (non una conferma). */
    val readTools: Set<String> = setOf(
        LocalInfoRules.WEATHER, LocalInfoRules.DEVICE_STATUS, LocalInfoRules.NEXT_ALARM, LocalInfoRules.NOW,
        LocalInfoRules.CALENDAR_EVENTS, LocalInfoRules.READ_NOTIFICATIONS, LocalInfoRules.CONTACTS_SEARCH,
    )

    private fun JsonObject.str(k: String) = (this[k] as? JsonPrimitive)?.contentOrNull
    private fun JsonObject.int(k: String) = (this[k] as? JsonPrimitive)?.let { it.intOrNull ?: it.doubleOrNull?.roundToInt() }
    private fun JsonObject.dbl(k: String) = (this[k] as? JsonPrimitive)?.doubleOrNull
    private fun JsonObject.bool(k: String) = (this[k] as? JsonPrimitive)?.booleanOrNull
    private fun JsonObject.obj(k: String) = this[k] as? JsonObject
    private fun JsonObject.arr(k: String) = (this[k] as? JsonArray)?.mapNotNull { it as? JsonObject }.orEmpty()

    // ── Meteo ───────────────────────────────────────────────────────────────

    /** Codici WMO di Open-Meteo (gli stessi di brain-assist/assist/tools/weather.py). */
    val WMO: Map<Int, String> = mapOf(
        0 to "sereno", 1 to "quasi sereno", 2 to "parzialmente nuvoloso", 3 to "coperto",
        45 to "nebbia", 48 to "nebbia con brina", 51 to "pioviggine debole", 53 to "pioviggine",
        55 to "pioviggine intensa", 56 to "pioviggine gelata", 57 to "pioviggine gelata intensa",
        61 to "pioggia debole", 63 to "pioggia", 65 to "pioggia forte", 66 to "pioggia gelata",
        67 to "pioggia gelata forte", 71 to "neve debole", 73 to "neve", 75 to "neve forte",
        77 to "granuli di neve", 80 to "rovesci deboli", 81 to "rovesci", 82 to "rovesci violenti",
        85 to "rovesci di neve", 86 to "rovesci di neve forti", 95 to "temporale",
        96 to "temporale con grandine", 99 to "temporale con grandine forte",
    )

    private val daysIt = listOf("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")

    private fun dayLabel(offset: Int, date: String?): String = when (offset) {
        0 -> "Oggi"
        1 -> "Domani"
        2 -> "Dopodomani"
        else -> IsoDateTime.parse(date)?.let { d -> daysIt[CivilDate.weekday(d.year, d.month, d.day) - 1].replaceFirstChar { it.uppercase() } + " ${d.day}" }
            ?: "Fra $offset giorni"
    }

    private fun deg(v: Double?) = v?.roundToInt()?.let { "$it°" }

    fun weather(r: JsonObject): String {
        val place = r.str("place")?.takeIf { it.isNotBlank() }
        val offset = r.int("day_offset") ?: 0
        val days = r.arr("days")
        val day = days.getOrNull(offset)
        val parts = mutableListOf<String>()
        val where = place?.let { " a $it" } ?: ""
        val cur = r.obj("current")
        if (offset == 0 && cur != null && r.str("source") != "cache") {
            val desc = cur.int("code")?.let { WMO[it] }
            parts += listOfNotNull("Adesso$where ci sono ${deg(cur.dbl("temp")) ?: "?"}", desc).joinToString(", ") + "."
        }
        if (day != null) {
            val label = dayLabel(offset, day.str("date"))
            val head = if (parts.isEmpty()) "$label$where" else label
            val desc = day.int("code")?.let { WMO[it] }
            val range = if (day.dbl("min") != null && day.dbl("max") != null) "fra ${deg(day.dbl("min"))} e ${deg(day.dbl("max"))}" else null
            val rain = day.int("rain_pct")?.let { p ->
                when {
                    p >= 60 -> "pioggia probabile ($p%)"
                    p >= 30 -> "possibile pioggia ($p%)"
                    else -> "pioggia poco probabile ($p%)"
                }
            }
            parts += head + ": " + listOfNotNull(desc, range, rain).joinToString(", ") + "."
        }
        if (parts.isEmpty()) {
            return if (r.str("source") == "cache") "Sono senza rete e non ho previsioni salvate per quel giorno."
            else KeyguardAssist.unavailable("it")
        }
        if (r.str("source") == "cache") {
            val at = r.str("fetched_at")?.let { IsoDateTime.parse(it) }
            parts += "Sono senza rete: sono le previsioni salvate" +
                (at?.let { " il ${it.day}/${it.month} alle ${it.hour}:${it.minute.toString().padStart(2, '0')}" } ?: "") + "."
        }
        return parts.joinToString(" ")
    }

    // ── Batteria e rete ─────────────────────────────────────────────────────

    fun deviceStatus(r: JsonObject, what: String?): String {
        val out = mutableListOf<String>()
        val b = r.obj("battery")
        val n = r.obj("network")
        if (b != null && what != "network") {
            val level = b.int("level")
            out += "La batteria è al ${level ?: "?"}%" +
                (if (b.bool("charging") == true) ", in carica" else "") +
                (if (b.bool("power_save") == true) ", con il risparmio energetico attivo" else "") + "."
        }
        if (n != null && what != "battery") {
            val type = when (n.str("type")) {
                "wifi" -> "in Wi-Fi"
                "cellular" -> "con i dati mobili"
                "ethernet" -> "via cavo"
                else -> null
            }
            out += when {
                n.bool("airplane") == true && type == null -> "Sei in modalità aereo: niente rete."
                type == null -> "Non c'è connessione: né Wi-Fi né dati mobili."
                n.bool("internet") == false -> "Sei connesso $type, ma internet non risponde."
                n.bool("server") == false -> "Sei connesso $type e internet funziona, ma il server di casa non risponde."
                else -> "Sei connesso $type e il server risponde."
            }
        }
        return out.joinToString(" ").ifEmpty { "Non riesco a leggere lo stato del telefono." }
    }

    // ── Sveglia, ora, data ──────────────────────────────────────────────────

    fun nextAlarm(r: JsonObject): String {
        if (r.bool("set") != true) return "Non c'è nessuna sveglia attiva."
        val h = r.int("hour") ?: return "C'è una sveglia attiva, ma non riesco a leggere l'ora."
        val m = (r.int("minute") ?: 0).toString().padStart(2, '0')
        val day = when (val o = r.int("day_offset") ?: 0) {
            0 -> "oggi"
            1 -> "domani"
            else -> r.int("weekday")?.let { daysIt[(it - 1).coerceIn(0, 6)] } ?: "fra $o giorni"
        }
        return "La prossima sveglia suona $day alle $h:$m."
    }

    fun now(r: JsonObject, lang: String): String? = when (r.str("what")) {
        "date" -> {
            val wd = r.int("weekday"); val d = r.int("day"); val mo = r.int("month")
            if (wd == null || d == null || mo == null) null else KeyguardAssist.dateAnswer(wd, d, mo, lang)
        }
        else -> {
            val h = r.int("hour"); val m = r.int("minute")
            if (h == null || m == null) null else KeyguardAssist.timeAnswer(h, m, lang)
        }
    }

    // ── Agenda ──────────────────────────────────────────────────────────────

    fun calendar(r: JsonObject, args: JsonObject): String {
        val events = r.arr("events")
        val offset = args.int("label_offset")
        val days = args.int("days") ?: 1
        val period = when {
            days > 1 -> "nei prossimi $days giorni"
            offset == 0 -> "oggi"
            offset == 1 -> "domani"
            offset == 2 -> "dopodomani"
            offset != null -> args.str("from")?.let { IsoDateTime.parse(it) }
                ?.let { "${daysIt[CivilDate.weekday(it.year, it.month, it.day) - 1]} ${it.day}" } ?: "quel giorno"
            else -> "nel periodo richiesto"
        }
        if (events.isEmpty()) return "Nel calendario del telefono non hai impegni $period."
        val shown = events.take(6).map { e ->
            val title = e.str("title") ?: "(senza titolo)"
            val start = IsoDateTime.parse(e.str("start"))
            val whenText = when {
                e.bool("all_day") == true || start == null || start.dateOnly -> "tutto il giorno"
                else -> "alle ${start.hour}:${start.minute.toString().padStart(2, '0')}"
            }
            val dayText = if (days > 1 && start != null) "${daysIt[CivilDate.weekday(start.year, start.month, start.day) - 1]} ${start.day} " else ""
            "$dayText$whenText $title" + (e.str("location")?.let { " ($it)" } ?: "")
        }
        val more = events.size - shown.size
        val head = "${period.replaceFirstChar { it.uppercase() }} hai ${if (events.size == 1) "un impegno" else "${events.size} impegni"}: "
        return head + shown.joinToString("; ") + (if (more > 0) "; e altri $more." else ".")
    }

    // ── Notifiche e rubrica ─────────────────────────────────────────────────

    fun notifications(r: JsonObject): String {
        val list = r.arr("notifications")
        if (list.isEmpty()) return "Non ci sono notifiche."
        val shown = list.take(5).map { n ->
            val text = listOfNotNull(n.str("title"), n.str("text")?.take(90)).joinToString(": ")
            listOfNotNull(n.str("app"), n.str("time")?.let { "alle $it" }).joinToString(" ") + (if (text.isNotEmpty()) " — $text" else "")
        }
        val head = if (list.size == 1) "Hai una notifica: " else "Hai ${list.size} notifiche. "
        return head + shown.joinToString(". ") + (if (list.size > shown.size) ". E altre ${list.size - shown.size}." else ".")
    }

    fun contacts(r: JsonObject): String {
        val list = r.arr("contacts")
        if (list.isEmpty()) return "Nessun contatto trovato in rubrica."
        return list.take(3).joinToString(". ") { c ->
            val nums = c.arr("numbers").mapNotNull { it.str("number") }.take(2)
            val bday = c.str("birthday")?.let { "compleanno $it" }
            listOfNotNull(c.str("name"), nums.joinToString(", ").ifEmpty { null }, bday).joinToString(": ")
        } + "."
    }
}

/**
 * Esegue una domanda informativa riconosciuta da [LocalInfoRules]: risolve le
 * date, chiama lo strumento ([run]) e compone la frase. Usato dall'Assist
 * (livello 0 senza server) e da ERI Chat offline (fatti nel prompt).
 */
class LocalInfoRunner(
    private val run: suspend (tool: String, args: JsonObject) -> DeviceToolResult,
    private val localTime: () -> String?,
) {
    /** La risposta, o null se la frase non è una domanda informativa o lo strumento ha fallito. */
    suspend fun answer(text: String): String? {
        val m = LocalInfoRules.match(text) ?: return null
        val args = LocalInfoRules.resolve(m, localTime())
        val r = run(m.tool, args)
        return if (r.ok) LocalAnswers.format(m.tool, args, r.result, m.lang) else null
    }
}
