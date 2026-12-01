// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.car

import io.github.enricof64.eri.shared.device.NameText

/** Risposta a voce a «Confermi?». */
enum class YesNo { YES, NO, UNKNOWN }

/**
 * P6 «ERI in auto»: la risposta detta a voce a una conferma (SMS, chiamata),
 * in italiano, francese e inglese.
 *
 * Regola di sicurezza: nel dubbio NON si esegue. Si dice [YesNo.YES] solo se
 * la frase è corta, comincia con un «sì» e non contiene nessuna negazione;
 * una frase che mescola sì e no («sì… no, aspetta») è [YesNo.UNKNOWN] e la
 * conferma resta ai pulsanti sullo schermo dell'auto. Un verbo d'azione da
 * solo («manda», «esegui») vale come sì; con altre parole no: «chiama Marco
 * invece» o «manda a Marco» non devono far partire l'azione per Bob.
 */
object VoiceConfirmation {
    /** Espressioni di assenso, già normalizzate (minuscole, senza accenti né apostrofi). */
    private val YES: List<String> = listOf(
        // it
        "si", "certo", "certamente", "ok", "okay", "okei", "va bene", "vabbene", "vabene", "confermo", "conferma",
        "esatto", "perfetto", "procedi", "vai", "vai pure", "fallo", "d accordo", "daccordo", "giusto", "assolutamente",
        // the pill (SPEC §82): the action's own verb, alone, is a yes («manda a Marco» is not: more words)
        "manda", "mandalo", "mandala", "invia", "invialo", "inviala", "esegui", "eseguilo",
        // fr
        "oui", "ouais", "d accord", "dac", "bien sur", "je confirme", "confirme", "exactement", "exact", "vas y", "allez y", "parfait",
        // en
        "yes", "yeah", "yep", "yup", "sure", "confirm", "confirmed", "go ahead", "do it", "correct", "right", "absolutely", "of course",
    )

    /** Negazioni e ripensamenti: basta una per non eseguire. */
    private val NO: List<String> = listOf(
        // it
        "no", "non", "annulla", "annullare", "lascia perdere", "lascia stare", "aspetta", "ferma", "fermati", "stop", "nessuno", "niente", "neanche",
        // fr
        "non merci", "annule", "annuler", "laisse tomber", "attends", "pas", "arrete",
        // en
        "nope", "nah", "cancel", "don t", "dont", "do not", "wait", "abort", "never mind", "nevermind", "not",
    )

    /** Parole di cortesia che non cambiano il senso («sì grazie», «ok pure»). */
    private val FILLER = setOf("grazie", "pure", "dai", "merci", "thanks", "thank", "you", "please", "per", "favore", "s", "il", "te", "plait", "vous")

    /** Oltre questa lunghezza una frase non è più un «sì» e basta. */
    private const val MAX_YES_TOKENS = 5

    fun parse(text: String): YesNo {
        val tokens = NameText.tokens(text.replace('\'', ' ').replace('’', ' '))
        if (tokens.isEmpty()) return YesNo.UNKNOWN
        val hasNo = NO.any { containsPhrase(tokens, it) }
        val hasYes = YES.any { containsPhrase(tokens, it) }
        if (hasNo && hasYes) return YesNo.UNKNOWN
        if (hasNo) return YesNo.NO
        if (!hasYes) return YesNo.UNKNOWN
        // Un «sì» deve aprire la frase e la frase deve essere corta, senza altro contenuto.
        if (YES.none { startsWithPhrase(tokens, it) }) return YesNo.UNKNOWN
        val meaningful = tokens.filter { it !in FILLER }
        if (meaningful.size > MAX_YES_TOKENS) return YesNo.UNKNOWN
        val leftover = removePhrases(meaningful, YES)
        return if (leftover.isEmpty()) YesNo.YES else YesNo.UNKNOWN
    }

    /** Il primo risultato chiaro fra le alternative del riconoscitore (la più probabile prima). */
    fun parseBest(alternatives: List<String>): YesNo =
        alternatives.asSequence().map { parse(it) }.firstOrNull { it != YesNo.UNKNOWN } ?: YesNo.UNKNOWN

    private fun phraseTokens(p: String) = p.split(' ')

    private fun containsPhrase(tokens: List<String>, phrase: String): Boolean {
        val p = phraseTokens(phrase)
        if (p.size > tokens.size) return false
        for (i in 0..tokens.size - p.size) if (tokens.subList(i, i + p.size) == p) return true
        return false
    }

    private fun startsWithPhrase(tokens: List<String>, phrase: String): Boolean {
        val p = phraseTokens(phrase)
        return p.size <= tokens.size && tokens.subList(0, p.size) == p
    }

    /** Toglie tutte le espressioni di [phrases] (prima le più lunghe) e restituisce ciò che resta. */
    private fun removePhrases(tokens: List<String>, phrases: List<String>): List<String> {
        val sorted = phrases.map(::phraseTokens).sortedByDescending { it.size }
        val out = mutableListOf<String>()
        var i = 0
        loop@ while (i < tokens.size) {
            for (p in sorted) {
                if (i + p.size <= tokens.size && tokens.subList(i, i + p.size) == p) { i += p.size; continue@loop }
            }
            out += tokens[i]; i++
        }
        return out
    }
}
