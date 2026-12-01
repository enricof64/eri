// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.calls

/**
 * Numeri di telefono per la scheda chiamante e l'importatore (P7).
 *
 * Due operazioni, volutamente semplici (niente libphonenumber: 10 MB per
 * riconoscere i numeri di una rubrica italo-francese):
 * - [toE164]: forma canonica `+<prefisso><numero>` per mostrarla e mandarla al server;
 * - [matchKey]: le ULTIME 9 CIFRE, la chiave con cui si confrontano due numeri.
 *   È la stessa regola di wa-analisi (`corpus.py`, `chiave()`): «06 39 98 00 01»,
 *   «+33 6 39 98 00 01» e «0033639980001» danno tutti `639980001`, senza dover
 *   indovinare il prefisso del paese di ciascun contatto.
 */
object PhoneNumbers {
    /** Prefisso usato per i numeri nazionali senza prefisso (`0X XX XX XX XX` → Francia). */
    const val DEFAULT_CC = "33"

    fun digits(raw: String?): String = raw.orEmpty().filter { it in '0'..'9' }

    /**
     * `null` se non è un numero riconoscibile (vuoto, nascosto, troppo corto).
     * Regole: `+` iniziale tenuto; `00…` → `+…`; nazionale a 10 cifre che
     * comincia con 0 → `+[defaultCc]…`; 11+ cifre senza `+` → `+cifre`.
     */
    fun toE164(raw: String?, defaultCc: String = DEFAULT_CC): String? {
        val t = raw?.trim().orEmpty()
        if (t.isEmpty()) return null
        val d = digits(t)
        if (d.isEmpty()) return null
        return when {
            t.startsWith("+") -> if (d.length in 8..15) "+$d" else null
            d.startsWith("00") && d.length >= 10 -> "+" + d.drop(2)
            d.length == 10 && d.startsWith("0") -> "+" + defaultCc + d.drop(1)
            d.length in 11..15 -> "+$d"
            else -> null
        }
    }

    /** Ultime 9 cifre; `null` sotto le 9 cifre (numeri brevi, servizi, nascosti). */
    fun matchKey(raw: String?): String? {
        val d = digits(raw)
        return if (d.length >= 9) d.takeLast(9) else null
    }

    /** Lo stesso numero? (per chiave, quindi a prova di prefisso e spazi). */
    fun same(a: String?, b: String?): Boolean {
        val ka = matchKey(a) ?: return false
        return ka == matchKey(b)
    }
}
