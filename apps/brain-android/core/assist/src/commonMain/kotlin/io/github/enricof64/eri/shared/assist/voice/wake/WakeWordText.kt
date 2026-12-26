// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.assist.voice.wake

/**
 * Brings an assistant name to what the English KWS model can be asked to hear: upper-case words of A-Z.
 * Accents are folded to their base letter (the model is English; a flat «e» is the best approximation),
 * hyphens become spaces, apostrophes are dropped. Anything else makes the name unusable as a wake word.
 */
object WakeWordText {
    sealed interface Result {
        data class Ok(val text: String) : Result
        data class Bad(val reason: WakeWordReject) : Result
    }

    private val FOLD: Map<Char, Char> = buildMap {
        fun add(base: Char, chars: String) = chars.forEach { put(it, base) }
        add('A', "ÀÁÂÃÄÅĀĂĄ"); add('C', "ÇĆČ"); add('D', "ĎĐ"); add('E', "ÈÉÊËĒĖĘĚ"); add('G', "Ğ")
        add('I', "ÌÍÎÏĪİ"); add('L', "ŁĹĽ"); add('N', "ÑŃŇ"); add('O', "ÒÓÔÕÖØŌŐ"); add('R', "ŘŔ")
        add('S', "ŚŠŞ"); add('T', "ŤŢ"); add('U', "ÙÚÛÜŪŮŰ"); add('Y', "ÝŸ"); add('Z', "ŹŻŽ")
    }

    fun normalise(raw: String): Result {
        val sb = StringBuilder()
        for (c0 in raw.trim().uppercase()) {
            val c = FOLD[c0] ?: c0
            when {
                c in 'A'..'Z' -> sb.append(c)
                c == ' ' || c == '-' || c == ' ' -> if (sb.isNotEmpty() && sb.last() != ' ') sb.append(' ')
                c == '\'' || c == '’' -> Unit
                c in '0'..'9' -> return Result.Bad(WakeWordReject.DIGITS)
                else -> return Result.Bad(WakeWordReject.UNSUPPORTED_CHARS)
            }
        }
        val text = sb.toString().trim()
        return if (text.isEmpty()) Result.Bad(WakeWordReject.EMPTY) else Result.Ok(text)
    }
}
