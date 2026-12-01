// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.device

/**
 * Data/ora ISO-8601 come la scrive il modello, scomposta in campi. La
 * conversione in istante (fusi, ora legale) la fa la piattaforma (java.time su
 * Android): qui non c'è un database dei fusi e non serve.
 *
 * Accetta: `2026-10-07`, `2026-10-07T15:00`, `2026-10-07 15:00:30`,
 * `2026-10-07T15:00:00.000+02:00`, `…Z`, `…+0200`, `…[Europe/Paris]`.
 */
data class IsoDateTime(
    val year: Int,
    val month: Int,
    val day: Int,
    val hour: Int = 0,
    val minute: Int = 0,
    val second: Int = 0,
    /** Solo la data: un evento «tutto il giorno» o l'inizio della giornata. */
    val dateOnly: Boolean = false,
    /** Scostamento esplicito da UTC in minuti (Z = 0), se c'era. */
    val offsetMinutes: Int? = null,
    /** Fuso tra parentesi quadre, se c'era (`[Europe/Rome]`). */
    val zone: String? = null,
) {
    /** Il fuso da usare se il testo non ne porta uno (SPEC: Europe/Paris). */
    fun zoneOr(default: String = DEFAULT_ZONE): String = zone ?: default

    companion object {
        const val DEFAULT_ZONE = "Europe/Paris"

        private val RX = Regex(
            "^(\\d{4})-(\\d{2})-(\\d{2})" +
                "(?:[T ](\\d{2}):(\\d{2})(?::(\\d{2})(?:[.,]\\d{1,9})?)?)?" +
                "\\s*(Z|[+-]\\d{2}(?::?\\d{2})?)?" +
                "(?:\\[([A-Za-z0-9_+\\-/]+)])?$",
        )

        fun parse(text: String?): IsoDateTime? {
            val t = text?.trim()?.takeIf { it.isNotEmpty() } ?: return null
            val m = RX.matchEntire(t) ?: return null
            val g = m.groupValues
            val y = g[1].toInt(); val mo = g[2].toInt(); val d = g[3].toInt()
            if (mo !in 1..12 || d !in 1..daysIn(y, mo)) return null
            val hasTime = g[4].isNotEmpty()
            val h = if (hasTime) g[4].toInt() else 0
            val mi = if (hasTime) g[5].toInt() else 0
            val s = g[6].toIntOrNull() ?: 0
            if (h !in 0..23 || mi !in 0..59 || s !in 0..59) return null
            val offset = g[7].takeIf { it.isNotEmpty() }?.let { parseOffset(it) ?: return null }
            return IsoDateTime(y, mo, d, h, mi, s, !hasTime, offset, g[8].takeIf { it.isNotEmpty() })
        }

        private fun parseOffset(o: String): Int? {
            if (o == "Z") return 0
            val sign = if (o[0] == '-') -1 else 1
            val digits = o.substring(1).replace(":", "")
            val hh = digits.take(2).toIntOrNull() ?: return null
            val mm = if (digits.length > 2) digits.substring(2).toIntOrNull() ?: return null else 0
            if (hh > 18 || mm > 59) return null
            return sign * (hh * 60 + mm)
        }

        private fun daysIn(year: Int, month: Int): Int = when (month) {
            2 -> if ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0) 29 else 28
            4, 6, 9, 11 -> 30
            else -> 31
        }
    }
}
