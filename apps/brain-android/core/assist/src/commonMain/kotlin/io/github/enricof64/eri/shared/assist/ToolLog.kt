// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist

import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.ToolTiming
import kotlin.math.roundToLong

/**
 * Log degli strumenti sul telefono (logcat, tag [TAG]): una riga per ogni
 * strumento usato in un turno, con la fonte interrogata e il numero di
 * risultati, così quando ERI risponde male si vede subito se ha cercato nel
 * posto giusto e se ha trovato qualcosa.
 *
 *     tool=ask_brain source=mem0+rag results=7 ms=412 ok=true via=testo
 *     tool=set_timer source=device:set_timer results=null ms=35 ok=true
 *     tool=open_app source=local:L0 results=null ms=120 ok=false err=not_found
 *
 * Il codice comune non conosce `android.util.Log`: l'app imposta [sink] all'avvio.
 */
object ToolLog {
    const val TAG = "BrainTools"

    /** Dove vanno le righe; di default da nessuna parte (test, altre piattaforme). */
    var sink: (String) -> Unit = {}

    fun line(t: ToolTiming): String = buildString {
        append("tool=").append(t.label)
        append(" source=").append(t.source ?: "?")
        append(" results=").append(t.results?.toString() ?: "null")
        append(" ms=").append(t.ms?.roundToLong()?.toString() ?: "null")
        append(" ok=").append(t.ok?.toString() ?: "?")
        t.err?.let { append(" err=").append(shortErr(it)) }
        if (t.prefetch == true) append(" prefetch=true")
    }

    /**
     * Gli strumenti di un turno del server. I tempi REST si accumulano sul
     * turno (la risposta dopo l'`action_result` contiene anche quelli di
     * prima), quindi conta l'ULTIMA lista non vuota.
     */
    fun toolsOf(timings: List<Timings>): List<ToolTiming> =
        timings.lastOrNull { it.tools.isNotEmpty() }?.tools.orEmpty()

    /**
     * Logga gli strumenti eseguiti dal server. Le voci `device` sono già
     * state loggate dal telefono quando le ha eseguite ([device]): niente doppioni.
     */
    fun server(timings: Timings?, via: String) {
        timings?.tools?.filter { it.device != true }?.forEach { emit("${line(it)} via=$via") }
    }

    /** Uno strumento eseguito sul telefono: chiesto dal server (`device:<nome>`) o dal routing locale (`local:L0|L1`). */
    fun device(name: String, source: String, ok: Boolean, ms: Long, error: String?) {
        emit(line(ToolTiming(name, ms.toDouble(), ok, tool = name, source = source, err = if (ok) null else error ?: "errore")))
    }

    private fun emit(s: String) {
        try {
            sink(s)
        } catch (_: Throwable) {
            // il log non deve mai far cadere un turno
        }
    }

    /** Codice d'errore breve: `permission_required[…]: frase` → `permission_required[…]`. */
    fun shortErr(e: String): String =
        e.substringBefore(": ").trim().replace(Regex("\\s+"), "_").take(60)
}
