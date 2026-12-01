// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

/**
 * In che lingua parlare: quella della frase dell'utente se si riconosce con
 * sicurezza, altrimenti quella del profilo, altrimenti l'italiano.
 *
 * Parakeet v3 rileva la lingua da solo ma non la restituisce: la si ricava dal
 * TESTO (trascrizione per lo STT, risposta per il TTS) contando parole
 * funzionali tipiche di ciascuna lingua. Su frasi di 3-4 parole basta; su
 * «ok» o «Bob» no, ed è per questo che serve il ripiego sul profilo.
 */
object LanguagePick {
    private val STOP = mapOf(
        VoiceLang.IT to setOf(
            "il", "lo", "la", "gli", "le", "di", "che", "è", "e", "non", "un", "una", "per", "con", "sono", "mi",
            "ti", "ci", "del", "della", "dei", "alla", "nel", "come", "cosa", "questo", "quanto", "dove", "quando",
            "anche", "più", "ho", "hai", "ha", "sì", "grazie", "ciao", "buongiorno", "oggi", "domani", "perché",
            // domande e comandi brevi all'assistente (misurato sull'emulatore: «Quali luci sono accese?»
            // con le sole parole funzionali dava 1 punto e finiva sulla lingua del telefono)
            "quali", "quale", "qual", "chi", "dimmi", "mettimi", "fammi", "puoi", "voglio", "adesso", "ora", "ieri",
            "al", "ai", "alle", "nella", "sul", "sulla", "questa", "quella", "mio", "mia", "sei", "fa", "accendi",
            "spegni", "apri", "chiama", "manda", "scrivi", "ricordami", "metti", "tempo", "luci", "sveglia",
        ),
        VoiceLang.FR to setOf(
            "le", "la", "les", "de", "des", "du", "et", "est", "un", "une", "je", "tu", "il", "elle", "nous", "vous",
            "que", "qui", "pas", "ne", "pour", "avec", "dans", "sur", "ce", "c'est", "mais", "ou", "où", "quoi",
            "comment", "quand", "oui", "merci", "bonjour", "aujourd'hui", "demain", "pourquoi", "suis", "es", "au", "aux",
            "quel", "quels", "quelle", "quelles", "sont", "mon", "ma", "mes", "ton", "ta", "tes", "cette", "ces",
            "allume", "éteins", "ouvre", "appelle", "envoie", "mets", "peux", "veux", "heure", "lumières", "réveil",
        ),
        VoiceLang.EN to setOf(
            "the", "a", "an", "of", "and", "is", "are", "to", "in", "it", "you", "i", "that", "what", "how", "when",
            "where", "why", "for", "with", "on", "this", "do", "does", "can", "my", "your", "yes", "thanks", "hello",
            "today", "tomorrow", "please", "was", "be", "have", "has", "not",
            "which", "who", "turn", "open", "call", "send", "set", "remind", "me", "tell", "there", "lights",
            "weather", "time", "will", "would", "could", "off",
        ),
    )

    /** Lingua del testo, o null se non c'è abbastanza segnale (meno di 2 parole utili o pareggio). */
    fun detect(text: String): VoiceLang? {
        val words = text.lowercase()
            .replace('’', '\'')
            .split(Regex("[^\\p{L}']+"))
            .filter { it.isNotBlank() }
        if (words.isEmpty()) return null
        val scores = VoiceLang.entries.associateWith { lang ->
            val set = STOP.getValue(lang)
            words.count { w -> w in set || (lang != VoiceLang.EN && w.substringBefore('\'') + "'" in ELISIONS[lang].orEmpty()) }
        }
        val best = scores.maxBy { it.value }
        val second = scores.filterKeys { it != best.key }.maxOf { it.value }
        if (best.value < 2 || best.value == second) return null
        return best.key
    }

    /** La scelta: rilevata se c'è, altrimenti profilo, altrimenti italiano. */
    fun choose(text: String?, profile: VoiceLang?): VoiceLang =
        text?.let { detect(it) } ?: profile ?: VoiceLang.IT

    // elisioni: «l'altro», «d'accordo» (it); «j'ai», «c'est», «qu'il» (fr)
    private val ELISIONS = mapOf(
        VoiceLang.IT to setOf("l'", "d'", "un'", "dell'", "all'", "nell'", "c'"),
        VoiceLang.FR to setOf("j'", "c'", "qu'", "n'", "l'", "d'", "s'", "m'", "t'"),
    )
}
