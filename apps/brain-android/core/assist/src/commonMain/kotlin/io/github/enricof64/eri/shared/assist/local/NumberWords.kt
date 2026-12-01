// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

/**
 * Testo normalizzato per le regole di livello 0 (SPEC §4.B): minuscole, senza
 * accenti, apostrofi e trattini diventano spazi («mezz'ora» → «mezz ora»,
 * «dix-sept» → «dix sept»), punteggiatura via, «6:30»/«6.30»/«7h30» tenuti
 * come ore. Così le regole non devono conoscere ogni grafia della trascrizione.
 */
object LocalText {
    private val accents = mapOf(
        'à' to 'a', 'á' to 'a', 'â' to 'a', 'ä' to 'a', 'è' to 'e', 'é' to 'e', 'ê' to 'e', 'ë' to 'e',
        'ì' to 'i', 'í' to 'i', 'î' to 'i', 'ï' to 'i', 'ò' to 'o', 'ó' to 'o', 'ô' to 'o', 'ö' to 'o',
        'ù' to 'u', 'ú' to 'u', 'û' to 'u', 'ü' to 'u', 'ç' to 'c', 'œ' to 'o', 'ÿ' to 'y',
    )

    fun normalize(raw: String): String {
        val sb = StringBuilder(raw.length)
        for (c0 in raw.lowercase()) {
            val c = accents[c0] ?: c0
            when {
                c.isLetterOrDigit() -> sb.append(c)
                c == ':' || c == '.' || c == ',' -> sb.append(c) // ore («6:30») e decimali; ripuliti sotto
                c == '%' -> sb.append(" % ")
                else -> sb.append(' ') // apostrofi, trattini, punteggiatura
            }
        }
        // «:»/«.»/«,» restano solo fra due cifre («6:30», «1,5»); altrove sono punteggiatura.
        val s = sb.toString()
        val out = StringBuilder(s.length)
        for (i in s.indices) {
            val c = s[i]
            if (c == ':' || c == '.' || c == ',') {
                val digitBefore = i > 0 && s[i - 1].isDigit()
                val digitAfter = i + 1 < s.length && s[i + 1].isDigit()
                out.append(if (digitBefore && digitAfter) (if (c == ',') '.' else c) else ' ')
            } else out.append(c)
        }
        return out.toString().split(' ').filter { it.isNotEmpty() }.joinToString(" ")
    }

    fun words(normalized: String): List<String> = normalized.split(' ').filter { it.isNotEmpty() }
}

/**
 * Numeri detti a parole, in italiano (più francese e inglese di base), come li
 * scrive lo STT: «tre», «venti», «ventitre», «trentacinque», «vingt cinq»,
 * «twenty five», oppure cifre («3», «45»). Tutto in testo già normalizzato.
 */
object NumberWords {
    private val units = mapOf(
        // italiano
        "zero" to 0, "un" to 1, "uno" to 1, "una" to 1, "due" to 2, "tre" to 3, "quattro" to 4, "cinque" to 5,
        "sei" to 6, "sette" to 7, "otto" to 8, "nove" to 9, "dieci" to 10, "undici" to 11, "dodici" to 12,
        "tredici" to 13, "quattordici" to 14, "quindici" to 15, "sedici" to 16, "diciassette" to 17,
        "diciotto" to 18, "diciannove" to 19,
        // francese
        "une" to 1, "deux" to 2, "trois" to 3, "quatre" to 4, "cinq" to 5, "six" to 6, "sept" to 7,
        "huit" to 8, "neuf" to 9, "dix" to 10, "onze" to 11, "douze" to 12, "treize" to 13, "quatorze" to 14,
        "quinze" to 15, "seize" to 16,
        // inglese
        "one" to 1, "two" to 2, "three" to 3, "four" to 4, "five" to 5, "six" to 6, "seven" to 7,
        "eight" to 8, "nine" to 9, "ten" to 10, "eleven" to 11, "twelve" to 12, "thirteen" to 13,
        "fourteen" to 14, "fifteen" to 15, "sixteen" to 16, "seventeen" to 17, "eighteen" to 18, "nineteen" to 19,
    )

    private val tens = mapOf(
        "venti" to 20, "trenta" to 30, "quaranta" to 40, "cinquanta" to 50, "sessanta" to 60,
        "settanta" to 70, "ottanta" to 80, "novanta" to 90,
        "vingt" to 20, "trente" to 30, "quarante" to 40, "cinquante" to 50, "soixante" to 60,
        "twenty" to 20, "thirty" to 30, "forty" to 40, "fifty" to 50, "sixty" to 60,
    )

    /** Le decine italiane perdono la vocale davanti a «uno»/«otto»: «ventuno», «trentotto». */
    private val tensElided = mapOf(
        "vent" to 20, "trent" to 30, "quarant" to 40, "cinquant" to 50, "sessant" to 60,
        "settant" to 70, "ottant" to 80, "novant" to 90,
    )

    private val itUnitsForCompound = mapOf(
        "uno" to 1, "due" to 2, "tre" to 3, "quattro" to 4, "cinque" to 5, "sei" to 6, "sette" to 7, "otto" to 8, "nove" to 9,
    )

    /** Un solo token → numero, compresi i composti italiani («ventitre», «trentacinque», «cento»). */
    fun word(token: String): Int? {
        token.toIntOrNull()?.let { return it }
        units[token]?.let { return it }
        tens[token]?.let { return it }
        if (token == "cento" || token == "cent" || token == "hundred") return 100
        for ((prefix, value) in tens + tensElided) {
            if (token.length > prefix.length && token.startsWith(prefix)) {
                val rest = token.substring(prefix.length)
                itUnitsForCompound[rest]?.let { return value + it }
            }
        }
        return null
    }

    /**
     * Legge un numero a partire da [i]: «venti cinque» e «vingt et un» sommano
     * decina + unità. Ritorna (valore, token consumati) o null.
     */
    fun read(words: List<String>, i: Int): Pair<Int, Int>? {
        val first = words.getOrNull(i)?.let(::word) ?: return null
        var value = first
        var used = 1
        if (first % 10 == 0 && first in 20..90) {
            var j = i + 1
            // «vingt et un»; in italiano niente «e»: «alle venti e cinque» sono le 20:05, non le 25.
            if (words.getOrNull(j) == "et") j++
            val unit = words.getOrNull(j)?.let(::word)
            if (unit != null && unit in 1..9) {
                // «venti e un quarto»: «e un» qui è l'inizio di una frazione, non 21.
                val afterUnit = words.getOrNull(j + 1)
                if (!(unit == 1 && afterUnit in setOf("quarto", "quart", "quarter", "mezzo", "mezza"))) {
                    value += unit
                    used = j - i + 1
                }
            }
        }
        return value to used
    }

    /** Decimale con la virgola già trasformata in punto dalla normalizzazione («1.5»). */
    fun decimal(token: String): Double? = if (token.contains('.')) token.toDoubleOrNull() else null
}
