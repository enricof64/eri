// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.net

import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.model.WsCodec
import io.ktor.client.HttpClient
import io.ktor.client.plugins.websocket.DefaultClientWebSocketSession
import io.ktor.client.plugins.websocket.webSocketSession
import io.ktor.client.request.bearerAuth
import io.ktor.websocket.Frame
import io.ktor.websocket.close
import io.ktor.websocket.readBytes
import io.ktor.websocket.readText
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.consumeAsFlow
import kotlinx.coroutines.flow.emitAll
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.mapNotNull
import kotlinx.coroutines.withTimeoutOrNull

/** Ciò che arriva dal WebSocket dell'Assist: un messaggio JSON o un frame audio. */
sealed class AssistFrame {
    data class Message(val message: ServerMessage) : AssistFrame()
    /** PCM16 mono, alla frequenza annunciata dall'ultimo `audio_start`. */
    class Audio(val pcm: ByteArray) : AssistFrame()
}

/**
 * Client del WebSocket `/v1/assist/ws` (SPEC §1.3) — base per la fase P1.
 *
 * STATO: compila, la codifica dei messaggi è provata dai test; la connessione
 * vera NON è ancora stata eseguita contro il server (che in P0 non ha il WS).
 * Il token va nell'header `Authorization` all'handshake, come preferisce il SPEC.
 */
class AssistSocket(
    private val http: HttpClient,
    private val serverUrl: String,
    private val token: String,
    /** The active work space (SPEC §53.1): sent as `hello.space_id` unless the hello names one. */
    private val spaceId: String? = null,
) {
    suspend fun connect(hello: ClientMessage.Hello): AssistConnection {
        val session = http.webSocketSession(assistWebSocketUrl(serverUrl)) { bearerAuth(token) }
        val conn = AssistConnection(session)
        conn.send(if (hello.spaceId == null && spaceId != null) hello.copy(spaceId = spaceId) else hello)
        return conn
    }
}

/**
 * Il canale dell'Assist visto dalla logica della voce: messaggi, audio, chiusura.
 * Esiste come interfaccia perché [io.github.enricof64.eri.shared.assist.voice.AssistVoiceSession]
 * si possa provare con un server finto, senza rete.
 */
interface AssistTransport {
    val incoming: Flow<AssistFrame>
    suspend fun send(message: ClientMessage)
    suspend fun sendAudio(pcm: ByteArray)
    suspend fun close()
}

class AssistConnection internal constructor(private val session: DefaultClientWebSocketSession) : AssistTransport {

    /** Flusso dei frame in arrivo; termina quando il socket si chiude. */
    override val incoming: Flow<AssistFrame> = flow {
        emitAll(
            session.incoming.consumeAsFlow().mapNotNull { frame ->
                when (frame) {
                    is Frame.Text -> AssistFrame.Message(WsCodec.decodeServer(frame.readText()))
                    is Frame.Binary -> AssistFrame.Audio(frame.readBytes())
                    else -> null
                }
            },
        )
        // SPEC §217: a restarting server closes with 1012. The clients treat that like
        // `error server.restarting` (a calm «reconnecting», not a failure): same message.
        val code = withTimeoutOrNull(CLOSE_REASON_WAIT_MS) { runCatching { session.closeReason.await()?.code }.getOrNull() }
        CloseCodes.toMessage(code)?.let { emit(AssistFrame.Message(it)) }
    }

    override suspend fun send(message: ClientMessage) = session.send(Frame.Text(WsCodec.encode(message)))

    /** Un blocco di PCM16 16 kHz mono, fra `audio_start` e `audio_end`. */
    override suspend fun sendAudio(pcm: ByteArray) = session.send(Frame.Binary(true, pcm))

    override suspend fun close() = session.close()

    private companion object {
        /** The close frame is already in when the incoming channel ends: this is only a safety net. */
        const val CLOSE_REASON_WAIT_MS = 500L
    }
}
