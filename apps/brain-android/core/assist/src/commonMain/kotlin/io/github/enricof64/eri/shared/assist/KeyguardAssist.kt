// SPDX-License-Identifier: MPL-2.0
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
 * Chi ha in mano il telefono bloccato non è per forza il proprietario. Regola di
 * sicurezza che non cambia: **un dato privato non si dice e non si mostra mai sopra il
 * blocco**. Dentro questo limite (26/12, «troppo limitante») si risponde a tutto ciò
 * che non legge né scrive dati personali:
 * - convenevoli (ciao, come stai, grazie, a dopo): lista chiusa, risposta fissa;
 * - ora e data (dall'orologio del telefono);
 * - meteo di oggi, SENZA il nome del luogo (sarebbe dire dov'è il proprietario);
 * - timer, sveglia, torcia, volume, musica: regole di livello 0, nessun dato letto,
 *   nessun messaggio, nessuna conferma (strumenti a rischio basso);
 * - una domanda aperta senza segni di dato personale è «generale»: non la risponde il
 *   telefono (vedi `LockedRouting`).
 *
 * Tutto il resto — memorie, contatti, agenda, SMS, chiamate, app, navigazione, posta,
 * soldi, file, casa — chiede lo sblocco e prosegue dopo, con una frase che dice perché.
 * Principio, lo stesso delle regole L0: **nel dubbio, sblocco**. Le frasi sicure si
 * riconoscono per intero (lista chiusa), non per sottostringa: «che ore sono» sì,
 * «a che ora è la riunione» no.
 */
sealed class LockedTurn {
    data object Empty : LockedTurn()
    data class Time(val lang: String) : LockedTurn()
    data class Date(val lang: String) : LockedTurn()
    data class Weather(val lang: String) : LockedTurn()
    /** Convenevoli: saluto, «come stai», grazie, congedo. Risposta fissa, nessun dato. */
    data class Chat(val kind: ChatKind, val lang: String) : LockedTurn()
    /** Timer o sveglia: lo strumento del Device Agent da eseguire così com'è. */
    data class Device(val match: LocalRuleMatch) : LockedTurn()
    /**
     * Serve lo sblocco; [why] finisce nel log: `personale` (tocca dati del proprietario),
     * `generale` (domanda aperta senza segni di dato personale: non la sa il telefono da solo)
     * o `azione:<regola>`.
     */
    data class NeedsUnlock(val why: String, val lang: String) : LockedTurn() {
        /** Una domanda aperta (non un'azione sul telefono): l'unica che può andare al server. */
        val isOpenQuestion: Boolean get() = why == PERSONAL || why == GENERAL
        /** Tocca dati privati: non si risponde mai sopra il blocco senza il proprietario riconosciuto. */
        val isPersonal: Boolean get() = why == PERSONAL

        companion object {
            const val PERSONAL = "personale"
            const val GENERAL = "generale"
        }
    }
}

enum class ChatKind { GREETING, HOW_ARE_YOU, THANKS, GOODBYE }

object KeyguardAssist {
    /** Le sole regole L0 eseguibili col telefono bloccato. */
    val SAFE_RULES: Set<String> = setOf("timer", "alarm", "flashlight", "flashlight_spell", "volume", "media")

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


    // Convenevoli: liste chiuse, per lingua (la lingua della risposta è quella della frase).
    private val chatPhrases: List<Triple<ChatKind, String, Set<String>>> = listOf(
        Triple(ChatKind.GREETING, "it", setOf("ciao", "ciao ciao", "salve", "buongiorno", "buon giorno", "buonasera", "buon pomeriggio", "buonanotte", "ehila", "ehi")),
        Triple(ChatKind.GREETING, "en", setOf("hello", "hi", "hey", "hi there", "hello there", "good morning", "good afternoon", "good evening")),
        Triple(ChatKind.GREETING, "fr", setOf("bonjour", "salut", "bonsoir", "coucou")),
        Triple(ChatKind.HOW_ARE_YOU, "it", setOf("come stai", "come va", "come butta", "tutto bene", "come te la passi")),
        Triple(ChatKind.HOW_ARE_YOU, "en", setOf("how are you", "how are you doing", "how s it going", "how do you do", "what s up")),
        Triple(ChatKind.HOW_ARE_YOU, "fr", setOf("ca va", "comment ca va", "comment vas tu", "comment tu vas", "tu vas bien")),
        Triple(ChatKind.THANKS, "it", setOf("grazie", "grazie mille", "mille grazie", "ti ringrazio", "grazie tante")),
        Triple(ChatKind.THANKS, "en", setOf("thanks", "thank you", "thanks a lot", "thank you very much", "cheers")),
        Triple(ChatKind.THANKS, "fr", setOf("merci", "merci beaucoup", "merci bien")),
        Triple(ChatKind.GOODBYE, "it", setOf("a dopo", "arrivederci", "a presto", "buona giornata", "buona serata", "ci vediamo", "a domani", "alla prossima")),
        Triple(ChatKind.GOODBYE, "en", setOf("bye", "goodbye", "see you", "see you later", "see you soon", "have a good day", "talk to you later")),
        Triple(ChatKind.GOODBYE, "fr", setOf("au revoir", "a bientot", "a plus tard", "a plus", "bonne journee", "bonne soiree", "a demain")),
    )

    /** Signs that a question is about the owner or their data: the phone never answers these on its own (padded, normalised). */
    private val privateMarkers = listOf(
        // Second Brain, notes, documents
        " ricord", " memori", " diario ", " journal ", " document", " fattur", " contratt", " bollett", " ricevut", " scontrin",
        " brain ", " nota ", " note ", " appunt", " wiki ", " task ", " attivita ", " promemoria ", " reminder", " remember ",
        " memory ", " file ", " files ", " cartell", " folder ", " pdf ",
        // calendar, people, contacts
        " agenda ", " calendario ", " calendar ", " appuntament", " impegn", " riunion", " meeting", " compleann", " birthday",
        " anniversar", " contatt", " rubrica ", " contact ", " rendez vous ", " rappel ", " chi e ", " chi era ", " who is ", " qui est ",
        // mail, messages, calls
        " mail ", " email ", " e mail ", " posta ", " messagg", " sms ", " whatsapp ", " telegram ", " chiamat", " chiamate ", " call log ",
        " voicemail ", " segreteria ",
        // money, health, documents of identity
        " soldi ", " conto ", " saldo ", " banca ", " bancari", " spese ", " spesa ", " stipendio ", " patrimonio ", " tasse ",
        " imposte ", " bonifico ", " iban ", " password ", " codice ", " passaporto ", " salute ", " medic", " ricetta ", " farmac",
        " balance ", " bank ", " salary ", " tax ", " taxes ", " passport ", " health ", " prescription ",
        // home and cameras
        " casa ", " luce ", " luci ", " termostat", " riscaldament", " tapparell", " telecamer", " antifurt", " allarme di casa ", " home ", " lights ",
        " thermostat ", " camera ", " cameras ",
        // photos and places
        " foto ", " photo ", " photos ", " immagin", " dove sono ", " dove abito ", " where am i ", " where do i live ", " indirizzo ", " address ",
        // possessives and the person themself
        " mio ", " mia ", " miei ", " mie ", " nostro ", " nostra ", " nostri ", " nostre ", " my ", " mine ", " our ", " mon ", " mes ",
        " notre ", " nos ", " di me ", " su di me ", " about me ", " moi ", " famiglia ", " moglie ", " marito ", " figli ",
        " figlio ", " figlia ", " wife ", " husband ", " family ", " kids ",
    )

    private fun chatOf(vs: Set<String>): LockedTurn.Chat? {
        for ((kind, lang, phrases) in chatPhrases) if (vs.any { it in phrases }) return LockedTurn.Chat(kind, lang)
        return null
    }

    /** Does the (normalised) question show a sign of personal data? Whole words, three languages. */
    internal fun looksPersonal(normalized: String): Boolean {
        val padded = " $normalized "
        return privateMarkers.any { padded.contains(it) }
    }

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
        chatOf(vs)?.let { return it }
        val m = LocalRules.match(raw)
        if (m != null) {
            return if (m.rule in SAFE_RULES) LockedTurn.Device(m) else LockedTurn.NeedsUnlock("azione:${m.rule}", m.lang)
        }
        return LockedTurn.NeedsUnlock(if (looksPersonal(n)) LockedTurn.NeedsUnlock.PERSONAL else LockedTurn.NeedsUnlock.GENERAL, lang)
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

    fun chatAnswer(kind: ChatKind, lang: String): String = when (kind) {
        ChatKind.GREETING -> when (lang) { "fr" -> "Salut ! Je t'écoute."; "en" -> "Hi! Go ahead."; else -> "Ciao! Dimmi pure." }
        ChatKind.HOW_ARE_YOU -> when (lang) { "fr" -> "Tout va bien, merci ! Je t'écoute."; "en" -> "All good, thanks! Go ahead."; else -> "Tutto bene, grazie! Dimmi pure." }
        ChatKind.THANKS -> when (lang) { "fr" -> "De rien !"; "en" -> "You're welcome!"; else -> "Di niente!" }
        ChatKind.GOODBYE -> when (lang) { "fr" -> "À plus tard !"; "en" -> "See you later!"; else -> "A dopo!" }
    }

    /**
     * Detto prima di chiedere lo sblocco: dice PERCHÉ (dati personali, azione sul telefono, risposta
     * che il telefono da solo non sa) e che la domanda riprende dopo lo sblocco. Senza il nome
     * dell'assistente e senza genere, così vale per qualsiasi nome.
     */
    fun unlockPrompt(lang: String, why: String = LockedTurn.NeedsUnlock.PERSONAL): String = when {
        why.startsWith("azione") -> when (lang) {
            "fr" -> "Pour faire ça, il faut déverrouiller le téléphone. Je m'en occupe juste après."
            "en" -> "I need the phone unlocked to do that. I'll do it right after."
            else -> "Per farlo serve che sblocchi il telefono. Lo faccio subito dopo."
        }
        why == LockedTurn.NeedsUnlock.GENERAL -> when (lang) {
            "fr" -> "Là, je ne peux pas répondre sans réseau ou sans déverrouillage. Déverrouille et je reprends ta question."
            "en" -> "I can't answer that from the lock screen right now. Unlock the phone and I'll pick up your question."
            else -> "Da bloccato qui non riesco a risponderti. Sblocca il telefono e riprendo la tua domanda."
        }
        else -> when (lang) {
            "fr" -> "Pour ça, il faut déverrouiller le téléphone : ce sont tes données personnelles. Je réponds juste après."
            "en" -> "I need the phone unlocked for that: it's your personal data. I'll answer right after."
            else -> "Per questo serve che sblocchi il telefono: sono dati personali. Ti rispondo subito dopo."
        }
    }
}
