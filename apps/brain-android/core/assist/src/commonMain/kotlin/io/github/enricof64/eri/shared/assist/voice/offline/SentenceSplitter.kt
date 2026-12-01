// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

/**
 * Taglia in frasi un testo che arriva a pezzi (i `delta` del modello locale),
 * per sintetizzare e far suonare la prima frase mentre le altre si scrivono
 * ancora — la stessa idea del TTS a frasi del server (P1).
 *
 * Regole, in ordine:
 * - fine frase = `.` `!` `?` `…` (anche ripetuti, anche seguiti da `»` `"` `)`)
 *   SEGUITO da spazio o a capo; un punto senza spazio dopo («3.5», «www.x.it»)
 *   non taglia;
 * - non si taglia dopo le abbreviazioni comuni in it/fr/en (sig., dott., ecc.,
 *   M., Mme., Mr., Dr., p.es., etc.) né dopo un'iniziale («A. Rossi»);
 * - a capo taglia sempre (elenchi);
 * - una frase lunga oltre [maxChars] si spezza alla virgola (o allo spazio)
 *   più vicina al limite: Piper su una frase da 400 caratteri farebbe aspettare;
 * - la PRIMA frase, se arriva a [firstMaxChars] senza punto, si spezza alla
 *   prima virgola dopo [firstMinChars]: è quella che decide quando si sente il
 *   primo suono.
 * Pezzi più corti di [minChars] (es. «Sì.») si uniscono alla frase dopo, salvo
 * a fine testo.
 */
class SentenceSplitter(
    private val maxChars: Int = 220,
    private val firstMinChars: Int = 24,
    private val firstMaxChars: Int = 90,
    private val minChars: Int = 3,
) {
    private val buf = StringBuilder()
    private var emitted = 0

    /** Aggiunge un pezzo di testo; ritorna le frasi complete (eventualmente nessuna). */
    fun push(delta: String): List<String> {
        buf.append(delta)
        return drain(final = false)
    }

    /** Fine del testo: ritorna ciò che resta (l'ultima frase, anche senza punto). */
    fun flush(): List<String> {
        val out = drain(final = true).toMutableList()
        val rest = buf.toString().trim()
        buf.clear()
        if (rest.isNotEmpty()) out += rest
        return out
    }

    private fun drain(final: Boolean): List<String> {
        val out = mutableListOf<String>()
        while (true) {
            var cut = findCut(final, 0) ?: break
            // troppo corta per valere un giro di sintesi («Sì.»): si unisce alla frase dopo
            while (buf.substring(0, cut).count { it.isLetterOrDigit() } < minChars) {
                cut = findCut(final, cut) ?: return out
            }
            val sentence = buf.substring(0, cut).trim()
            buf.deleteRange(0, cut)
            if (sentence.isNotEmpty()) { out += sentence; emitted++ }
        }
        return out
    }

    /** Indice (esclusivo) dove finisce la prossima frase completa in [buf], o null. */
    private fun findCut(final: Boolean, from: Int): Int? {
        val s = buf
        var i = from
        while (i < s.length) {
            val c = s[i]
            if (c == '\n') return i + 1
            if (c == '.' || c == '!' || c == '?' || c == '…') {
                var j = i + 1
                while (j < s.length && (s[j] == '.' || s[j] == '!' || s[j] == '?' || s[j] == '…')) j++
                while (j < s.length && s[j] in CLOSERS) j++
                if (j >= s.length) {
                    // il punto è l'ultimo carattere: non si sa ancora se segue uno spazio
                    return if (final) j else null
                }
                if (s[j].isWhitespace() && !(c == '.' && j == i + 1 && isAbbreviation(s, i))) return j
                i = j
                continue
            }
            i++
        }
        // nessun punto: spezzare una frase troppo lunga (o la prima, per partire prima)
        val limit = if (emitted == 0) firstMaxChars else maxChars
        if (s.length > limit) {
            val minAt = maxOf(from, if (emitted == 0) firstMinChars else maxChars / 3)
            val comma = lastIndexIn(s, minAt, limit) { it == ',' || it == ';' || it == ':' }
            if (comma != null) return comma + 1
            if (emitted > 0 || s.length > maxChars) {
                val space = lastIndexIn(s, minAt, limit) { it == ' ' }
                if (space != null) return space + 1
            }
        }
        return null
    }

    private inline fun lastIndexIn(s: CharSequence, from: Int, to: Int, pred: (Char) -> Boolean): Int? {
        var k = minOf(to, s.length - 1)
        while (k >= from) {
            if (pred(s[k])) return k
            k--
        }
        return null
    }

    /** Il punto in posizione [dot] chiude un'abbreviazione o un'iniziale? */
    private fun isAbbreviation(s: CharSequence, dot: Int): Boolean {
        var k = dot - 1
        while (k >= 0 && (s[k].isLetter() || s[k] == '.')) k--
        val word = s.substring(k + 1, dot).lowercase()
        if (word.isEmpty()) return false
        if (word.length == 1 && word[0].isLetter() && s[dot - 1].isUpperCase()) return true // iniziale «A.»
        return word in ABBREVIATIONS
    }

    companion object {
        private const val CLOSERS = "»\"')]”’"
        private val ABBREVIATIONS = setOf(
            // it
            "sig", "sigg", "sig.ra", "dott", "dott.ssa", "prof", "ing", "avv", "geom", "arch", "ecc", "es", "p.es",
            "pag", "n", "nr", "tel", "c.so", "v.le", "p.zza", "s.p.a", "s.r.l", "dr",
            // fr
            "m", "mme", "mlle", "mm", "me", "st", "ste", "cf", "etc", "env", "p.ex",
            // en
            "mr", "mrs", "ms", "jr", "sr", "vs", "e.g", "i.e", "no", "approx",
        )
    }
}
