// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.calls

/** Una chiamata del registro di sistema, ridotta a ciò che serve. */
data class LoggedCall(val endMillis: Long, val durationS: Long, val answered: Boolean)

data class RecorderWarning(val missedCalls: Int, val sinceMillis: Long?)

/**
 * «Il registratore sembra spento»: ShizuCallRecorder smette di registrare in
 * silenzio (Shizuku non riattivato dopo un riavvio, aggiornamento di Android).
 * Si avvisa se dopo l'ultima registrazione ci sono almeno [threshold] chiamate
 * risposte (≥ [minDurationS] s) concluse nella finestra e da più di [graceMillis]
 * (il file può arrivare con qualche secondo di ritardo).
 */
object RecorderWatch {
    fun check(
        newestRecordingMillis: Long?,
        calls: List<LoggedCall>,
        nowMillis: Long,
        windowMillis: Long = 48 * 3_600_000L,
        graceMillis: Long = 10 * 60_000L,
        threshold: Int = 2,
        minDurationS: Long = 10,
    ): RecorderWarning? {
        val after = (newestRecordingMillis ?: Long.MIN_VALUE / 2) + graceMillis
        val missed = calls.filter {
            it.answered && it.durationS >= minDurationS &&
                it.endMillis > after &&
                it.endMillis >= nowMillis - windowMillis &&
                it.endMillis <= nowMillis - graceMillis
        }
        return if (missed.size >= threshold) RecorderWarning(missed.size, newestRecordingMillis) else null
    }
}
