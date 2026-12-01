// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.assist.voice.offline

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsProtocol
import io.github.enricof64.eri.shared.net.AssistFrame
import io.github.enricof64.eri.shared.net.AssistTransport
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.receiveAsFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Il `connect` della sessione voce con la regola online/offline di SPEC §4.C.
 *
 * - privata, niente rete, rete scarsa di recente → [LocalAssistTransport] subito;
 * - altrimenti si apre il WebSocket con un tetto di [NetworkThresholds.connectTimeoutMs]:
 *   se fallisce si passa al telefono (e lo si ricorda per un po' in [NetworkHealth]);
 * - se si apre, il trasporto restituito è un [FailoverTransport]: se a metà
 *   conversazione il server tace o cade, il turno in corso si RIFÀ sul telefono
 *   con l'audio già registrato, senza che la sessione se ne accorga.
 *
 * [decision] dice alla UI dove si è (pillola: «offline», «privata»).
 */
class HybridAssistConnector(
    private val scope: CoroutineScope,
    private val preference: () -> VoicePreference,
    private val networkAvailable: () -> Boolean,
    val health: NetworkHealth,
    private val server: suspend (ClientMessage.Hello) -> AssistTransport,
    /** Crea il trasporto locale; `emitReady=false` quando sostituisce un server già connesso. */
    private val local: (decision: RouteDecision, hello: ClientMessage.Hello, emitReady: Boolean) -> AssistTransport,
    private val clock: () -> Long = LocalAssistTransport.monotonic(),
    private val log: (String) -> Unit = {},
    /** Una riga per ogni scelta server/telefono della voce (Android: tag `BrainRouter`). */
    private val routeLog: (String) -> Unit = {},
) {
    private val _decision = MutableStateFlow(RouteDecision(VoiceRoute.SERVER, RouteReason.ONLINE))
    val decision: StateFlow<RouteDecision> = _decision.asStateFlow()

    suspend fun connect(hello: ClientMessage.Hello): AssistTransport {
        val d = VoiceModePolicy.decide(preference(), networkAvailable(), health, clock())
        if (d.local) return goLocal(d, hello, emitReady = true)
        val t0 = clock()
        val srv = try {
            withTimeoutOrNull(health.thresholds.connectTimeoutMs) { server(hello) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            log("server non raggiungibile: ${e.message}")
            null
        }
        if (srv == null) {
            health.onConnectFailed(clock())
            return goLocal(RouteDecision(VoiceRoute.LOCAL, RouteReason.CONNECT_FAILED), hello, emitReady = true)
        }
        val ms = clock() - t0
        health.onConnected(ms, clock())
        routeLog("percorso_voce=server server_raggiungibile=sì connessione_ms=$ms")
        _decision.value = d
        return FailoverTransport(scope, srv, health, clock, log) { reason ->
            goLocal(RouteDecision(VoiceRoute.LOCAL, reason), hello, emitReady = false)
        }
    }

    /**
     * The SERVER only, for a session getting a dropped connection back
     * ([io.github.enricof64.eri.shared.assist.voice.VoiceConfig.reconnectWindowMs]): a
     * failure throws and is NOT remembered in [health], so a restart of
     * brain-assist (15-20 s) does not keep the voice on the phone for the next
     * minute; the session itself falls back to [connect] when it stops waiting.
     * Private mode has no server to wait for: the phone right away.
     */
    suspend fun connectServer(hello: ClientMessage.Hello): AssistTransport {
        if (preference() == VoicePreference.PRIVATE) {
            return goLocal(RouteDecision(VoiceRoute.LOCAL, RouteReason.PRIVATE_MODE), hello, emitReady = true)
        }
        if (!networkAvailable()) throw ServerUnavailable("no network")
        val t0 = clock()
        val srv = try {
            withTimeoutOrNull(health.thresholds.connectTimeoutMs) { server(hello) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            throw ServerUnavailable(e.message ?: e::class.simpleName ?: "error")
        } ?: throw ServerUnavailable("timeout")
        val ms = clock() - t0
        health.onConnected(ms, clock())
        routeLog("percorso_voce=server server_raggiungibile=sì connessione_ms=$ms riconnessione=sì")
        _decision.value = RouteDecision(VoiceRoute.SERVER, RouteReason.ONLINE)
        return FailoverTransport(scope, srv, health, clock, log) { reason ->
            goLocal(RouteDecision(VoiceRoute.LOCAL, reason), hello, emitReady = false)
        }
    }

    /** The server did not answer a [connectServer]. */
    class ServerUnavailable(message: String) : Exception(message)

    private fun goLocal(d: RouteDecision, hello: ClientMessage.Hello, emitReady: Boolean): AssistTransport {
        log("voce sul telefono: ${d.reason}")
        routeLog("percorso_voce=telefono server_raggiungibile=${if (d.reason == RouteReason.PRIVATE_MODE) "non_interpellato" else "no"} motivo=${d.reason.name.lowercase()}")
        _decision.value = d
        return local(d, hello, emitReady)
    }
}

/**
 * Un trasporto verso il server che sa ripiegare sul telefono a metà sessione.
 * Tiene da parte il turno in corso (inizio, audio, screenshot, fine) finché il
 * server non risponde; se il primo messaggio del server per quel turno non
 * arriva entro [NetworkThresholds.firstReplyTimeoutMs], o il WebSocket cade
 * col turno aperto, manda `cancel` al server (se può), passa al trasporto
 * locale e gli rigioca il turno. Da lì in poi la sessione resta sul telefono.
 */
class FailoverTransport(
    private val scope: CoroutineScope,
    private val primary: AssistTransport,
    private val health: NetworkHealth,
    private val clock: () -> Long,
    private val log: (String) -> Unit,
    private val fallback: (RouteReason) -> AssistTransport,
) : AssistTransport {
    private val out = Channel<AssistFrame>(Channel.UNLIMITED)
    override val incoming: Flow<AssistFrame> = out.receiveAsFlow()

    private val lock = Mutex()
    private var active: AssistTransport = primary
    private var failedOver = false
    private var closed = false

    private var lastContext: ClientMessage.Context? = null
    /** Il turno aperto (dall'inizio al `done`) e ciò che serve per rigiocarlo. */
    private var turnId: String? = null
    private val replay = mutableListOf<Any>() // ClientMessage o ByteArray (audio)
    /** Il turno che aspetta ancora il PRIMO messaggio del server. */
    private var awaiting: String? = null
    private var watchdog: Job? = null

    /** true dopo il passaggio al telefono (per i test e per i log). */
    val isLocal: Boolean get() = failedOver

    init {
        scope.launch { pumpPrimary() }
    }

    private suspend fun pumpPrimary() {
        try {
            primary.incoming.collect { f ->
                val forward = lock.withLock {
                    if (failedOver) return@withLock false
                    if (f is AssistFrame.Message) onServerMessage(f.message)
                    true
                }
                if (forward) out.send(f)
            }
            onPrimaryClosed(null)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            onPrimaryClosed(e)
        }
    }

    private fun onServerMessage(m: ServerMessage) {
        val id = turnOf(m)
        if (id != null && id == awaiting) {
            awaiting = null
            watchdog?.cancel()
            health.onServerReply()
        }
        if (m is ServerMessage.Done && m.turnId == turnId) {
            turnId = null
            replay.clear()
        }
        // SPEC §217: the server is restarting. Its close that follows is not the server
        // failing a turn: nothing is replayed on the phone (the session offers «Riprova»
        // and reconnects), and the network is not marked bad for the next opening.
        if (m is ServerMessage.Error && WsProtocol.isRestart(m.code) &&
            (m.turnId.isNullOrBlank() || m.turnId == turnId)
        ) {
            turnId = null
            awaiting = null
            watchdog?.cancel()
            replay.clear()
        }
    }

    private suspend fun onPrimaryClosed(e: Exception?) {
        val (go, hadTurn) = lock.withLock {
            if (failedOver || closed) return
            true to (turnId != null)
        }
        if (!go) return
        if (!hadTurn) {
            // A riposo (schermo spento, timeout d'inattività del server, rete cambiata):
            // nessuna prova che il server non risponda. Si chiude e basta: la sessione
            // riconnette alla prossima richiesta e il connettore sceglie di nuovo il server.
            // Prima qui si passava al telefono E si segnava la rete guasta per un minuto,
            // così l'apertura successiva dell'Assist rispondeva con Gemma («Ciao», 07/10).
            log("server chiuso a riposo (${e?.message ?: "fine flusso"}): nessun turno aperto, niente ripiego")
            lock.withLock { closed = true; watchdog?.cancel() }
            out.close()
            return
        }
        log("server chiuso (${e?.message ?: "fine flusso"}) a turno aperto: passo al telefono")
        health.onConnectionLost(clock())
        failover(RouteReason.CONNECTION_LOST, sendCancel = false)
    }

    override suspend fun send(message: ClientMessage) {
        val target = lock.withLock {
            if (!failedOver) record(message)
            active
        }
        try {
            target.send(message)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (target !== primary) throw e
            log("invio al server fallito (${e.message}): passo al telefono")
            health.onConnectionLost(clock())
            failover(RouteReason.CONNECTION_LOST, sendCancel = false)
        }
    }

    override suspend fun sendAudio(pcm: ByteArray) {
        val target = lock.withLock {
            if (!failedOver && turnId != null) replay.add(pcm)
            active
        }
        try {
            target.sendAudio(pcm)
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            if (target !== primary) throw e
            health.onConnectionLost(clock())
            failover(RouteReason.CONNECTION_LOST, sendCancel = false)
        }
    }

    /** Annota il messaggio per un eventuale replay e arma il cronometro della risposta. */
    private fun record(m: ClientMessage) {
        when (m) {
            is ClientMessage.Context -> lastContext = m
            is ClientMessage.AudioStart -> { openTurn(m.turnId); replay.add(m) }
            is ClientMessage.Screenshot -> if (m.turnId == turnId || turnId == null) replay.add(m)
            is ClientMessage.AudioEnd -> { replay.add(m); arm(m.turnId) }
            is ClientMessage.Text -> { if (turnId != m.turnId) openTurn(m.turnId); replay.add(m); arm(m.turnId) }
            is ClientMessage.Cancel -> if (m.turnId == turnId) {
                turnId = null; awaiting = null; watchdog?.cancel(); replay.clear()
            }
            else -> Unit
        }
    }

    private fun openTurn(id: String) {
        // uno screenshot può arrivare PRIMA dell'inizio del turno (stesso turn_id): lo si tiene
        val keep = replay.filter { it is ClientMessage.Screenshot && it.turnId == id }
        replay.clear(); replay.addAll(keep)
        turnId = id
        awaiting = null
        watchdog?.cancel()
    }

    private fun arm(id: String) {
        awaiting = id
        watchdog?.cancel()
        val timeout = health.thresholds.firstReplyTimeoutMs
        watchdog = scope.launch {
            delay(timeout)
            val fire = lock.withLock { !failedOver && !closed && awaiting == id }
            if (fire) {
                log("il server non risponde al turno $id da $timeout ms: passo al telefono")
                health.onTurnTimeout(clock())
                failover(RouteReason.TURN_TIMEOUT, sendCancel = true)
            }
        }
    }

    private suspend fun failover(reason: RouteReason, sendCancel: Boolean) {
        val (local, toReplay, ctx, openTurn) = lock.withLock {
            if (failedOver || closed) return
            failedOver = true
            watchdog?.cancel()
            val l = fallback(reason)
            active = l
            Quad(l, replay.toList(), lastContext, turnId)
        }
        if (sendCancel && openTurn != null) runCatching { primary.send(ClientMessage.Cancel(openTurn)) }
        scope.launch { runCatching { primary.close() } }
        scope.launch {
            try {
                local.incoming.collect { f ->
                    if (f is AssistFrame.Message && f.message is ServerMessage.Ready) return@collect
                    out.send(f)
                }
            } finally {
                out.close()
            }
        }
        ctx?.let { local.send(it) }
        if (openTurn != null) {
            log("rigioco il turno $openTurn sul telefono (${toReplay.size} pezzi)")
            for (x in toReplay) when (x) {
                is ClientMessage -> local.send(x)
                is ByteArray -> local.sendAudio(x)
            }
        }
    }

    override suspend fun close() {
        val l = lock.withLock {
            closed = true
            watchdog?.cancel()
            active
        }
        runCatching { primary.close() }
        if (l !== primary) runCatching { l.close() }
        out.close()
    }

    private data class Quad(val a: AssistTransport, val b: List<Any>, val c: ClientMessage.Context?, val d: String?)

    private fun turnOf(m: ServerMessage): String? = when (m) {
        is ServerMessage.Transcript -> m.turnId
        is ServerMessage.Status -> m.turnId
        is ServerMessage.TextDelta -> m.turnId
        is ServerMessage.TextDone -> m.turnId
        is ServerMessage.AudioStart -> m.turnId
        is ServerMessage.AudioEnd -> m.turnId
        is ServerMessage.DeviceActionRequest -> m.turnId
        is ServerMessage.Done -> m.turnId
        is ServerMessage.Error -> m.turnId
        else -> null
    }
}
