// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.KeyguardAssist
import io.github.enricof64.eri.shared.assist.LockedTurn
import io.github.enricof64.eri.shared.device.IsoDateTime
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.intOrNull
import kotlinx.serialization.json.put

/**
 * Le DOMANDE a cui il telefono sa rispondere da solo, senza server (livello 0
 * «informativo»): meteo, ora e data, agenda e rubrica del telefono, batteria e
 * rete, prossima sveglia, notifiche.
 *
 * Nasce dal 11/10: offline, «che tempo fa?» finiva in coda con «per questo mi
 * serve il server», anche se il telefono ha internet (Open-Meteo risponde senza
 * chiave) o almeno le ultime previsioni salvate. Il modello locale piccolo
 * sceglie male gli strumenti e risponde «non ho accesso»: queste domande
 * frequenti si riconoscono con regole, si leggono con uno strumento e la frase
 * si compone in modo deterministico ([LocalAnswers]).
 *
 * Valgono SOLO senza server (offline, server che non risponde, modalità
 * privata): col server raggiungibile risponde il server, che sa di più (casa,
 * CalDAV, memorie). Stesso principio delle regole di [LocalRules]: nel dubbio
 * null, e la frase passa al modello locale con gli strumenti.
 *
 * Gli argomenti con date relative («domani», «venerdì») restano simbolici
 * (`day_offset`, `weekday`) e si risolvono con l'ora locale in [resolve].
 */
object LocalInfoRules {
    const val WEATHER = "weather"
    const val DEVICE_STATUS = "device_status"
    const val NEXT_ALARM = "next_alarm"
    const val NOW = "now"
    const val CALENDAR_EVENTS = "calendar_events"
    const val READ_NOTIFICATIONS = "read_notifications"
    const val CONTACTS_SEARCH = "contacts_search"

    /** Gli strumenti che esistono solo sul telefono e non si annunciano al server. */
    val PHONE_ONLY_TOOLS: List<String> = listOf(WEATHER, DEVICE_STATUS, NEXT_ALARM, NOW)

    fun match(text: String): LocalRuleMatch? {
        if (text.length > 160) return null
        val n = " " + LocalText.normalize(text) + " "
        if (n.isBlank() || isCompound(n)) return null
        val lang = LocalRules.languageOf(text)

        // Ora e data: le frasi chiuse della schermata di blocco (già testate lì).
        when (val k = KeyguardAssist.classify(text)) {
            is LockedTurn.Time -> return info("now", NOW, buildJsonObject { put("what", "time") }, k.lang)
            is LockedTurn.Date -> return info("now", NOW, buildJsonObject { put("what", "date") }, k.lang)
            else -> Unit
        }
        weather(n, lang)?.let { return it }
        nextAlarm(n, lang)?.let { return it }
        calendar(n, lang)?.let { return it }
        notifications(n, lang)?.let { return it }
        battery(n, lang)?.let { return it }
        network(n, lang)?.let { return it }
        return null
    }

    private fun info(rule: String, tool: String, args: JsonObject, lang: String) =
        LocalRuleMatch(rule = "info:$rule", tool = tool, args = args, say = "", lang = lang)

    private fun has(n: String, vararg stems: String) = stems.any { n.contains(it) }

    private fun isCompound(n: String) = has(
        n, " e poi ", " poi ", " e chiama ", " e manda ", " e scrivi ", " e metti ", " and then ", " puis ",
        " ricordami ", " ricordati ", " remind me ",
    )

    /** Verbi che chiedono di FARE, non di sapere: «metti in agenda…», «attiva il Wi-Fi». */
    private val commandVerbs = listOf(
        " metti ", " mettimi ", " aggiungi ", " crea ", " segna ", " fissa ", " sposta ", " cancella ", " elimina ",
        " annulla ", " attiva ", " disattiva ", " accendi ", " spegni ", " imposta ", " collegati ", " connettiti ",
        " svegliami ", " add ", " create ", " turn ", " enable ", " disable ", " ajoute ", " active ", " desactive ",
    )

    private fun isCommand(n: String) = commandVerbs.any { n.contains(it) }

    // ── Meteo ───────────────────────────────────────────────────────────────

    private val weatherStems = listOf(
        " che tempo ", " meteo ", " previsioni", " piove", " piovera", " pioggia", " nevica", " nevichera", " neve ",
        " temperatura ", " quanti gradi", " fa caldo", " fa freddo", " ombrello", " temporale", " grandine",
        " weather ", " forecast", " rain", " snow", " temperature ", " umbrella",
        " quel temps", " il pleut", " pleuvoir", " pleuvra", " pluie", " la meteo ", " parapluie",
    )

    /** Domande di temperatura che non sono del meteo: casa (Home Assistant), corpo, forno. */
    private val notWeather = listOf(
        " casa ", " salotto", " camera ", " cucina", " termostat", " riscaldament", " condizionator", " forno",
        " febbre", " corpo", " acqua ", " frigo", " house ", " home ", " room ", " maison ", " chauffage",
    )

    private fun weather(n: String, lang: String): LocalRuleMatch? {
        if (weatherStems.none { n.contains(it) }) return null
        if (notWeather.any { n.contains(it) } && !n.contains(" che tempo ") && !n.contains(" meteo ")) return null
        val args = buildJsonObject {
            when (val d = dayOf(n)) {
                is When.Offset -> put("day_offset", d.days)
                is When.Weekday -> put("weekday", d.iso)
                null -> Unit
            }
            placeOf(n)?.let { put("location", it) }
        }
        return info("weather", WEATHER, args, lang)
    }

    private val placePreps = listOf(" a ", " ad ", " in ", " per ", " su ", " sopra ", " at ", " for ", " en ")

    /** Parole dopo cui la località è finita (o che non sono una località). */
    private val placeStop = setOf(
        "oggi", "domani", "dopodomani", "stasera", "stamattina", "stanotte", "stamani", "adesso", "ora", "ore",
        "questo", "questa", "questi", "queste", "nel", "nella", "nei", "il", "lo", "la", "le", "i", "gli", "fine",
        "settimana", "weekend", "prossimi", "prossima", "prossimo", "giorni", "giorno", "giornata", "pomeriggio",
        "sera", "mattina", "mattinata", "notte", "dirotto", "catinelle", "arrivo", "uscire", "corsa", "bici",
        "lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica", "today", "tomorrow", "tonight",
        "this", "week", "aujourd", "hui", "demain", "ce", "soir", "cette", "semaine", "casa", "home", "maison",
        "fuori", "giro", "generale", "previsto", "prevista", "previsti", "previste", "tempo", "meteo", "che", "e",
        "c", "ci", "ce", "sara", "fara", "fa", "piove", "piovera", "nevica", "it", "rain", "the", "weather", "il", "fait",
        "di", "del", "della", "dei", "pioggia", "neve", "caldo", "freddo", "bisogno", "serve", "ombrello", "mezzogiorno",
        "pranzo", "cena",
    )

    /** «che tempo fa a Milano domani» → «Milano»; «in Val d'Aosta» → «Val D Aosta». Al più 3 parole. */
    internal fun placeOf(n: String): String? {
        var best: String? = null
        for (p in placePreps) {
            var from = 0
            while (true) {
                val i = n.indexOf(p, from)
                if (i < 0) break
                from = i + 1
                val words = n.substring(i + p.length).trim().split(' ').filter { it.isNotEmpty() }
                val picked = words.takeWhile { it !in placeStop && it.any(Char::isLetter) }.take(3)
                if (picked.isNotEmpty() && picked.first().length >= 2) {
                    best = picked.joinToString(" ") { w -> w.replaceFirstChar { it.uppercase() } }
                    break
                }
            }
            if (best != null) break
        }
        return best
    }

    // ── Prossima sveglia ────────────────────────────────────────────────────

    private fun nextAlarm(n: String, lang: String): LocalRuleMatch? {
        if (!has(n, " sveglia ", " sveglie ", " alarm ", " reveil ")) return null
        if (isCommand(n) || has(n, " alle ", " at ", " a ")) {
            // «metti la sveglia alle 7» è un comando (LocalRules); «a che ora suona la sveglia» no.
            if (!has(n, " a che ora ", " what time ", " a quelle heure ")) return null
        }
        val asks = has(
            n, " a che ora ", " quando ", " che ora ", " prossima ", " quale ", " ho messo ", " ho impostato ", " c e ",
            " e impostata ", " e attiva ", " suona ", " ho una ", " ho la ", " ho sveglie ", " next ", " when ",
            " what time ", " prochain ", " quand ",
        )
        return if (asks) info("next_alarm", NEXT_ALARM, JsonObject(emptyMap()), lang) else null
    }

    // ── Agenda del telefono ─────────────────────────────────────────────────

    private fun calendar(n: String, lang: String): LocalRuleMatch? {
        // «quando è l'appuntamento dal dentista?» cerca un evento preciso: meglio il modello con calendar_events.
        if (isCommand(n) || has(n, " quando ", " when ", " quand ")) return null
        val topic = has(n, " agenda ", " impegn", " appuntament", " riunion", " calendario ", " eventi ", " meeting",
            " rendez vous ", " schedule ", " calendar ")
        val whatDoIHave = has(n, " cosa ho ", " che ho ", " che cosa ho ", " cos ho ", " ho da fare ", " sono libero ",
            " sono libera ", " what do i have ", " am i free ", " qu est ce que j ai ")
        if (!topic && !whatDoIHave) return null
        val day = dayOf(n)
        if (!topic && day == null) return null // «cosa ho …» senza giorno: troppo vago per una regola
        val week = has(n, " settimana ", " week ", " semaine ")
        val args = buildJsonObject {
            when (day) {
                is When.Offset -> put("day_offset", day.days)
                is When.Weekday -> put("weekday", day.iso)
                null -> put("day_offset", 0)
            }
            put("days", if (week && day == null) 7 else 1)
        }
        return info("calendar", CALENDAR_EVENTS, args, lang)
    }

    // ── Notifiche ───────────────────────────────────────────────────────────

    private fun notifications(n: String, lang: String): LocalRuleMatch? {
        if (!has(n, " notifich", " notification")) return null
        if (isCommand(n) || has(n, " silenzi", " blocca", " disattiv")) return null
        val app = listOf("whatsapp", "telegram", "signal", "gmail", "instagram", "messenger")
            .firstOrNull { n.contains(" $it ") }
        return info("notifications", READ_NOTIFICATIONS, buildJsonObject { app?.let { put("app", it) }; put("limit", 8) }, lang)
    }

    // ── Batteria e rete ─────────────────────────────────────────────────────

    private fun battery(n: String, lang: String): LocalRuleMatch? {
        if (!has(n, " batteria ", " battery ", " batterie ", " carica ")) return null
        if (isCommand(n) || has(n, " risparmio ", " saver ", " economie ")) return null
        if (n.contains(" carica ") && !has(n, " quanta ", " e in carica ", " sta caricando ", " a quanto ")) return null
        return info("battery", DEVICE_STATUS, buildJsonObject { put("what", "battery") }, lang)
    }

    private fun network(n: String, lang: String): LocalRuleMatch? {
        if (!has(n, " connesso ", " connessa ", " connessione ", " internet ", " wifi ", " wi fi ", " rete ",
                " dati mobili ", " segnale ", " online ", " offline ", " server ", " connected ", " connexion ")) return null
        if (isCommand(n) || has(n, " cerca", " search", " cherche", " cos e ", " what is ", " qu est ce ")) return null
        val asks = has(n, " sono ", " siamo ", " c e ", " ho ", " com e ", " funziona ", " va ", " quale ", " che ",
            " perche ", " sei ", " am i ", " is ", " est ce ", " suis je ") || n.trim().split(' ').size <= 2
        return if (asks) info("network", DEVICE_STATUS, buildJsonObject { put("what", "network") }, lang) else null
    }

    // ── Giorni relativi ─────────────────────────────────────────────────────

    sealed class When {
        data class Offset(val days: Int) : When()
        /** 1 = lunedì … 7 = domenica (ISO). */
        data class Weekday(val iso: Int) : When()
    }

    private val weekdayWords = listOf(
        listOf("lunedi", "monday", "lundi"), listOf("martedi", "tuesday", "mardi"),
        listOf("mercoledi", "wednesday", "mercredi"), listOf("giovedi", "thursday", "jeudi"),
        listOf("venerdi", "friday", "vendredi"), listOf("sabato", "saturday", "samedi"),
        listOf("domenica", "sunday", "dimanche"),
    )

    fun dayOf(n: String): When? = when {
        has(n, " dopodomani ", " day after tomorrow ", " apres demain ") -> When.Offset(2)
        has(n, " domani ", " tomorrow ", " demain ") -> When.Offset(1)
        has(n, " oggi ", " stasera ", " stamattina ", " stanotte ", " stamani ", " today ", " tonight ", " aujourd hui ", " ce soir ") -> When.Offset(0)
        else -> weekdayWords.indexOfFirst { ws -> ws.any { n.contains(" $it ") } }.takeIf { it >= 0 }?.let { When.Weekday(it + 1) }
    }

    /**
     * Gli argomenti veri per lo strumento, dall'ora locale ([localTime], ISO-8601):
     * `weekday` → `day_offset`; per l'agenda `from`/`to` in ISO. Senza ora locale
     * l'agenda resta con il default dello strumento (prossime 24 ore).
     */
    fun resolve(match: LocalRuleMatch, localTime: String?): JsonObject {
        val now = IsoDateTime.parse(localTime)
        val args = match.args
        val weekday = (args["weekday"] as? JsonPrimitive)?.intOrNull
        val offset = (args["day_offset"] as? JsonPrimitive)?.intOrNull
            ?: if (weekday != null && now != null) CivilDate.daysUntil(CivilDate.weekday(now.year, now.month, now.day), weekday) else null
        return when (match.tool) {
            WEATHER -> buildJsonObject {
                args["location"]?.let { put("location", it) }
                put("day_offset", (offset ?: 0).coerceIn(0, 6))
            }
            CALENDAR_EVENTS -> {
                val days = (args["days"] as? JsonPrimitive)?.intOrNull ?: 1
                if (now == null) return buildJsonObject { put("label_offset", offset ?: 0); put("days", days) }
                val start = CivilDate.plusDays(now.year, now.month, now.day, offset ?: 0)
                val last = CivilDate.plusDays(start.first, start.second, start.third, days - 1)
                buildJsonObject {
                    // oggi: da adesso a fine giornata sarebbe più preciso, ma «cosa ho oggi» vuole tutta la giornata
                    put("from", CivilDate.iso(start))
                    put("to", CivilDate.iso(last))
                    put("label_offset", offset ?: 0)
                    put("days", days)
                }
            }
            else -> args
        }
    }
}

/** Calendario civile senza librerie (algoritmi di H. Hinnant): giorni, giorno della settimana. */
object CivilDate {
    fun toDays(y0: Int, m: Int, d: Int): Long {
        val y = if (m <= 2) y0 - 1 else y0
        val era = (if (y >= 0) y else y - 399) / 400
        val yoe = y - era * 400
        val doy = (153 * (if (m > 2) m - 3 else m + 9) + 2) / 5 + d - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era.toLong() * 146097 + doe - 719468
    }

    fun fromDays(z0: Long): Triple<Int, Int, Int> {
        val z = z0 + 719468
        val era = (if (z >= 0) z else z - 146096) / 146097
        val doe = (z - era * 146097).toInt()
        val yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365
        val doy = doe - (365 * yoe + yoe / 4 - yoe / 100)
        val mp = (5 * doy + 2) / 153
        val d = doy - (153 * mp + 2) / 5 + 1
        val m = if (mp < 10) mp + 3 else mp - 9
        val y = (yoe + era * 400).toInt() + if (m <= 2) 1 else 0
        return Triple(y, m, d)
    }

    /** 1 = lunedì … 7 = domenica. */
    fun weekday(y: Int, m: Int, d: Int): Int = (((toDays(y, m, d) + 3) % 7 + 7) % 7).toInt() + 1

    fun plusDays(y: Int, m: Int, d: Int, n: Int): Triple<Int, Int, Int> = fromDays(toDays(y, m, d) + n)

    /** Giorni da [from] al prossimo [to] (0 = oggi stesso). */
    fun daysUntil(from: Int, to: Int): Int = ((to - from) % 7 + 7) % 7

    fun iso(t: Triple<Int, Int, Int>): String =
        "${t.first}-${t.second.toString().padStart(2, '0')}-${t.third.toString().padStart(2, '0')}"
}
