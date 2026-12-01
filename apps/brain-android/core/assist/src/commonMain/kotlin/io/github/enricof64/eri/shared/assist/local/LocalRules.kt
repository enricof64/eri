// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put

/**
 * Una regola di livello 0 che ha riconosciuto la frase: lo strumento del
 * telefono da eseguire così com'è (stessi nomi e argomenti del Device Agent,
 * SPEC §1.6) e la frase di conferma da dire/mostrare.
 */
data class LocalRuleMatch(
    /** Quale regola: `timer`, `alarm`, `flashlight`, `flashlight_spell`, `volume`, `media`, `open_app`, `navigate`, `dnd`. */
    val rule: String,
    val tool: String,
    val args: JsonObject,
    /** Conferma parlata dai modelli («Timer di 3 minuti avviato»), nella lingua della frase. */
    val say: String,
    /** `it`, `fr` o `en`. */
    val lang: String,
)

/**
 * Livello 0 del routing (SPEC §4.B): comandi chiusi riconosciuti con regole,
 * senza modello e senza rete (< 100 ms; in pratica < 1 ms).
 *
 * Principio: **nel dubbio, null**. Una frase non riconosciuta sale al modello
 * locale o al cloud e costa un secondo; una frase riconosciuta male fa una
 * cosa sbagliata sul telefono. Quindi: domande, negazioni, richieste composte
 * («… e poi …»), annullamenti («cancella il timer») e oggetti che non sono del
 * telefono («apri la porta», «accendi la luce» → casa → cloud) restano fuori.
 *
 * Azioni rischiose (SMS, chiamate) MAI qui: nessuna regola produce `send_sms` o `call`.
 */
object LocalRules {

    fun match(text: String): LocalRuleMatch? {
        if (text.length > 160) return null
        var n = LocalText.normalize(text)
        // Le tre grafie di «non disturbare» diventano un token solo, PRIMA del controllo
        // sulle negazioni: «non» e «not» qui non negano niente.
        n = (" $n ").replace(" modalita non disturbare ", " dnd ").replace(" non disturbare ", " dnd ")
            .replace(" ne pas deranger ", " dnd ").replace(" mode avion ", " modeavion ")
            .replace(" do not disturb ", " dnd ").trim()
        val w = stripPolite(LocalText.words(n))
        if (w.isEmpty() || w.size > 14) return null
        spell(w)?.let { return it }
        val s = w.joinToString(" ")
        if (isQuestion(w, s) || isNegated(w) || isCompound(w)) return null
        val lang = detectLang(w)
        return timer(w, lang) ?: volume(w, s, lang) ?: alarm(w, lang) ?: flashlight(w, lang) ?: dnd(w, lang)
            ?: media(s, lang) ?: navigate(s, lang) ?: openApp(w, lang)
    }

    /** Lingua della frase (`it`, `fr`, `en`; nel dubbio `it`), per le frasi dette dal telefono. */
    fun languageOf(text: String): String = detectLang(LocalText.words(LocalText.normalize(text)))

    // ── Filtri comuni ───────────────────────────────────────────────────────

    private val politeStart = listOf(
        listOf("ehi", "eri"), listOf("hey", "eri"), listOf("ok", "eri"), listOf("eri"), listOf("per", "favore"),
        listOf("per", "piacere"), listOf("perfavore"), listOf("puoi"), listOf("potresti"), listOf("riesci", "a"),
        listOf("mi"), listOf("dai"), listOf("allora"), listOf("ehi"), listOf("ok"), listOf("okay"),
        listOf("peux", "tu"), listOf("tu", "peux"), listOf("pourrais", "tu"), listOf("est", "ce", "que", "tu", "peux"),
        listOf("s", "il", "te", "plait"), listOf("s", "il", "vous", "plait"), listOf("stp"), listOf("svp"),
        listOf("please"), listOf("can", "you"), listOf("could", "you"), listOf("would", "you"), listOf("will", "you"),
        listOf("hey"),
    )
    private val politeEnd = listOf(
        listOf("per", "favore"), listOf("per", "piacere"), listOf("grazie"), listOf("eri"), listOf("merci"),
        listOf("s", "il", "te", "plait"), listOf("s", "il", "vous", "plait"), listOf("stp"), listOf("svp"),
        listOf("please"), listOf("thanks"), listOf("thank", "you"), listOf("subito"), listOf("adesso"), listOf("ora"),
        listOf("now"), listOf("maintenant"),
    )

    private fun stripPolite(words: List<String>): List<String> {
        var w = words
        var changed = true
        while (changed && w.isNotEmpty()) {
            changed = false
            for (p in politeStart) if (w.size > p.size && w.subList(0, p.size) == p) { w = w.drop(p.size); changed = true; break }
            for (p in politeEnd) if (w.size > p.size && w.takeLast(p.size) == p) {
                // «ora» in fondo è «adesso» solo se prima non c'è un numero («timer di un ora»).
                if (p == listOf("ora") && w.size >= 2 && (NumberWords.word(w[w.size - 2]) != null || w[w.size - 2] in setOf("un", "mezz", "mezza", "d"))) continue
                w = w.dropLast(p.size); changed = true; break
            }
        }
        return w
    }

    private val interrogatives = setOf(
        "come", "quanto", "quanta", "quanti", "quante", "perche", "cosa", "cos", "che", "chi", "quando", "dove",
        "quale", "quali", "qual", "comment", "combien", "pourquoi", "quand", "quel", "quelle", "quels", "quelles", "qu",
        "how", "what", "why", "when", "where", "which", "who", "is", "are", "does", "did", "has", "have", "c",
    )
    private val questionPhrases = listOf(
        "a che ora", "quanto manca", "quanto tempo", "e acces", "e attiv", "e spent", "funziona", "how long",
        "what time", "a quelle heure", "combien de temps", "est ce que", "c est", "e il", "e la",
    )

    private fun isQuestion(w: List<String>, s: String): Boolean =
        w.first() in interrogatives || questionPhrases.any { " $s ".contains(" $it ") } ||
            (w.first() == "do" && w.getOrNull(1) != "not") // «do you…?»; «do not disturb» è già diventato «dnd»

    private val negations = setOf("non", "no", "pas", "don", "not", "never", "mai", "jamais", "nessun", "nessuna")

    private fun isNegated(w: List<String>): Boolean = w.any { it in negations }

    /** Più comandi o un comando con condizione: il livello 0 ne fa uno, quindi meglio non farne nessuno. */
    private fun isCompound(w: List<String>): Boolean {
        val s = " " + w.joinToString(" ") + " "
        return listOf(" e poi ", " poi ", " dopo ", " quando ", " se ", " and then ", " then ", " after ", " if ",
            " puis ", " ensuite ", " apres ", " si ", " e chiama ", " e manda ", " e scrivi ").any { s.contains(it) }
    }

    private val frMarkers = setOf(
        "minuteur", "minuterie", "reveil", "reveille", "allume", "eteins", "eteint", "lampe", "torche", "son", "baisse",
        "monte", "ramene", "emmene", "maison", "travail", "bureau", "ouvre", "chanson", "morceau", "suivante", "suivant",
        "precedente", "precedent", "mets", "pour", "heure", "heures", "secondes", "une", "deux", "trois", "quatre", "cinq",
        "huit", "neuf", "dix", "vingt", "trente", "quarante", "cinquante", "demie", "quart", "moi", "du", "au",
        "jusqu", "lance", "active", "desactive", "coupe", "musique", "reprends", "mode", "de", "les", "des", "est",
    )
    private val enMarkers = setOf(
        "set", "the", "for", "me", "take", "home", "work", "turn", "on", "off", "up", "down", "next", "previous", "song",
        "track", "skip", "open", "launch", "hour", "hours", "seconds", "alarm", "wake", "flashlight", "torch", "half",
        "quarter", "at", "to", "an", "one", "two", "three", "four", "five", "seven", "eight", "nine", "ten",
        "twenty", "thirty", "forty", "fifty", "start", "music", "resume", "louder", "quieter", "my", "go", "back", "dnd_en",
    )
    private val itMarkers = setOf(
        "metti", "imposta", "avvia", "di", "da", "alle", "all", "sveglia", "svegliami", "torcia", "accendi", "spegni",
        "alza", "abbassa", "portami", "casa", "lavoro", "ufficio", "apri", "minuti", "minuto", "ore", "ora", "secondi",
        "canzone", "brano", "prossima", "prossimo", "mezza", "mezzo", "quarto", "tre", "due", "il", "lo", "la", "un",
        "una", "per", "pausa", "riprendi", "attiva", "disattiva", "musica", "fra", "tra", "verso",
    )

    private fun detectLang(w: List<String>): String {
        val fr = w.count { it in frMarkers }
        val en = w.count { it in enMarkers }
        val it = w.count { it in itMarkers }
        return when {
            fr > it && fr >= en -> "fr"
            en > it && en > fr -> "en"
            else -> "it"
        }
    }

    // ── Timer ───────────────────────────────────────────────────────────────

    private val cancelVerbs = setOf(
        "cancella", "annulla", "elimina", "togli", "rimuovi", "ferma", "fermare", "stoppa", "stop", "spegni", "disattiva",
        "sposta", "modifica", "cambia", "rimanda", "posticipa", "annule", "annuler", "supprime", "arrete", "eteins",
        "desactive", "enleve", "cancel", "delete", "remove", "disable", "snooze", "change", "move", "reset", "azzera",
        "mostra", "elenca", "leggi", "dimmi", "show", "list", "montre",
    )

    private val timerWords = setOf("timer", "countdown", "minuteur", "minuterie", "contaminuti", "cronometro")

    private fun timer(w: List<String>, lang: String): LocalRuleMatch? {
        val hasTrigger = w.any { it in timerWords } ||
            " ${w.joinToString(" ")} ".let { it.contains(" conto alla rovescia ") || it.contains(" compte a rebours ") }
        val avvisami = w.firstOrNull() in setOf("avvisami", "avvertimi", "previens") &&
            w.getOrNull(1) in setOf("tra", "fra", "dans")
        if (!hasTrigger && !avvisami) return null
        if (w.any { it in cancelVerbs }) return null
        if (w.contains("cronometro")) return null // il cronometro conta in avanti: non è set_timer
        val d = Durations.find(w) ?: return null
        if (d.seconds !in 1..86_400) return null
        val label = labelAfter(w, d.end)
        val args = buildJsonObject {
            put("seconds", d.seconds)
            label?.let { put("label", it) }
        }
        val say = when (lang) {
            "fr" -> "Minuteur de ${Durations.speak(d.seconds, "fr")} lancé"
            "en" -> "Timer set for ${Durations.speak(d.seconds, "en")}"
            else -> "Timer di ${Durations.speak(d.seconds, "it")} avviato"
        }
        return LocalRuleMatch("timer", "set_timer", args, say, lang)
    }

    /** «… per la pasta» / «pour les pâtes» / «for the pasta» dopo la durata → etichetta del timer. */
    private fun labelAfter(w: List<String>, end: Int): String? {
        val rest = w.drop(end)
        val i = rest.indexOfFirst { it == "per" || it == "pour" || it == "for" }
        if (i != 0) return null
        val articles = setOf("il", "lo", "la", "l", "i", "gli", "le", "les", "the", "un", "una", "a")
        val words = rest.drop(1).dropWhile { it in articles }
        if (words.isEmpty() || words.size > 4 || words.any { NumberWords.word(it) != null }) return null
        return words.joinToString(" ")
    }

    // ── Sveglia ─────────────────────────────────────────────────────────────

    private val alarmWords = setOf("sveglia", "svegliami", "allarme", "reveil", "reveille", "alarme", "alarm", "wake")

    private fun alarm(w: List<String>, lang: String): LocalRuleMatch? {
        if (w.none { it in alarmWords }) return null
        if (w.any { it in cancelVerbs }) return null
        val t = ClockTime.find(w) ?: return null
        val args = buildJsonObject {
            put("hour", t.hour)
            put("minutes", t.minute)
            put("skip_ui", true)
        }
        val hhmm = "${t.hour}:${t.minute.toString().padStart(2, '0')}"
        val say = when (lang) {
            "fr" -> "Réveil réglé à ${t.hour} h ${t.minute.toString().padStart(2, '0')}"
            "en" -> "Alarm set for $hhmm"
            else -> "Sveglia alle $hhmm"
        }
        return LocalRuleMatch("alarm", "set_alarm", args, say, lang)
    }

    // ── Torcia ──────────────────────────────────────────────────────────────

    private val onVerbs = setOf("accendi", "attiva", "apri", "metti", "abilita", "allume", "active", "activer", "mets", "on", "enable", "activate", "accendere", "attivare")
    private val offVerbs = setOf("spegni", "disattiva", "chiudi", "togli", "disabilita", "eteins", "eteint", "desactive", "coupe", "enleve", "off", "disable", "deactivate", "spegnere", "disattivare")

    private fun onOff(w: List<String>): Boolean? {
        val on = w.any { it in onVerbs }
        val off = w.any { it in offVerbs }
        return when {
            on && !off -> true
            off && !on -> false
            else -> null
        }
    }

    private fun flashlight(w: List<String>, lang: String): LocalRuleMatch? {
        val s = " ${w.joinToString(" ")} "
        val hit = w.any { it in setOf("torcia", "torcetta", "flashlight", "torch", "flash") } ||
            s.contains(" lampe torche ") || s.contains(" lampe de poche ") || s.contains(" torche ")
        if (!hit) return null
        // «flash della fotocamera» non è la torcia.
        if (w.any { it in setOf("fotocamera", "foto", "camera", "photo", "appareil") }) return null
        val on = onOff(w) ?: return null
        val say = when (lang) {
            "fr" -> if (on) "Lampe allumée" else "Lampe éteinte"
            "en" -> if (on) "Flashlight on" else "Flashlight off"
            else -> if (on) "Torcia accesa" else "Torcia spenta"
        }
        return LocalRuleMatch("flashlight", "flashlight", buildJsonObject { put("on", on) }, say, lang)
    }

    // ── Incantesimi (Harry Potter): «Lumos» accende la torcia, «Nox» la spegne ──

    private val lumosForms = setOf("lumos", "lumus", "lumoss", "lumous", "lumoz", "loomos", "lumoos")
    private val maximaForms = setOf("", "maxima", "maximus", "maximum", "massima", "maksima")
    private val noxForms = setOf("nox", "noks", "nocs", "nocks", "knox", "noxx")

    /**
     * True/false when the WHOLE utterance (wake word and politeness already stripped)
     * is the spell, null otherwise. Words are glued together so STT splits such as
     * «lumo s» or «lumos maxima» still match; a spell inside a longer sentence
     * («cos'è lumos in Harry Potter?») never does.
     */
    fun spellOf(words: List<String>): Boolean? {
        if (words.isEmpty() || words.size > 3) return null
        val glued = words.joinToString("")
        if (glued in noxForms) return false
        if (lumosForms.any { base -> maximaForms.any { glued == base + it } }) return true
        return null
    }

    private fun spell(w: List<String>): LocalRuleMatch? {
        val on = spellOf(w) ?: return null
        return LocalRuleMatch(
            "flashlight_spell", "flashlight", buildJsonObject { put("on", on) },
            if (on) "Lumos." else "Nox.", "it",
        )
    }

    // ── Non disturbare ──────────────────────────────────────────────────────

    private fun dnd(w: List<String>, lang: String): LocalRuleMatch? {
        if (!w.contains("dnd")) return null
        // «fino alle 7», «per un'ora»: serve un orario assoluto (until) → al modello/cloud.
        if (w.any { it in setOf("fino", "finche", "jusqu", "until", "till", "per", "pour", "for", "domani", "demain", "tomorrow") }) return null
        val others = w.filter { it != "dnd" && it !in setOf("il", "la", "le", "l", "lo", "the", "modalita", "mode", "in", "en") }
        val on = if (others.isEmpty()) true else onOff(others) ?: return null
        val say = when (lang) {
            "fr" -> if (on) "Ne pas déranger activé" else "Ne pas déranger désactivé"
            "en" -> if (on) "Do not disturb on" else "Do not disturb off"
            else -> if (on) "Non disturbare attivato" else "Non disturbare disattivato"
        }
        return LocalRuleMatch("dnd", "dnd", buildJsonObject { put("on", on) }, say, lang)
    }

    // ── Volume ──────────────────────────────────────────────────────────────

    private val upWords = setOf("alza", "aumenta", "alzare", "monte", "augmente", "up", "louder", "raise", "increase")
    private val downWords = setOf("abbassa", "diminuisci", "riduci", "abbassare", "baisse", "diminue", "down", "lower", "quieter", "decrease")

    private val bareVolumeWords = setOf(
        "piu", "forte", "piano", "un", "po", "ancora", "molto", "parecchio",
        "louder", "quieter", "a", "bit", "little", "lot", "much", "even",
    )

    private fun volume(w: List<String>, s: String, lang: String): LocalRuleMatch? {
        val padded = " $s "
        val explicit = w.contains("volume") || padded.contains(" le son ")
        val bare = padded.contains(" piu forte ") || padded.contains(" piu piano ") || w.contains("louder") || w.contains("quieter")
        if (!explicit && !bare) return null
        // Without «volume»/«le son», «più forte»/«louder» is a command only as the whole utterance
        // («più forte», «ancora un po' più piano»): «chi è più forte tra X e Y?» is not about the volume.
        if (!explicit && w.any { it !in bareVolumeWords }) return null
        val stream = when {
            w.any { it in setOf("suoneria", "squillo", "ringtone", "sonnerie", "ring", "ringer") } -> "ring"
            w.any { it in setOf("notifiche", "notifica", "notifications", "notification") } -> "notification"
            w.any { it in setOf("sveglia", "allarme", "alarm", "reveil", "alarme") } -> "alarm"
            w.any { it in setOf("chiamata", "chiamate", "call", "appel", "appels") } -> "call"
            else -> null
        }
        var level: Int? = null
        when {
            w.any { it in setOf("massimo", "max", "maximum", "tutto") } -> level = 100
            w.any { it in setOf("meta", "moitie", "half") } -> level = 50
            w.any { it in setOf("minimo", "minimum") } -> level = 10
        }
        var delta: Int? = null
        val up = w.any { it in upWords } || padded.contains(" piu forte ")
        val down = w.any { it in downWords } || padded.contains(" piu piano ")
        // Un numero dopo «a/al/à/to/at» (o con «%»/«per cento») è il livello; dopo «di/de/by» è il delta.
        for (i in w.indices) {
            val (num, used) = NumberWords.read(w, i) ?: continue
            if (num !in 0..100) continue
            val prev = w.getOrNull(i - 1)
            val next = w.getOrNull(i + used)
            val pct = next == "%" || next == "percento" || (next == "per" && w.getOrNull(i + used + 1) == "cento") ||
                (next == "pour" && w.getOrNull(i + used + 1) == "cent") || next == "percent"
            when {
                prev in setOf("di", "de", "by") && (up || down) -> delta = if (down) -num else num
                prev in setOf("a", "al", "allo", "alla", "to", "at", "sur") || pct || (!up && !down && prev == "volume") -> level = num
                else -> continue
            }
            break
        }
        if (level == null && delta == null) {
            if (up == down) return null
            delta = if (up) 15 else -15
        }
        val args = buildJsonObject {
            stream?.let { put("stream", it) }
            if (level != null) put("level", level) else put("delta", delta!!)
        }
        val say = when (lang) {
            "fr" -> level?.let { "Volume à $it %" } ?: if (delta!! > 0) "Son monté" else "Son baissé"
            "en" -> level?.let { "Volume at $it%" } ?: if (delta!! > 0) "Volume up" else "Volume down"
            else -> level?.let { "Volume al $it%" } ?: if (delta!! > 0) "Volume alzato" else "Volume abbassato"
        }
        return LocalRuleMatch("volume", "set_volume", args, say, lang)
    }

    // ── Musica ──────────────────────────────────────────────────────────────

    private val mediaPatterns: List<Pair<Regex, String>> = listOf(
        // pausa
        "(metti |mettere )?(in )?pausa( la musica| la canzone| il brano| spotify| tutto)?" to "pause",
        "(ferma|stoppa|stop|blocca)( la| alla)? (musica|canzone|riproduzione)" to "pause",
        "(mets )?(en )?pause( la musique)?" to "pause",
        "(arrete|stoppe) la musique" to "pause",
        "pause( the| my)? (music|song|playback)?" to "pause",
        "stop the music" to "pause",
        // play
        "(riprendi|riparti|fai ripartire|continua)( la musica| la riproduzione| la canzone)?" to "play",
        "(play|fai partire la musica|metti (la |un po di )?musica|riproduci( la musica)?)" to "play",
        "(reprends|relance|remets)( la musique)?" to "play",
        "(play|resume|continue)( the| my)?( music| playback)?" to "play",
        // avanti
        "(vai |passa )?(alla )?(prossima|successiva) (canzone|traccia)" to "next",
        "(vai |passa )?(al )?(prossimo|successivo) brano" to "next",
        "(canzone|traccia) (successiva|dopo)" to "next",
        "brano successivo" to "next",
        "salta( questa| la)?( canzone| traccia| brano)?" to "next",
        "(vai )?avanti( di una canzone| con la musica)?" to "next",
        "(chanson|piste|morceau) (suivante|suivant)" to "next",
        "suivant(e)?|passe a la suivante" to "next",
        "(next|skip)( song| track| this song| this)?" to "next",
        "(play )?(the )?next (song|track)" to "next",
        // indietro
        "(torna alla |metti la )?(canzone|traccia) precedente" to "previous",
        "(torna al )?brano precedente" to "previous",
        "(torna )?indietro( di una canzone)?" to "previous",
        "(chanson|piste|morceau) (precedente|precedent)|precedent(e)?|reviens en arriere" to "previous",
        "(previous|last)( song| track)|go back( a song| a track)?|previous" to "previous",
    ).map { (re, action) -> Regex("^(?:$re)$") to action }

    private fun media(s: String, lang: String): LocalRuleMatch? {
        val action = mediaPatterns.firstOrNull { it.first.matches(s) }?.second ?: return null
        val say = when (lang) {
            "fr" -> mapOf("play" to "Lecture", "pause" to "Pause", "next" to "Morceau suivant", "previous" to "Morceau précédent")
            "en" -> mapOf("play" to "Playing", "pause" to "Paused", "next" to "Next track", "previous" to "Previous track")
            else -> mapOf("play" to "Riprendo la musica", "pause" to "In pausa", "next" to "Brano successivo", "previous" to "Brano precedente")
        }.getValue(action)
        return LocalRuleMatch("media", "media_control", buildJsonObject { put("action", action) }, say, lang)
    }

    // ── Navigazione verso casa/lavoro ───────────────────────────────────────

    private val navIt = Regex(
        "^(?:(?:portami|riportami|accompagnami|guidami|naviga|navigazione|naviga fino|andiamo|torniamo|avvia la navigazione|" +
            "avvia navigazione|imposta la navigazione|strada|percorso|indicazioni|fammi strada)" +
            "(?: verso| fino| per| a| al| all| alla| l| in)*(?: mia| mio)? (casa|lavoro|ufficio)(?: mia| mio)?)$",
    )
    private val navFr = Regex(
        "^(?:(?:ramene moi|emmene moi|conduis moi|guide moi|amene moi|navigue|itineraire|on rentre|rentrons|allons|lance la navigation)" +
            "(?: vers| a| au| a la| jusqu a| jusqu| pour| chez)*(?: la| le)? (maison|moi|travail|bureau|boulot))$",
    )
    private val navEn = Regex(
        "^(?:(?:take me|drive me|navigate|directions|route|get me|bring me|lets go|let s go|start navigation)" +
            "(?: to| back| back to)*(?: the| my)? (home|work|office))$",
    )

    private fun navigate(s: String, lang: String): LocalRuleMatch? {
        val m = navIt.find(s) ?: navFr.find(s) ?: navEn.find(s) ?: return null
        val place = when (m.groupValues[1]) {
            "casa", "maison", "moi", "home" -> "casa"
            else -> "lavoro"
        }
        val home = place == "casa"
        val say = when (lang) {
            "fr" -> if (home) "Je te ramène à la maison" else "Direction le travail"
            "en" -> if (home) "Taking you home" else "Navigating to work"
            else -> if (home) "Ti porto a casa" else "Ti porto al lavoro"
        }
        return LocalRuleMatch("navigate", "navigate", buildJsonObject { put("destination", place) }, say, lang)
    }

    // ── Apri app ────────────────────────────────────────────────────────────

    private val openVerbs = setOf("apri", "avvia", "lancia", "aprimi", "ouvre", "ouvrir", "lance", "open", "launch")
    private val appFiller = setOf(
        "l", "la", "il", "lo", "le", "les", "the", "un", "una", "app", "applicazione", "application", "appli", "di", "de", "d",
        "dell", "della", "del", "my", "mia", "mio", "ma", "mon",
    )

    /** Oggetti che non sono app: casa domotica, file, finestre… (al cloud o al modello). */
    private val notApps = listOf(
        "porta", "porte", "portone", "cancello", "garage", "tapparell", "finestr", "persian", "serratur", "luc", "lamp",
        "document", "file", "cartell", "pdf", "link", "sito", "pagina", "volet", "fenetre", "door", "window", "gate",
        "light", "lumiere", "lock", "dossier", "folder", "sveglia", "timer", "torcia", "navigazione", "navigation",
        "notifich", "conto", "acqua", "gas", "rubinett", "frigo", "forno", "music", "canzon", "chanson",
        "playlist", "radio", "brano", "video", "film",
    )

    private fun openApp(w: List<String>, lang: String): LocalRuleMatch? {
        if (w.first() !in openVerbs) return null
        var rest = w.drop(1)
        while (rest.isNotEmpty() && rest.first() in appFiller) rest = rest.drop(1)
        if (rest.isEmpty() || rest.size > 3) return null
        if (rest.any { word -> notApps.any { word.startsWith(it) } }) return null
        val app = rest.joinToString(" ")
        val shown = app.split(' ').joinToString(" ") { it.replaceFirstChar { c -> c.uppercaseChar() } }
        val say = when (lang) {
            "fr" -> "J'ouvre $shown"
            "en" -> "Opening $shown"
            else -> "Apro $shown"
        }
        return LocalRuleMatch("open_app", "open_app", buildJsonObject { put("app", app) }, say, lang)
    }
}

/** Una durata trovata nelle parole: secondi e posizione [start, end). */
data class FoundDuration(val seconds: Int, val start: Int, val end: Int)

/**
 * Durate dette a voce: «3 minuti», «un'ora e un quarto», «mezz'ora», «tre
 * quarti d'ora», «un minuto e mezzo», «due ore e venti», «1,5 ore»,
 * «une demi-heure», «an hour and a half».
 */
object Durations {
    private val unitSeconds = mapOf(
        "secondo" to 1, "secondi" to 1, "sec" to 1, "s" to 1, "seconde" to 1, "secondes" to 1, "second" to 1, "seconds" to 1, "secs" to 1,
        "minuto" to 60, "minuti" to 60, "min" to 60, "minute" to 60, "minutes" to 60, "mins" to 60, "minutini" to 60,
        "ora" to 3600, "ore" to 3600, "h" to 3600, "heure" to 3600, "heures" to 3600, "hour" to 3600, "hours" to 3600, "hr" to 3600, "hrs" to 3600,
    )

    private val specials: List<Pair<List<String>, Int>> = listOf(
        listOf("tre", "quarti", "d", "ora") to 2700, listOf("trois", "quarts", "d", "heure") to 2700,
        listOf("three", "quarters", "of", "an", "hour") to 2700,
        listOf("un", "quarto", "d", "ora") to 900, listOf("quarto", "d", "ora") to 900,
        listOf("un", "quart", "d", "heure") to 900, listOf("quart", "d", "heure") to 900,
        listOf("a", "quarter", "of", "an", "hour") to 900, listOf("quarter", "of", "an", "hour") to 900,
        listOf("a", "quarter", "hour") to 900, listOf("quarter", "hour") to 900,
        listOf("mezz", "ora") to 1800, listOf("mezzora") to 1800, listOf("mezzoretta") to 1800, listOf("mezza", "ora") to 1800,
        listOf("une", "demi", "heure") to 1800, listOf("demi", "heure") to 1800,
        listOf("half", "an", "hour") to 1800, listOf("half", "hour") to 1800, listOf("a", "half", "hour") to 1800,
    )

    private fun startsAt(w: List<String>, i: Int, p: List<String>): Boolean =
        i + p.size <= w.size && w.subList(i, i + p.size) == p

    /** Il primo tratto di durata nelle parole, o null. */
    fun find(w: List<String>): FoundDuration? {
        for (i in w.indices) {
            val d = readAt(w, i)
            if (d != null) return d
        }
        return null
    }

    private fun readAt(w: List<String>, start: Int): FoundDuration? {
        var i = start
        var total = 0
        var found = false
        while (i < w.size) {
            val special = specials.firstOrNull { startsAt(w, i, it.first) }
            if (special != null) {
                total += special.second; i += special.first.size; found = true
            } else {
                val seg = segment(w, i) ?: break
                total += seg.first; i = seg.second; found = true
            }
            // Coda dopo un'unità: «e mezzo», «e un quarto», «e venti» (minuti dopo le ore).
            val joiner = w.getOrNull(i)
            if (joiner in setOf("e", "et", "and")) {
                val lastUnit = lastUnitBefore(w, i)
                when {
                    w.getOrNull(i + 1) in setOf("mezzo", "mezza", "demi", "demie") -> { total += lastUnit / 2; i += 2; continue }
                    startsAt(w, i + 1, listOf("a", "half")) -> { total += lastUnit / 2; i += 3; continue }
                    lastUnit == 3600 && startsAt(w, i + 1, listOf("un", "quarto")) -> { total += 900; i += 3; continue }
                    lastUnit == 3600 && startsAt(w, i + 1, listOf("tre", "quarti")) -> { total += 2700; i += 3; continue }
                    lastUnit == 3600 && startsAt(w, i + 1, listOf("quart")) -> { total += 900; i += 2; continue }
                    else -> {
                        // «e venti» senza unità = l'unità più piccola successiva.
                        val n = NumberWords.read(w, i + 1)
                        if (n != null && lastUnit > 1 && unitSeconds[w.getOrNull(i + 1 + n.second)] == null &&
                            specials.none { startsAt(w, i + 1, it.first) }
                        ) {
                            total += n.first * (lastUnit / 60); i += 1 + n.second; continue
                        }
                        i += 1 // «e 30 secondi»: il giro dopo legge il segmento
                        if (segment(w, i) == null && specials.none { startsAt(w, i, it.first) }) { i -= 1; break }
                    }
                }
            }
        }
        return if (found && total > 0) FoundDuration(total, start, i) else null
    }

    /** «3 minuti», «un'ora», «1.5 ore», «an hour» → (secondi, indice dopo l'unità). */
    private fun segment(w: List<String>, i: Int): Pair<Int, Int>? {
        val tok = w.getOrNull(i) ?: return null
        NumberWords.decimal(tok)?.let { d ->
            val u = unitSeconds[w.getOrNull(i + 1)] ?: return null
            return (d * u).toInt() to i + 2
        }
        // «7min», «10s»: cifre e unità attaccate.
        Regex("^(\\d+)(min|m|s|sec|h)$").matchEntire(tok)?.let { m ->
            val u = when (m.groupValues[2]) { "h" -> 3600; "s", "sec" -> 1; else -> 60 }
            return m.groupValues[1].toInt() * u to i + 1
        }
        val (n, used) = when (tok) {
            "a", "an" -> 1 to 1
            else -> NumberWords.read(w, i) ?: return null
        }
        val u = unitSeconds[w.getOrNull(i + used)] ?: return null
        return n * u to i + used + 1
    }

    private fun lastUnitBefore(w: List<String>, i: Int): Int {
        for (j in i - 1 downTo 0) {
            unitSeconds[w[j]]?.let { return it }
            if (w[j] in setOf("ora", "mezzora", "heure")) return 3600
        }
        return 60
    }

    /** «1 ora e 15 minuti», «1 heure et 15 minutes», «1 hour and 15 minutes». */
    fun speak(seconds: Int, lang: String): String {
        val h = seconds / 3600
        val m = (seconds % 3600) / 60
        val s = seconds % 60
        fun part(n: Int, one: String, many: String) = "$n ${if (n == 1) one else many}"
        val parts = buildList {
            when (lang) {
                "fr" -> {
                    if (h > 0) add(part(h, "heure", "heures")); if (m > 0) add(part(m, "minute", "minutes")); if (s > 0) add(part(s, "seconde", "secondes"))
                }
                "en" -> {
                    if (h > 0) add(part(h, "hour", "hours")); if (m > 0) add(part(m, "minute", "minutes")); if (s > 0) add(part(s, "second", "seconds"))
                }
                else -> {
                    if (h > 0) add(part(h, "ora", "ore")); if (m > 0) add(part(m, "minuto", "minuti")); if (s > 0) add(part(s, "secondo", "secondi"))
                }
            }
        }
        val join = when (lang) { "fr" -> " et "; "en" -> " and "; else -> " e " }
        return if (parts.size <= 1) parts.joinToString("") else parts.dropLast(1).joinToString(", ") + join + parts.last()
    }
}

/** Un orario della sveglia. */
data class ClockTime(val hour: Int, val minute: Int) {
    companion object {
        private val pmWords = listOf(
            listOf("di", "sera"), listOf("della", "sera"), listOf("del", "pomeriggio"), listOf("di", "pomeriggio"),
            listOf("du", "soir"), listOf("de", "l", "apres", "midi"), listOf("pm"), listOf("p", "m"), listOf("in", "the", "evening"),
            listOf("in", "the", "afternoon"), listOf("stasera"), listOf("ce", "soir"), listOf("tonight"),
        )
        private val hourWords = setOf("ore", "h", "heure", "heures", "o", "oclock")
        private val leadIns = setOf("alle", "all", "a", "per", "le", "verso", "at", "for", "pour", "vers", "sur", "to")

        /** L'orario dopo «alle»/«à»/«at» (o il primo numero che sembra un'ora). */
        fun find(w: List<String>): ClockTime? {
            val pm = pmWords.any { p -> w.windowed(p.size).any { it == p } }
            for (i in w.indices) {
                if (i > 0 && w[i - 1] !in leadIns && w[i - 1] !in setOf("sveglia", "svegliami", "alarm", "reveil", "alarme", "reveille", "moi", "me")) continue
                val t = readAt(w, i) ?: continue
                var h = t.hour
                if (pm && h in 1..11) h += 12
                return ClockTime(h % 24, t.minute)
            }
            return null
        }

        private fun readAt(w: List<String>, i: Int): ClockTime? {
            val tok = w[i]
            when (tok) {
                "mezzanotte", "minuit", "midnight" -> return ClockTime(0, 0)
                "mezzogiorno", "mezzodi", "midi", "noon" -> return ClockTime(12, 0)
            }
            Regex("^(\\d{1,2})[:.h](\\d{2})$").matchEntire(tok)?.let { m ->
                return ClockTime(m.groupValues[1].toInt(), m.groupValues[2].toInt()).takeIf { it.valid() }
            }
            Regex("^(\\d{1,2})h$").matchEntire(tok)?.let { m ->
                return withMinutes(w, i + 1, m.groupValues[1].toInt())
            }
            Regex("^(\\d{1,2})(am|pm)$").matchEntire(tok)?.let { m ->
                val h = m.groupValues[1].toInt()
                return ClockTime(if (m.groupValues[2] == "pm" && h in 1..11) h + 12 else if (m.groupValues[2] == "am" && h == 12) 0 else h, 0).takeIf { it.valid() }
            }
            val (h, used) = NumberWords.read(w, i) ?: return null
            if (h !in 0..24) return null
            var j = i + used
            if (w.getOrNull(j) in hourWords) j++
            return withMinutes(w, j, h)
        }

        private fun withMinutes(w: List<String>, j0: Int, hour: Int): ClockTime? {
            var j = j0
            val next = w.getOrNull(j)
            val minute = when {
                next in setOf("e", "et", "and") -> {
                    when {
                        w.getOrNull(j + 1) in setOf("mezza", "mezzo", "demie", "demi") -> 30
                        w.getOrNull(j + 1) == "half" || (w.getOrNull(j + 1) == "a" && w.getOrNull(j + 2) == "half") -> 30
                        (w.getOrNull(j + 1) == "un" && w.getOrNull(j + 2) == "quarto") || w.getOrNull(j + 1) == "quart" -> 15
                        w.getOrNull(j + 1) == "tre" && w.getOrNull(j + 2) == "quarti" -> 45
                        else -> NumberWords.read(w, j + 1)?.first?.takeIf { it in 0..59 } ?: 0
                    }
                }
                next == "meno" || next == "moins" -> {
                    val q = (w.getOrNull(j + 1) == "un" && w.getOrNull(j + 2) == "quarto") ||
                        (w.getOrNull(j + 1) in setOf("le", "un") && w.getOrNull(j + 2) == "quart")
                    val m = if (q) 15 else NumberWords.read(w, j + 1)?.first?.takeIf { it in 1..59 } ?: return null
                    return ClockTime((hour + 23) % 24, 60 - m).takeIf { it.valid() }
                }
                next == "quarter" && w.getOrNull(j + 1) in setOf("to", "past") -> null // «quarter past seven»: raro, al modello
                else -> NumberWords.read(w, j)?.first?.takeIf { it in 0..59 && (w.getOrNull(j - 1) in hourWords || it >= 10) } ?: 0
            }
            return ClockTime(hour, minute ?: return null).takeIf { it.valid() }
        }
    }

    fun valid(): Boolean = hour in 0..24 && minute in 0..59
}
