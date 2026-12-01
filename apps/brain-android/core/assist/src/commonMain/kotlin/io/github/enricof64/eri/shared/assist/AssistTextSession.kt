// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist

import io.github.enricof64.eri.shared.assist.vision.ImageAttachment
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.model.ActionResultRequest
import io.github.enricof64.eri.shared.model.AssistContext
import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.AssistResponse
import io.github.enricof64.eri.shared.model.DeviceAction
import io.github.enricof64.eri.shared.model.ServerConfirm
import io.github.enricof64.eri.shared.model.Timings
import io.github.enricof64.eri.shared.model.ToolTiming
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.share.FileUpload
import kotlin.time.TimeSource

/** Un'azione del telefono eseguita (o rifiutata) durante un turno. */
data class ExecutedAction(val action: DeviceAction, val ok: Boolean, val detail: String?)

/** Esito di un turno testuale, con i tempi del server e quello visto dal telefono. */
data class AssistTurn(
    val text: String,
    val sessionId: String?,
    val serverTimings: List<Timings>,
    val actions: List<ExecutedAction>,
    /** Tempo dal tap su «invia» alla risposta, misurato sul telefono. */
    val clientMs: Long,
    /** Uno strumento del server aspetta un «sì» (Condividi con ERI, posta): scheda Sì/No. */
    val confirm: ServerConfirm? = null,
) {
    /** Strumenti usati nel turno (fonte, risultati, ms): vedi [ToolLog.toolsOf]. */
    val tools: List<ToolTiming> get() = ToolLog.toolsOf(serverTimings)
}

/**
 * Conversazione testuale col percorso REST di `/v1/assist` (P0).
 *
 * Logica indipendente dalla piattaforma: tiene il `session_id`, esegue le
 * `device_action` col [DeviceAgent] e rimanda i risultati finché il server
 * smette di chiederne (al massimo [maxActionRounds] giri, come il loop agentico
 * del server — SPEC §1.4).
 */
class AssistTextSession(
    private val api: BrainApi,
    private val agent: DeviceAgent? = null,
    private val prompt: ConfirmationPrompt? = null,
    private val model: String? = null,
    private val maxActionRounds: Int = 5,
) {
    var sessionId: String? = null
        private set

    /**
     * [image] (P3): se c'è, il turno parte in multipart con l'immagine.
     * [files] (Condividi con ERI): file qualunque, in multipart `file`.
     */
    suspend fun send(
        text: String,
        context: AssistContext? = null,
        model: String? = this.model,
        image: ImageAttachment? = null,
        files: List<FileUpload> = emptyList(),
    ): AssistTurn {
        val mark = TimeSource.Monotonic.markNow()
        val request = AssistRequest(
            sessionId = sessionId,
            text = text,
            context = context,
            deviceTools = agent?.specs()?.takeIf { it.isNotEmpty() },
            model = model,
        )
        var resp: AssistResponse = when {
            files.isNotEmpty() -> api.assistWithFiles(request, files)
            image != null -> api.assistWithImage(request, image)
            else -> api.assist(request)
        }
        resp.sessionId?.let { sessionId = it }
        val timings = mutableListOf<Timings>()
        resp.timings?.let(timings::add)
        val executed = mutableListOf<ExecutedAction>()
        var rounds = 0
        while (resp.deviceActions.isNotEmpty() && rounds < maxActionRounds) {
            rounds++
            var last: AssistResponse? = null
            for (action in resp.deviceActions) {
                val r = agent?.execute(action, prompt)
                val ok = r?.ok ?: false
                val err = if (r == null) "nessun device agent" else r.error
                executed += ExecutedAction(action, ok, err ?: r?.result?.toString())
                val sid = sessionId ?: break
                last = api.assistActionResult(ActionResultRequest(sid, action.id, ok, r?.result, err))
                last.sessionId?.let { sessionId = it }
                last.timings?.let(timings::add)
            }
            resp = last ?: break
        }
        // Una riga in logcat per ogni strumento del server (quelli del telefono
        // li ha già loggati il DeviceAgent mentre li eseguiva).
        timings.lastOrNull { it.tools.isNotEmpty() }?.let { ToolLog.server(it, "testo") }
        return AssistTurn(resp.text, sessionId, timings, executed, mark.elapsedNow().inWholeMilliseconds, resp.confirm)
    }

    fun reset() {
        sessionId = null
    }

    /**
     * P9: chiude la conversazione anche sul server, così la memoria di fine
     * conversazione parte subito. Best effort: se fallisce, ci pensa il
     * server dopo 20 minuti di inattività.
     */
    suspend fun end() {
        val sid = sessionId ?: return
        sessionId = null
        try {
            api.assistEnd(sid)
        } catch (e: Exception) {
            if (e is kotlinx.coroutines.CancellationException) throw e
        }
    }
}
