// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.calls

/** Direzione della chiamata, come la scrive il registratore nel nome del file. */
enum class CallDirection(val wire: String) {
    IN("in"), OUT("out");

    companion object {
        fun parse(s: String?): CallDirection? = entries.firstOrNull { it.wire.equals(s, ignoreCase = true) }
    }
}

/** Una registrazione riconosciuta dal suo nome. */
data class RecordingFile(
    val fileName: String,
    /** ISO-8601 con offset, es. `2026-09-12T19:53:16.892+02:00`. */
    val timestamp: String,
    /** Istante in millisecondi UTC (calcolato senza java.time: commonMain). */
    val epochMillis: Long,
    val direction: CallDirection,
    /** Numero così com'è nel nome (`+33639980001`); `null` se nascosto/illeggibile. */
    val number: String?,
    val mime: String,
)

/**
 * I nomi dei file di ShizuCallRecorder (registratore esterno, GPL-3: qui si
 * legge SOLO il formato del nome, nessun codice preso da lì):
 *
 *     20260912_195316.892+0200_out_+33639980001.ogg
 *     AAAAMMGG_HHMMSS.mmm+ZZZZ_{in|out}_<numero>.{ogg|m4a}
 *
 * Data, ora, fuso, direzione e numero stanno tutti nel nome: nessun incrocio
 * con il registro chiamate. Un nome diverso → `null` (il file si ignora).
 */
object RecordingName {
    private val RX = Regex(
        """^(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})(?:\.(\d{1,3}))?([+-])(\d{2})(\d{2})_(in|out)_(.*)\.(ogg|oga|opus|m4a|mp4|aac|mp3|amr|wav)$""",
        RegexOption.IGNORE_CASE,
    )

    fun parse(fileName: String?): RecordingFile? {
        val name = fileName?.trim()?.substringAfterLast('/') ?: return null
        val m = RX.matchEntire(name) ?: return null
        val g = m.groupValues
        val y = g[1].toInt(); val mo = g[2].toInt(); val d = g[3].toInt()
        val h = g[4].toInt(); val mi = g[5].toInt(); val s = g[6].toInt()
        if (mo !in 1..12 || d !in 1..31 || h > 23 || mi > 59 || s > 60) return null
        val msText = g[7]
        val ms = if (msText.isEmpty()) 0 else msText.padEnd(3, '0').toInt()
        val sign = if (g[8] == "-") -1 else 1
        val offH = g[9].toInt(); val offM = g[10].toInt()
        if (offH > 14 || offM > 59) return null
        val offsetMin = sign * (offH * 60 + offM)
        val localMillis = ((daysFromCivil(y, mo, d) * 24 + h) * 60 + mi) * 60_000L + s * 1000L + ms
        val epoch = localMillis - offsetMin * 60_000L
        val iso = buildString {
            append(g[1]).append('-').append(g[2]).append('-').append(g[3]).append('T')
            append(g[4]).append(':').append(g[5]).append(':').append(g[6])
            if (msText.isNotEmpty()) append('.').append(msText.padEnd(3, '0'))
            append(g[8]).append(g[9]).append(':').append(g[10])
        }
        val raw = g[12].trim()
        val number = raw.takeIf { PhoneNumbers.digits(it).length >= 3 }
        val ext = g[13].lowercase()
        val mime = when (ext) {
            "ogg", "oga", "opus" -> "audio/ogg"
            "m4a", "mp4", "aac" -> "audio/mp4"
            "mp3" -> "audio/mpeg"
            "amr" -> "audio/amr"
            else -> "audio/wav"
        }
        return RecordingFile(name, iso, epoch, CallDirection.parse(g[11])!!, number, mime)
    }

    /** Giorni dal 1970-01-01 per una data del calendario gregoriano (algoritmo di H. Hinnant). */
    internal fun daysFromCivil(year: Int, month: Int, day: Int): Long {
        val y = (if (month <= 2) year - 1 else year).toLong()
        val era = (if (y >= 0) y else y - 399) / 400
        val yoe = y - era * 400
        val mp = (month + 9) % 12
        val doy = (153 * mp + 2) / 5 + day - 1
        val doe = yoe * 365 + yoe / 4 - yoe / 100 + doy
        return era * 146097 + doe - 719468
    }
}
