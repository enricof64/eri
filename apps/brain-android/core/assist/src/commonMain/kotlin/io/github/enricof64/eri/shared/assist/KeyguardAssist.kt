// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist

import io.github.enricof64.eri.shared.assist.local.LocalRuleMatch
import io.github.enricof64.eri.shared.assist.local.LocalRules
import io.github.enricof64.eri.shared.assist.local.LocalText
import kotlin.math.roundToInt

/**
 * Cosa può fare l'Assist SOPRA la schermata di blocco (telefono di prova, 07/10: il
 * tasto laterale col telefono bloccato apriva una sessione che il sistema
 * nascondeva dopo ~800 ms, senza mai disegnarla).
 *
 * Chi ha in mano il telefono bloccato non è per forza il proprietario, quindi sopra il
 * blocco si risponde solo a ciò che non dice nulla di lui e non agisce sul
 * telefono:
 * - ora e data (dall'orologio del telefono);
 * - meteo di oggi, SENZA il nome del luogo (sarebbe dire dov'è il proprietario);
 * - timer e sveglia (regole di livello 0, nessun dato letto, nessun messaggio).
 *
 * Tutto il resto — memorie, contatti, agenda, SMS, chiamate, app, torcia,
 * volume, qualsiasi domanda aperta — chiede lo sblocco e prosegue dopo.
 * Principio, lo stesso delle regole L0: **nel dubbio, sblocco**. Le frasi
 * sicure si riconoscono per intero (lista chiusa), non per sottostringa:
 * «che ore sono» sì, «a che ora è la riunione» no.
 */
sealed class LockedTurn {
    data object Empty : LockedTurn()
    data class Time(val lang: String) : LockedTurn()
    data class Date(val lang: String) : LockedTurn()
    data class Weather(val lang: String) : LockedTurn()
    /** Timer o sveglia: lo strumento del Device Agent da eseguire così com'è. */
    data class Device(val match: LocalRuleMatch) : LockedTurn()
    /** Serve lo sblocco; [why] finisce nel log: `personale` o `azione:<regola>`. */
    data class NeedsUnlock(val why: String, val lang: String) : LockedTurn()
}

object KeyguardAssist {
    /** Le sole regole L0 eseguibili col telefono bloccato. */
    val SAFE_RULES: Set<String> = setOf("timer", "alarm")

    private val politeStart = listOf(
        "ehi eri", "hey eri", "ok eri", "eri", "per favore", "scusa", "senti", "mi dici", "mi sai dire", "sai dirmi",
        "puoi dirmi", "dimmi", "sai", "please", "excuse me", "tell me", "can you tell me", "do you know",
        "dis moi", "tu peux me dire", "est ce que tu sais", "s il te plait",
    )
    private val politeEnd = listOf(
        "per favore", "grazie", "eri", "adesso", "ora", "please", "thanks", "now", "s il te plait", "merci", "maintenant",
    )

    private val timePhrases = setOf(
        "che ore sono", "che ora e", "che ora sono", "che ore e", "l ora",
        "what time is it", "what s the time", "what is the time", "the time", "time",
        "quelle heure est il", "il est quelle heure", "quelle heure il est", "quelle heure",
    )
    private val datePhrases = setOf(
        "che giorno e oggi", "che giorno e", "che giorno siamo", "oggi che giorno e",
        "quanti ne abbiamo oggi", "quanti ne abbiamo", "che data e oggi", "che data e", "data di oggi",
        "what day is it", "what day is it today", "what s the date", "what is the date", "what is the date today",
        "what s today s date", "what is today s date", "today s date",
        "quel jour sommes nous", "on est quel jour", "quel jour on est", "quel jour est on", "quelle est la date",
        "quelle est la date d aujourd hui", "on est le combien",
    )
    private val weatherPhrases = setOf(
        "che tempo fa", "che tempo fa oggi", "che tempo fa fuori", "meteo", "il meteo", "meteo di oggi", "il meteo di oggi",
        "com e il meteo", "com e il tempo", "com e il tempo oggi", "previsioni", "le previsioni", "previsioni del tempo",
        "what s the weather", "what is the weather", "what s the weather like", "how s the weather", "weather",
        "the weather", "weather today", "the weather today",
        "quel temps fait il", "il fait quel temps", "quel temps il fait", "meteo aujourd hui", "quelle est la meteo", "la meteo",
    )

    fun classify(raw: String): LockedTurn {
        val n = LocalText.normalize(raw)
        if (n.isBlank()) return LockedTurn.Empty
        val vs = variants(n)
        if ("" in vs) return LockedTurn.Empty // solo convenevoli («ehi ERI»)
        val core = vs.filter { it.isNotEmpty() }.minByOrNull { it.length } ?: n
        val lang = langOf(core, raw)
        if (vs.any { it in timePhrases }) return LockedTurn.Time(lang)
        if (vs.any { it in datePhrases }) return LockedTurn.Date(lang)
        if (vs.any { it in weatherPhrases }) return LockedTurn.Weather(lang)
        val m = LocalRules.match(raw)
        if (m != null) {
            return if (m.rule in SAFE_RULES) LockedTurn.Device(m) else LockedTurn.NeedsUnlock("azione:${m.rule}", m.lang)
        }
        return LockedTurn.NeedsUnlock("personale", lang)
    }

    /**
     * La frase e tutte le sue versioni senza convenevoli all'inizio o alla fine
     * («ehi ERI, che ore sono adesso?» → … «che ore sono»). Tutte, non solo la
     * più corta: «dimmi l'ora» deve restare «l ora», non diventare «l».
     */
    internal fun variants(normalized: String): Set<String> {
        val out = linkedSetOf(normalized)
        val queue = ArrayDeque(listOf(normalized))
        while (queue.isNotEmpty() && out.size < 64) {
            val s = queue.removeFirst()
            val next = politeStart.filter { s.startsWith("$it ") }.map { s.removePrefix("$it ").trim() } +
                politeEnd.filter { s.endsWith(" $it") }.map { s.removeSuffix(" $it").trim() } +
                listOfNotNull(s.takeIf { it in politeStart || it in politeEnd }?.let { "" })
            for (v in next) if (out.add(v)) queue.addLast(v)
        }
        return out
    }

    private fun langOf(core: String, raw: String): String {
        val padded = " $core "
        return when {
            listOf(" quelle ", " quel ", " temps ", " jour ", " heure ", " est il ", " meteo aujourd ").any { padded.contains(it) } -> "fr"
            listOf(" what ", " time ", " weather ", " day ", " date ", " the ").any { padded.contains(it) } &&
                !padded.contains(" data ") -> "en"
            core.isNotEmpty() && core.split(' ').any { it in setOf("che", "giorno", "tempo", "ore", "ora", "oggi", "meteo") } -> "it"
            else -> LocalRules.languageOf(raw)
        }
    }

    // ── Risposte ────────────────────────────────────────────────────────────

    fun timeAnswer(hour: Int, minute: Int, lang: String): String {
        val mm = minute.toString().padStart(2, '0')
        return when (lang) {
            "fr" -> "Il est $hour h $mm."
            "en" -> "It's $hour:$mm."
            else -> if (hour == 1) "È l'1:$mm." else "Sono le $hour:$mm."
        }
    }

    private val daysIt = listOf("lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica")
    private val daysFr = listOf("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
    private val daysEn = listOf("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
    private val monthsIt = listOf("gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre")
    private val monthsFr = listOf("janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre")
    private val monthsEn = listOf("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")

    /** [dayOfWeek] 1 = lunedì … 7 = domenica (ISO), [month] 1…12. */
    fun dateAnswer(dayOfWeek: Int, day: Int, month: Int, lang: String): String {
        val d = (dayOfWeek - 1).coerceIn(0, 6)
        val m = (month - 1).coerceIn(0, 11)
        return when (lang) {
            "fr" -> "Nous sommes ${daysFr[d]} ${if (day == 1) "1er" else day} ${monthsFr[m]}."
            "en" -> "Today is ${daysEn[d]}, ${monthsEn[m]} $day."
            else -> "Oggi è ${daysIt[d]} $day ${monthsIt[m]}."
        }
    }

    /** Il meteo senza il luogo: sopra il blocco il nome della città direbbe dov'è il proprietario. */
    fun weatherAnswer(text: String, temp: Double?, min: Double?, max: Double?, lang: String): String {
        val t = temp?.roundToInt()
        val desc = text.trim().trimEnd('.')
        val now = when (lang) {
            "fr" -> listOfNotNull(t?.let { "Il fait $it°" }, desc.ifEmpty { null }).joinToString(", ")
            "en" -> listOfNotNull(t?.let { "It's $it°" }, desc.ifEmpty { null }).joinToString(", ")
            else -> listOfNotNull(t?.let { "Ci sono $it°" }, desc.ifEmpty { null }).joinToString(", ")
        }
        val range = if (min != null && max != null) {
            when (lang) {
                "fr" -> "Aujourd'hui entre ${min.roundToInt()}° et ${max.roundToInt()}°."
                "en" -> "Today between ${min.roundToInt()}° and ${max.roundToInt()}°."
                else -> "Oggi fra ${min.roundToInt()}° e ${max.roundToInt()}°."
            }
        } else ""
        return listOf(if (now.isEmpty()) "" else "$now.", range).filter { it.isNotEmpty() }.joinToString(" ")
            .ifEmpty { unavailable(lang) }
    }

    fun unavailable(lang: String): String = when (lang) {
        "fr" -> "Je n'arrive pas à avoir la météo maintenant."
        "en" -> "I can't get the weather right now."
        else -> "Non riesco a leggere il meteo adesso."
    }

    /** Detto prima di chiedere lo sblocco. */
    fun unlockPrompt(lang: String): String = when (lang) {
        "fr" -> "Déverrouille le téléphone et je continue."
        "en" -> "Unlock the phone and I'll carry on."
        else -> "Sblocca il telefono e continuo."
    }
}
