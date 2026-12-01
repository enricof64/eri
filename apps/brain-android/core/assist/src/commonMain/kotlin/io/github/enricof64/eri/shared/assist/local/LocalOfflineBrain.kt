// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.local

import io.github.enricof64.eri.shared.assist.voice.offline.OfflineBrain
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineReplySink
import io.github.enricof64.eri.shared.assist.voice.offline.OfflineTurn
import io.github.enricof64.eri.shared.assist.voice.offline.RouteReason
import io.github.enricof64.eri.shared.device.ConfirmationPrompt
import io.github.enricof64.eri.shared.device.DeviceAgent
import io.github.enricof64.eri.shared.device.DeviceTool
import io.github.enricof64.eri.shared.device.DeviceToolResult
import io.github.enricof64.eri.shared.device.Prepared
import io.github.enricof64.eri.shared.model.Risk
import kotlinx.serialization.json.JsonObject

/**
 * Il punto d'incontro P4a ↔ P4b: quando il turno gira sul telefono
 * (`LocalAssistTransport` di P4b: STT e TTS locali), a rispondere sono i
 * livelli 0-1 di P4a (regole, modello LiteRT-LM, coda offline).
 *
 * Le azioni NON passano dal Device Agent direttamente: vanno con
 * [OfflineReplySink.deviceAction] alla sessione, che le esegue col Device
 * Agent di sempre e con la stessa scheda di conferma del percorso server.
 * Per questo qui sotto il Device Agent «finto» approva sempre: la conferma
 * vera (SMS, chiamate) la chiede la sessione.
 */
class LocalOfflineBrain(
    private val agent: () -> DeviceAgent?,
    private val model: LocalModel?,
    private val queue: OfflineQueue? = null,
    private val profileId: () -> String? = { null },
    private val now: () -> String? = { null },
    private val log: (String) -> Unit = {},
    private val routeLog: (String) -> Unit = {},
    /** Strumenti solo-telefono in sola lettura (meteo, ora, batteria/rete, sveglia): eseguiti qui, senza scheda. */
    private val info: () -> DeviceAgent? = { null },
) : OfflineBrain {

    override suspend fun reply(turn: OfflineTurn, sink: OfflineReplySink) {
        val proxy = agent()?.let { real -> DeviceAgent(real.tools.map { SinkTool(it, sink) }, confirmThreshold = Risk.HIGH) }
        val lf = LocalFirst(
            assistant = LocalAssistant(proxy, model, localTime = { turn.context?.localTime ?: now() }, info = info()),
            // Sul telefono per scelta (privata) o per forza (rete): in entrambi i casi il cloud non si chiama.
            online = { false },
            queue = queue,
            profileId = profileId,
            now = now,
            log = log,
            offlineCause = { causeOf(turn.reason) },
            routeLog = { routeLog("$it percorso_voce=telefono(${turn.reason.name.lowercase()})") },
        )
        val out = lf.run(turn.text, TurnOrigin.VOICE_LOCAL_STT, ConfirmationPrompt { true })
        val reply = (out as? LocalOutcome.Handled)?.reply
        if (reply == null) {
            sink.engine("locale:coda")
            sink.delta(Phrases.deferred(turn.lang.code))
            return
        }
        sink.engine(
            when {
                reply.tier == Tier.RULES -> ENGINE_RULES
                reply.modelMs != null -> ENGINE_MODEL
                else -> ENGINE_PHONE
            },
        )
        sink.delta(reply.text)
    }

    /** Uno strumento che non esegue niente da sé: chiede alla sessione (conferme e permessi compresi). */
    private class SinkTool(private val real: DeviceTool, private val sink: OfflineReplySink) : DeviceTool {
        override val name = real.name
        override val description = real.description
        override val parameters = real.parameters
        override val risk = real.risk
        override suspend fun prepare(args: JsonObject): Prepared = Prepared.Ready(args)
        override suspend fun execute(args: JsonObject): DeviceToolResult {
            val o = sink.deviceAction(real.name, args, real.risk, null)
            return DeviceToolResult(o.ok, o.result, o.error)
        }
    }

    companion object {
        /**
         * Il motivo per cui la VOCE è sul telefono, nel lessico del router
         * (la privata passa come «senza server»: il cloud non si chiama per scelta).
         */
        fun causeOf(r: RouteReason): OfflineCause = when (r) {
            RouteReason.PRIVATE_MODE -> OfflineCause.PRIVATE
            RouteReason.NO_NETWORK, RouteReason.ONLINE -> OfflineCause.OFFLINE
            RouteReason.CONNECT_FAILED, RouteReason.SLOW_NETWORK, RouteReason.TURN_TIMEOUT, RouteReason.CONNECTION_LOST ->
                OfflineCause.SERVER_NOT_RESPONDING
        }

        const val ENGINE_RULES = "locale:regole"
        const val ENGINE_MODEL = "locale:modello"
        const val ENGINE_PHONE = "locale:telefono"
    }
}
